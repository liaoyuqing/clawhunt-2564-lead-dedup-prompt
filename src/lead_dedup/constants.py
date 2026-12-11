"""固定常量：提示词标识、模型参数、字段白名单、关系与动作枚举。

这些值与 prompt/meta.yaml 一一对应；tests/test_meta_consistency.py 会逐项比对，
避免出现「文档一套、代码一套」。
"""
from __future__ import annotations

PROMPT_ID = "lead_dedup"
PROMPT_VERSION = "v1"
MODEL_NAME = "dedup-instruct-v1"
TEMPERATURE = 0.0
TOP_P = 1.0
SEED = 0
RESPONSE_FORMAT = "json_object"
MAX_TOKENS = 1200

# 采样契约：只有 temperature=0 + 固定 seed 才承诺逐字节可复现；非零温度按设计不保证。
SAMPLING = {
    "temperature": TEMPERATURE,
    "top_p": TOP_P,
    "seed": SEED,
    "response_format": RESPONSE_FORMAT,
}

# 逐对输入：两侧各 8 个字段。统一社会信用代码、联系人信息都不在此列。
SIDE_FIELDS = (
    "registered_name",
    "normalized_name",
    "industry",
    "city",
    "scale",
    "website_domain",
    "scope_summary",
    "source_channel",
)
PAIR_FIELDS = ("similarity", "match_rules")
INPUT_FIELDS = SIDE_FIELDS + PAIR_FIELDS

RELATIONS = ("same_entity", "affiliated", "different", "uncertain")
ACTIONS = ("merge", "link", "keep", "ask")

# relation -> 允许的 suggested_action
RELATION_ACTIONS = {
    "same_entity": ("merge", "ask"),
    "affiliated": ("link", "keep", "ask"),
    "different": ("keep",),
    "uncertain": ("ask", "keep"),
}

MERGE_MIN_CONFIDENCE = 0.90   # 建议合并的置信度下限
LINK_MIN_CONFIDENCE = 0.75    # 建议关联的置信度下限
USCC_CONFLICT_CONFIDENCE = 0.50  # 代码冲突降级后的置信度上限
USCC_UNAVAILABLE_CONFIDENCE = 0.60  # 代码缺失、无法核验冲突时的置信度上限

# 值级脱敏的替换标记：自由文本里出现联系人姓名/手机号/邮箱等敏感值时的占位符。
REDACTION_MARK = "[已隐去]"

EVIDENCE_MAX = 3
EVIDENCE_QUOTE_MAX = 60
EVIDENCE_REASON_MAX = 80
