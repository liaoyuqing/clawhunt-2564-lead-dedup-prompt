"""请求构造：值级脱敏 + 8 字段白名单投影 + 采样契约 + needs_ai 过滤。

本模块只做字符串与结构处理，不发起任何网络请求。

防泄漏有三道：
1. 字段级：`side_payload` 只投影 SIDE_FIELDS 的 8 个字段，信用代码与联系人字段被丢弃；
2. 值级：`collect_sensitive_values` 收集记录里的联系人姓名/手机/邮箱等敏感值，若它们以子串
   出现在任何白名单字段（典型是经营范围摘要里顺手写了联系人），替换为 REDACTION_MARK；
3. 发送前：对脱敏后的 payload 文本与整条请求各扫一次 `find_pii` 与残余敏感值，命中抛
   PIILeakError，宁可不发。
此外请求带固定采样契约（temperature=0、top_p=1、seed=0、response_format=json_object），
单独放在 `sampling` 块，不混进 8 字段 payload；这是「逐字节可复现」承诺的前提。
"""
from __future__ import annotations

import json
from pathlib import Path

from .constants import (
    MAX_TOKENS,
    MODEL_NAME,
    PAIR_FIELDS,
    PROMPT_ID,
    PROMPT_VERSION,
    REDACTION_MARK,
    RESPONSE_FORMAT,
    SAMPLING,
    SEED,
    SIDE_FIELDS,
    TEMPERATURE,
    TOP_P,
)
from .privacy import collect_sensitive_values, contact_keys_in, find_pii

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPT_PATH = REPO_ROOT / "prompt" / "lead_dedup_v1.md"
PAIR_PLACEHOLDER = "{{pair_json}}"

SYSTEM_BEGIN = "<!-- BEGIN SYSTEM -->"
SYSTEM_END = "<!-- END SYSTEM -->"
USER_BEGIN = "<!-- BEGIN USER TEMPLATE -->"
USER_END = "<!-- END USER TEMPLATE -->"


class PIILeakError(RuntimeError):
    """请求体里出现了联系人信息：必须在发送前失败，不得静默发送。"""


def _section(text: str, begin: str, end: str, path: Path) -> str:
    start = text.find(begin)
    stop = text.find(end)
    if start < 0 or stop < 0 or stop <= start:
        raise ValueError("prompt file %s 缺少标记段 %s ... %s" % (path, begin, end))
    return text[start + len(begin):stop].strip()


def load_prompt(path: str | Path | None = None) -> dict:
    """从提示词文件读取运行时文本：文件即唯一来源，不存在第二份副本。"""
    target = Path(path) if path else PROMPT_PATH
    text = target.read_text(encoding="utf-8")
    system = _section(text, SYSTEM_BEGIN, SYSTEM_END, target)
    template = _section(text, USER_BEGIN, USER_END, target)
    if PAIR_PLACEHOLDER not in template:
        raise ValueError("user 模板缺少占位变量 %s" % PAIR_PLACEHOLDER)
    return {"system": system, "user_template": template, "path": str(target)}


def _redact(text: str, sensitive_values: list[str]) -> tuple[str, list[str]]:
    """把自由文本里出现的敏感值替换成占位符，返回替换后的文本与命中明细。"""
    hits: list[str] = []
    result = text
    for value in sensitive_values:
        if value and value in result:
            result = result.replace(value, REDACTION_MARK)
            hits.append(value)
    return result, hits


def side_payload(side: dict | None, sensitive_values: list[str] | None = None):
    """只投影 8 个白名单字段，并对自由文本做值级脱敏。

    返回 (payload, dropped, redactions)：dropped 是被丢弃的字段名（uscc、联系人键等），
    redactions 是发生替换的字段名与次数，写进审计，不允许静默。
    """
    payload: dict[str, str] = {}
    dropped: list[str] = []
    redactions: list[str] = []
    values = list(sensitive_values or [])
    for key, value in (side or {}).items():
        if key in SIDE_FIELDS:
            raw = "" if value is None else str(value)
            text, hits = _redact(raw, values)
            payload[key] = text
            if hits:
                redactions.append("%s:%d" % (key, len(hits)))
        else:
            dropped.append(str(key))
    return payload, sorted(set(dropped)), redactions


