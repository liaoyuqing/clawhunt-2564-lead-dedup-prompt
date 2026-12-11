"""请求构造：字段白名单投影、隐私断言、needs_ai 过滤。

本模块只做字符串与结构处理，不发起任何网络请求。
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
    SIDE_FIELDS,
    TEMPERATURE,
    TOP_P,
)
from .privacy import contact_keys_in, find_pii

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


def side_payload(side: dict | None) -> tuple[dict, list[str]]:
    """只投影白名单字段；uscc、联系人、标注等系统字段一律不出现。"""
    payload: dict[str, str] = {}
    dropped: list[str] = []
    for key, value in (side or {}).items():
        if key in SIDE_FIELDS:
            payload[key] = "" if value is None else str(value)
        else:
            dropped.append(str(key))
    return payload, sorted(set(dropped))


def pair_payload(pair: dict) -> tuple[dict, list[str]]:
    """渲染进 user 消息的候选对结构（不含信用代码、不含联系人信息）。"""
    side_a, dropped_a = side_payload(pair.get("a"))
    side_b, dropped_b = side_payload(pair.get("b"))
    payload = {
        "candidate_id": str(pair["candidate_id"]),
        "similarity": round(float(pair.get("similarity", 0.0)), 2),
        "match_rules": [str(rule) for rule in pair.get("match_rules", [])],
        "a": side_a,
        "b": side_b,
    }
    return payload, sorted(set(dropped_a) | set(dropped_b))


def build_request(pair: dict, prompt: dict | None = None) -> dict:
    """构造一个 OpenAI 兼容 chat completions 请求体（一对一次请求）。"""
    prompt = prompt or load_prompt()
    payload, dropped = pair_payload(pair)
    blocks = json.dumps(payload, ensure_ascii=False, indent=2)
    user_text = prompt["user_template"].replace(PAIR_PLACEHOLDER, blocks)
    request = {
        "model": MODEL_NAME,
        "temperature": TEMPERATURE,
        "top_p": TOP_P,
        "max_tokens": MAX_TOKENS,
        "response_format": {"type": "json_object"},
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
    serialized = json.dumps(request, ensure_ascii=False)
    hits = find_pii(serialized)
    if hits:
        raise PIILeakError("请求体命中联系人信息：%s" % hits)
    request["_audit"] = {
        "candidate_id": payload["candidate_id"],
        "request_bytes": len(serialized.encode("utf-8")),
        "dropped_fields": dropped,
        "dropped_contact_fields": contact_keys_in(pair.get("a", {}))
        + contact_keys_in(pair.get("b", {})),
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
