"""30 对回归评测：请求 -> 模拟端点 -> 后置校验 -> 准确率与运行记录。

准确率口径：
- raw    模型原始 relation 与标注比（降级前）
- final  过完后置校验（含信用代码冲突降级）后与标注比，即下游实际看到的结果
两条都打印；AC4 的 80% 以 final 为准。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .constants import MODEL_NAME, PROMPT_VERSION, RELATIONS, SAMPLING
from .mock_model import MockEndpoint
from .model_adapter import make_endpoint
from .postcheck import DEFAULT_SCHEMA, load_schema, validate_output
from .request_builder import build_request, load_pairs, load_prompt, select_needs_ai

REPO_ROOT = Path(__file__).resolve().parents[2]
PAIRS_PATH = REPO_ROOT / "data" / "pairs.jsonl"
LABELS_PATH = REPO_ROOT / "data" / "labels.jsonl"
ACCURACY_FLOOR = 0.80


def resolve_generated_at(value: str | None = None) -> str:
    """固定运行记录里的 generated_at，让两次独立运行可以逐字节比对。

    优先级：显式参数 > 环境变量 SOURCE_DATE_EPOCH（可复现构建的通用约定）>
    当前 UTC 时间。固定的只是时间戳字段，其余字段一律按实际运行结果写入。
    """
    if value:
        return str(value)
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch:
        try:
            seconds = int(epoch)
        except ValueError as exc:
            raise ValueError("SOURCE_DATE_EPOCH 必须是整数秒，实际为 %r" % epoch) from exc
        return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_labels(path: str | Path | None = None) -> dict[str, dict]:
    rows = []
    for line in Path(path or LABELS_PATH).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return {str(row["candidate_id"]): row for row in rows}


def run_batch(pairs: list[dict], endpoint=None, prompt: dict | None = None, schema: dict | None = None) -> dict:
    """跑一个批次：返回逐对结果与原始报告（评测与 Schema 回放共用）。"""
    endpoint = endpoint or MockEndpoint()
    prompt = prompt or load_prompt()
    schema = schema or load_schema()
    rows, reports = [], []
    for pair in pairs:
        request = build_request(pair, prompt)
        response = endpoint.complete(request)
        content = response["choices"][0]["message"]["content"]
        # 后置校验同时拿到原始记录：代码冲突判定只读原始记录，不读投影 payload。
        report = validate_output(content, [pair], schema, records={str(pair["candidate_id"]): pair})
        reports.append(report)
        entry = report["pairs"][0] if report["pairs"] else None
        rows.append({
            "candidate_id": str(pair["candidate_id"]),
            "schema_ok": bool(report["schema_ok"]),
            "ok": bool(report["ok"]),
            "raw_relation": entry["raw_relation"] if entry else None,
            "final_relation": entry["relation"] if entry else None,
            "confidence": entry["confidence"] if entry else None,
            "suggested_action": entry["suggested_action"] if entry else None,
            "evidence_items": len(entry["evidence"]) if entry else 0,
            "adjusted": bool(report["adjustments"]),
            "uscc_conflict": bool(entry and entry.get("uscc_conflict")),
            "defects": [defect["code"] for defect in report["defects"]],
            "request_bytes": request["_audit"]["request_bytes"],
            "dropped_fields": request["_audit"]["dropped_fields"],
            "redactions": request["_audit"]["redaction_count"],
            "codes_differ_hint": request["_audit"]["codes_differ_hint"],
            "pii_hits": request["_audit"]["pii_hits"],
        })
    return {"rows": rows, "reports": reports}


def evaluate(
    pairs_path: str | Path | None = None,
    labels_path: str | Path | None = None,
    endpoint=None,
    schema: dict | None = None,
    record_path: str | Path | None = None,
    generated_at: str | None = None,
    adapter: str = "mock",
) -> dict:
    pairs = load_pairs(pairs_path or PAIRS_PATH)
    labels = load_labels(labels_path or LABELS_PATH)
    selected, skipped = select_needs_ai(pairs)
    schema = schema or load_schema()
    endpoint = endpoint or make_endpoint(adapter)

    batch = run_batch(selected, endpoint=endpoint, schema=schema)
    rows = batch["rows"]
    for row in rows:
        label = labels.get(row["candidate_id"], {})
        row["label"] = label.get("label")
        row["raw_correct"] = row["raw_relation"] == row["label"]
        row["final_correct"] = row["final_relation"] == row["label"]

    total = len(rows)
    schema_pass = sum(1 for row in rows if row["schema_ok"])
    raw_correct = sum(1 for row in rows if row["raw_correct"])
    final_correct = sum(1 for row in rows if row["final_correct"])
    adjusted = [row["candidate_id"] for row in rows if row["adjusted"]]
    defects = [code for row in rows for code in row["defects"]]
    confusion = {label: {other: 0 for other in RELATIONS} for label in RELATIONS}
    for row in rows:
        if row["label"] in confusion and row["final_relation"] in RELATIONS:
            confusion[row["label"]][row["final_relation"]] += 1
    by_label = {}
    for label in RELATIONS:
        subset = [row for row in rows if row["label"] == label]
        if subset:
            by_label[label] = {
                "total": len(subset),
                "correct": sum(1 for row in subset if row["final_correct"]),
            }

    result = {
        "generated_at": resolve_generated_at(generated_at),
        "task": "lead_dedup",
        "prompt_version": PROMPT_VERSION,
        "model": MODEL_NAME,
        "endpoint": getattr(endpoint, "name", type(endpoint).__name__),
        "adapter": str(adapter),
        "network": "offline-in-process" if adapter == "mock" else "http-openai-compatible",
        "sampling": dict(SAMPLING),
        "counts": {
            "pairs": len(pairs),
            "selected": len(selected),
            "skipped_needs_ai_false": len(skipped),
            "schema_pass": schema_pass,
            "adjusted": len(adjusted),
            "defect_codes": defects,
            "pii_hits_total": sum(row["pii_hits"] for row in rows),
            "redactions_total": sum(row["redactions"] for row in rows),
            "records_deleted": 0,
            "applied_actions": 0,
        },
        "accuracy": {
            "raw": {"correct": raw_correct, "total": total, "value": round(raw_correct / total, 4) if total else 0.0},
            "final": {"correct": final_correct, "total": total, "value": round(final_correct / total, 4) if total else 0.0},
            "floor": ACCURACY_FLOOR,
            "passed": bool(total and final_correct / total >= ACCURACY_FLOOR and schema_pass == total),
        },
        "adjusted_candidates": adjusted,
        "by_label": by_label,
        "confusion": confusion,
        "rows": rows,
    }
    if record_path:
        target = Path(record_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def format_report(result: dict) -> str:
    counts = result["counts"]
    accuracy = result["accuracy"]
    lines = [
        "== lead_dedup 回归评测 ==",
        "prompt %s | model %s | endpoint %s | network %s"
        % (result["prompt_version"], result["model"], result["endpoint"], result["network"]),
        "pairs %d | selected %d | skipped(needs_ai=false) %d"
        % (counts["pairs"], counts["selected"], counts["skipped_needs_ai_false"]),
        "schema pass %d/%d" % (counts["schema_pass"], counts["selected"]),
        "post-check downgraded %d (%s)" % (counts["adjusted"], ", ".join(result["adjusted_candidates"]) or "-"),
        "defects %d %s" % (len(counts["defect_codes"]), sorted(set(counts["defect_codes"])) or "-"),
        "sampling temperature=%.1f top_p=%.1f seed=%d response_format=%s"
        % (result["sampling"]["temperature"], result["sampling"]["top_p"], result["sampling"]["seed"], result["sampling"]["response_format"]),
        "pii hits in requests %d | records deleted %d | actions applied %d"
        % (counts["pii_hits_total"], counts["records_deleted"], counts["applied_actions"]),
        "value-level redactions %d (联系人或联系方式出现在自由文本里被替换)" % counts.get("redactions_total", 0),
        "",
        "raw   relation accuracy  %d/%d = %.2f%%"
        % (accuracy["raw"]["correct"], accuracy["raw"]["total"], accuracy["raw"]["value"] * 100),
        "final relation accuracy  %d/%d = %.2f%%  (floor %.0f%%)"
        % (accuracy["final"]["correct"], accuracy["final"]["total"], accuracy["final"]["value"] * 100, accuracy["floor"] * 100),
        "",
        "per-label (final): " + ", ".join(
            "%s %d/%d" % (label, stats["correct"], stats["total"]) for label, stats in result["by_label"].items()
        ),
        "misclassified: " + ", ".join(
            "%s(label=%s,pred=%s)" % (row["candidate_id"], row["label"], row["final_relation"])
            for row in result["rows"] if not row["final_correct"]
        ),
        "",
    ]
    lines.append("ACCURACY OK" if result["accuracy"]["passed"] else "ACCURACY FAIL")
    return "\n".join(lines)