def codes_differ_hint(pair: dict) -> bool | None:
    """派生「两侧识别码都存在且不同」的布尔，不暴露代码本身。

    两侧都有码 -> True/False；任一侧缺码 -> None（模型据此不能把「无码」当成「码不同」）。
    """
    values = []
    for side in ("a", "b"):
        code = str((pair.get(side) or {}).get("uscc", "") or "").strip().upper()
        values.append(code)
    left, right = values
    if not left or not right:
        return None
    return left != right


def pair_payload(pair: dict):
    """渲染进 user 消息的候选对结构（不含信用代码、不含联系人信息）。

    codes_differ_hint 是唯一从识别码派生的信息，且只是布尔；它放在候选对级别，
    两侧各 8 个字段的结构不变。
    """
    sens_a = collect_sensitive_values(pair.get("a"))
    sens_b = collect_sensitive_values(pair.get("b"))
    side_a, dropped_a, red_a = side_payload(pair.get("a"), sens_a)
    side_b, dropped_b, red_b = side_payload(pair.get("b"), sens_b)
    payload = {
        "candidate_id": str(pair["candidate_id"]),
        "similarity": round(float(pair.get("similarity", 0.0)), 2),
        "match_rules": [str(rule) for rule in pair.get("match_rules", [])],
        "codes_differ_hint": codes_differ_hint(pair),
        "a": side_a,
        "b": side_b,
    }
    redactions = ["a:" + item for item in red_a] + ["b:" + item for item in red_b]
    return payload, sorted(set(dropped_a) | set(dropped_b)), redactions


def build_request(pair: dict, prompt: dict | None = None) -> dict:
    """构造一个 OpenAI 兼容 chat completions 请求体（一对一次请求）。"""
    prompt = prompt or load_prompt()
    payload, dropped, redactions = pair_payload(pair)
    sensitive = collect_sensitive_values(pair.get("a")) + collect_sensitive_values(pair.get("b"))
    blocks = json.dumps(payload, ensure_ascii=False, indent=2)
    user_text = prompt["user_template"].replace(PAIR_PLACEHOLDER, blocks)
    request = {
        "model": MODEL_NAME,
        "temperature": TEMPERATURE,
        "top_p": TOP_P,
        "seed": SEED,
        "max_tokens": MAX_TOKENS,
        "response_format": {"type": RESPONSE_FORMAT},
        "sampling": dict(SAMPLING),
        "messages": [
            {"role": "system", "content": prompt["system"]},
            {"role": "user", "content": user_text},
        ],
        "metadata": {
            "task": PROMPT_ID,
            "prompt_version": PROMPT_VERSION,
            "candidate_id": payload["candidate_id"],
        },
    }
    payload_text = json.dumps(payload, ensure_ascii=False)
    serialized = json.dumps(request, ensure_ascii=False)
    leaks = find_pii(payload_text) + find_pii(serialized)
    residue = [value for value in sensitive if value and value in payload_text]
    if leaks or residue:
        raise PIILeakError("请求体命中联系人信息：%s" % (leaks + [{"kind": "sensitive_value", "value": value} for value in residue])[:5])
    request["_audit"] = {
        "candidate_id": payload["candidate_id"],
        "request_bytes": len(serialized.encode("utf-8")),
        "dropped_fields": dropped,
        "dropped_contact_fields": contact_keys_in(pair.get("a", {}))
        + contact_keys_in(pair.get("b", {})),
        "redactions": redactions,
        "redaction_count": len(redactions),
        "sensitive_values_tracked": len(set(sensitive)),
        "codes_differ_hint": payload["codes_differ_hint"],
        "pii_hits": 0,
    }
    return request


def select_needs_ai(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """只挑召回层标记 needs_ai=true 的候选对；其余留痕跳过，绝不调用模型。"""
    selected: list[dict] = []
    skipped: list[dict] = []
    for record in records:
        if bool(record.get("needs_ai")):
            selected.append(record)
        else:
            skipped.append({
                "candidate_id": str(record.get("candidate_id")),
                "reason": "recall_auto_handled",
                "detail": "召回层已按规则自动处理，不进入 AI 判定",
            })
    return selected, skipped


def load_pairs(path: str | Path) -> list[dict]:
    """读取 JSONL 候选对。"""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows
