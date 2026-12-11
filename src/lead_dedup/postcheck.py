"""后置校验：JSON Schema 校验 + 信用代码冲突降级 + 删除护栏 + 证据落地检查。

设计要点（与需求逐条对应）：
- AC1：30 对回放必须全部通过 Schema 校验（schema_ok=True）；
- AC2：两侧信用代码都存在且不同时，模型给出的 same_entity 一律强制降级为
  uncertain，动作改为 ask，置信度压到 0.50 以内，并在 notices 里以
  uscc_conflict_downgraded 报出（校验层留痕，不静默修改）；
- AC3：输出落地前再扫一次联系人信息（模型回显也算泄露）；
- 全局约束：只产出建议，records_deleted / applied_actions 恒为 0。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .constants import (
    ACTIONS,
    EVIDENCE_MAX,
    EVIDENCE_QUOTE_MAX,
    EVIDENCE_REASON_MAX,
    INPUT_FIELDS,
    LINK_MIN_CONFIDENCE,
    MERGE_MIN_CONFIDENCE,
    PAIR_FIELDS,
    RELATION_ACTIONS,
    RELATIONS,
    USCC_CONFLICT_CONFIDENCE,
    USCC_UNAVAILABLE_CONFIDENCE,
)
from .privacy import find_pii

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCHEMA = REPO_ROOT / "schema" / "lead_dedup.output.schema.json"
MISSING_MARK = "（缺失）"
# 出现即判定「建议了破坏性操作」；本工具没有任何写库能力，命中只是缺陷。
DESTRUCTIVE_WORDS = ("delete", "remove", "purge", "destroy", "删除", "移除", "销毁", "清空")


def load_schema(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or DEFAULT_SCHEMA).read_text(encoding="utf-8"))


def _validator(schema: dict):
    try:
        from jsonschema import Draft202012Validator
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("需要 jsonschema>=4.18，见 requirements.txt") from exc
    return Draft202012Validator(schema)


def schema_errors(obj, schema: dict) -> list[dict]:
    """按 schema 文件逐条校验，返回结构化错误（空列表即通过）。"""
    errors = []
    for error in sorted(_validator(schema).iter_errors(obj), key=lambda item: list(item.absolute_path)):
        errors.append({
            "path": "/".join(str(part) for part in error.absolute_path),
            "message": error.message,
        })
    return errors


def parse_model_json(text: str) -> tuple[dict, list[str]]:
    """严格解析模型回复；允许剥离一层 markdown 代码块并留痕。"""
    raw = (text or "").strip()
    flags: list[str] = []
    if raw.startswith("```"):
        flags.append("code_fence_stripped")
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw), flags


def field_value(pair: dict, side: str, field: str) -> str:
    """取字段的字符串形式，供证据落地比对使用。"""
    if field == "similarity":
        return "%.2f" % round(float(pair.get("similarity", 0.0)), 2)
    if field == "match_rules":
        return ",".join(str(rule) for rule in pair.get("match_rules", []))
    value = (pair.get(side) or {}).get(field, "")
    return "" if value is None else str(value)


def _grounded(quote: str, value: str) -> bool:
    if not isinstance(quote, str) or quote == "":
        return False
    if quote == MISSING_MARK:
        return value == ""
    return quote in value


def uscc_of(record: dict, side: str) -> str:
    """从原始记录取代码；payload 里没有 uscc，绝不能拿投影后的请求当数据源。"""
    return str((record.get(side) or {}).get("uscc", "") or "").strip().upper()


def uscc_conflict(record: dict) -> bool:
    left, right = uscc_of(record, "a"), uscc_of(record, "b")
    return bool(left) and bool(right) and left != right


def _destructive_paths(obj, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if any(word in str(key).lower() for word in DESTRUCTIVE_WORDS):
                hits.append(path + "/" + str(key))
            hits.extend(_destructive_paths(value, path + "/" + str(key)))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            hits.extend(_destructive_paths(value, path + "/%d" % index))
    elif isinstance(obj, str):
        if any(word in obj.lower() for word in DESTRUCTIVE_WORDS):
            hits.append(path)
    return hits


def validate_output(
    text: str,
    batch: list[dict],
    schema: dict | None = None,
    records: dict[str, dict] | None = None,
) -> dict:
    """校验一次模型回复，返回带缺陷、调整与复核队列的报告。

    records 是「原始记录」映射（candidate_id -> 含两侧 uscc 的记录），与模型请求
    完全独立：模型侧只有脱敏后的 8 字段 payload，代码冲突判定只读原始记录。
    调用方只给 payload、不给 records 时不会静默通过——报告会带
    record_context_missing(warn) 告警，提示代码冲突无法核验。
    """
    schema = schema or load_schema()
    batch_by_id = {str(pair["candidate_id"]): pair for pair in batch}
    report: dict = {
        "schema_ok": False,
        "ok": False,
        "pairs": [],
        "defects": [],
        "adjustments": [],
        "notices": [],
        "review_queue": [],
        "stats": {
            "input_pairs": len(batch),
            "output_pairs": 0,
            "schema_errors": 0,
            "downgraded": 0,
            "review_items": 0,
            "evidence_items": 0,
            "pii_hits": 0,
        },
        "guarantees": {"records_deleted": 0, "applied_actions": 0, "db_writes": 0},
    }
    if records is None:
        report["notices"].append({
            "code": "record_context_missing",
            "severity": "warn",
            "candidate_id": "",
            "detail": "未传入原始记录，无法核验两侧识别码冲突；本次结果不得视为冲突校验通过",
        })

    try:
        obj, flags = parse_model_json(text)
    except (ValueError, TypeError) as exc:
        report["defects"].append({"code": "invalid_json", "candidate_id": "", "detail": str(exc)[:200]})
        return report
    for flag in flags:
        report["notices"].append({"code": flag, "severity": "info", "candidate_id": "", "detail": "模型回复带 markdown 代码块，已剥离后校验"})

    errors = schema_errors(obj, schema)
    report["stats"]["schema_errors"] = len(errors)
    report["schema_ok"] = not errors
    for error in errors[:20]:
        report["defects"].append({
            "code": "schema_violation",
            "candidate_id": "",
            "detail": "%s: %s" % (error["path"] or "/", error["message"]),
        })

    for path in _destructive_paths(obj)[:5]:
        report["defects"].append({"code": "destructive_instruction", "candidate_id": "", "detail": "输出含删除类语义：%s" % path})

    hits = find_pii(text)
    report["stats"]["pii_hits"] = len(hits)
    if hits:
        report["defects"].append({"code": "pii_echo", "candidate_id": "", "detail": "模型输出回显联系人信息：%s" % hits[:3]})

    pairs = obj.get("pairs") if isinstance(obj, dict) else None
    if not isinstance(pairs, list):
        if not errors:
            report["defects"].append({"code": "missing_pairs", "candidate_id": "", "detail": "顶层缺少 pairs 数组"})
        return report

    seen: set[str] = set()
    for entry in pairs:
        if not isinstance(entry, dict):
            continue
        cid = str(entry.get("candidate_id"))
        if cid in seen:
            report["defects"].append({"code": "duplicate_candidate", "candidate_id": cid, "detail": "同一 candidate_id 出现多次"})
            continue
        seen.add(cid)
        pair = batch_by_id.get(cid)
        if pair is None:
            report["defects"].append({"code": "unknown_candidate", "candidate_id": cid, "detail": "输出里出现请求之外的 candidate_id"})
            continue
        record = (records or {}).get(cid)
        normalized = _normalize_entry(entry, pair, report, record)
        if normalized is not None:
            report["pairs"].append(normalized)

    for cid in batch_by_id:
        if cid not in seen:
            report["defects"].append({"code": "missing_candidate", "candidate_id": cid, "detail": "请求里有、输出里没有该候选对"})

    report["stats"]["output_pairs"] = len(report["pairs"])
    report["stats"]["downgraded"] = len(report["adjustments"])
    for item in report["pairs"]:
        if item["suggested_action"] in ("merge", "link"):
            report["review_queue"].append({
                "candidate_id": item["candidate_id"],
                "proposed_action": item["suggested_action"],
                "relation": item["relation"],
                "confidence": item["confidence"],
                "review_level": "L1",
                "status": "pending_human",
                "applied": False,
            })
    report["stats"]["review_items"] = len(report["review_queue"])
    report["ok"] = bool(report["schema_ok"] and not report["defects"])
    return report


def _normalize_entry(entry: dict, pair: dict, report: dict, record: dict | None = None) -> dict | None:
    """单条 pair 的语义校验、AC2 降级与动作一致性检查。

    record 是原始记录（含代码），与 pair（输入字段，用于证据落地比对）分开传入。
    """
    cid = str(entry.get("candidate_id"))
    relation = entry.get("relation")
    action = entry.get("suggested_action")
    evidence = entry.get("evidence") or []

    try:
        confidence = round(float(entry.get("confidence")), 2)
    except (TypeError, ValueError):
        report["defects"].append({"code": "confidence_invalid", "candidate_id": cid, "detail": "confidence 不是数值"})
        return None
    if not 0.0 <= confidence <= 1.0:
        report["defects"].append({"code": "confidence_out_of_range", "candidate_id": cid, "detail": "confidence=%r" % confidence})
        return None
    if relation not in RELATIONS:
        report["defects"].append({"code": "relation_invalid", "candidate_id": cid, "detail": "relation=%r" % relation})
        return None
    if action not in ACTIONS:
        report["defects"].append({"code": "action_invalid", "candidate_id": cid, "detail": "suggested_action=%r" % action})
        return None

    grounded = []
    for index, item in enumerate(evidence[:EVIDENCE_MAX]):
        if not isinstance(item, dict):
            report["defects"].append({"code": "evidence_shape", "candidate_id": cid, "detail": "evidence[%d] 不是对象" % index})
            continue
        field = item.get("field")
        a_quote = item.get("a_value", "")
        b_quote = item.get("b_value", "")
        reason = item.get("reason", "")
        if field not in INPUT_FIELDS:
            report["defects"].append({"code": "evidence_field_unknown", "candidate_id": cid, "detail": "evidence[%d].field=%r 不是输入字段" % (index, field)})
            continue
        if len(a_quote) > EVIDENCE_QUOTE_MAX or len(b_quote) > EVIDENCE_QUOTE_MAX:
            report["defects"].append({"code": "evidence_quote_too_long", "candidate_id": cid, "detail": "evidence[%d] 引用超过 %d 字" % (index, EVIDENCE_QUOTE_MAX)})
            continue
        if len(reason) > EVIDENCE_REASON_MAX:
            report["defects"].append({"code": "evidence_reason_too_long", "candidate_id": cid, "detail": "evidence[%d].reason 超过 %d 字" % (index, EVIDENCE_REASON_MAX)})
            continue
        if field in PAIR_FIELDS:
            value = field_value(pair, "a", field)
            ok = (a_quote == "" or _grounded(a_quote, value)) and (b_quote == "" or _grounded(b_quote, value)) and bool(a_quote or b_quote)
        else:
            ok = _grounded(a_quote, field_value(pair, "a", field)) and _grounded(b_quote, field_value(pair, "b", field))
        if not ok:
            report["defects"].append({
                "code": "evidence_not_grounded",
                "candidate_id": cid,
                "detail": "evidence[%d] 引用与输入不一致：field=%s a=%r b=%r" % (index, field, a_quote, b_quote),
            })
            continue
        grounded.append({"field": field, "a_value": a_quote, "b_value": b_quote, "reason": reason})

    if not grounded:
        report["defects"].append({"code": "evidence_empty", "candidate_id": cid, "detail": "没有一条可落地的证据"})
    report["stats"]["evidence_items"] += len(grounded)

    codes_known = False
    if record is not None:
        left_code, right_code = uscc_of(record, "a"), uscc_of(record, "b")
        codes_known = bool(left_code) and bool(right_code)
    conflict = bool(record is not None) and uscc_conflict(record)
    result = {
        "candidate_id": cid,
        "relation": relation,
        "confidence": confidence,
        "evidence": grounded,
        "suggested_action": action,
        "raw_relation": relation,
        "uscc_conflict": conflict,
        "codes_known": codes_known,
        "record_context": record is not None,
    }

    if conflict and relation == "same_entity":
        result["relation"] = "uncertain"
        result["suggested_action"] = "ask"
        result["confidence"] = round(min(confidence, USCC_CONFLICT_CONFIDENCE), 2)
        report["adjustments"].append({
            "candidate_id": cid,
            "field": "relation",
            "before": "same_entity",
            "after": "uncertain",
            "before_confidence": confidence,
            "after_confidence": result["confidence"],
            "reason": "uscc_conflict",
            "rule": "两侧信用代码都存在且不同 -> 禁止 same_entity",
        })
        report["notices"].append({
            "code": "uscc_conflict_downgraded",
            "severity": "warn",
            "candidate_id": cid,
            "detail": "信用代码 %s / %s 不同，same_entity 强制降级为 uncertain，动作改为 ask" % (uscc_of(record, "a"), uscc_of(record, "b")),
        })

    elif record is not None and not codes_known and relation == "same_entity":
        result["confidence"] = round(min(confidence, USCC_UNAVAILABLE_CONFIDENCE), 2)
        result["suggested_action"] = "ask"
        report["notices"].append({
            "code": "uscc_unavailable",
            "severity": "info",
            "candidate_id": cid,
            "detail": "两侧识别码至少一侧缺失，无法核验是否冲突；relation 保持模型值，confidence 上限 %.2f，动作改为 ask" % USCC_UNAVAILABLE_CONFIDENCE,
        })

    allowed = RELATION_ACTIONS[result["relation"]]
    if result["suggested_action"] not in allowed:
        report["defects"].append({
            "code": "action_relation_mismatch",
            "candidate_id": cid,
            "detail": "relation=%s 不允许 action=%s（允许：%s）" % (result["relation"], result["suggested_action"], "/".join(allowed)),
        })
    if result["suggested_action"] == "merge" and result["confidence"] < MERGE_MIN_CONFIDENCE:
        report["defects"].append({
            "code": "merge_requires_confidence",
            "candidate_id": cid,
            "detail": "merge 需要 confidence >= %.2f，实际 %.2f" % (MERGE_MIN_CONFIDENCE, result["confidence"]),
        })
    if result["suggested_action"] == "link" and result["confidence"] < LINK_MIN_CONFIDENCE:
        report["defects"].append({
            "code": "link_requires_confidence",
            "candidate_id": cid,
            "detail": "link 需要 confidence >= %.2f，实际 %.2f" % (LINK_MIN_CONFIDENCE, result["confidence"]),
        })
    return result
