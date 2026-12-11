"""联系人信息识别。

两条防线都调用这个模块：
1. request_builder 在请求体渲染完成后扫描，命中即抛 PIILeakError（宁可不发）；
2. postcheck 在模型输出落地前扫描，命中记为缺陷（模型回显也算泄露）。
"""
from __future__ import annotations

import re

MOBILE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
LANDLINE = re.compile(r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ID_CARD = re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\d)")

PATTERNS = (("mobile", MOBILE), ("landline", LANDLINE), ("email", EMAIL), ("id_card", ID_CARD))

CONTACT_KEYS = frozenset({
    "contact", "contact_name", "contact_person", "linkman", "phone", "phone_number",
    "mobile", "mobile_phone", "tel", "telephone", "email", "email_address",
    "wechat", "weixin", "qq", "id_card", "id_number",
})
CONTACT_HINTS = ("contact", "phone", "mobile", "tel", "wechat", "weixin", "email", "linkman")


def find_pii(text: str) -> list[dict]:
    """返回命中的个人信息片段（按类型）。空列表表示干净。"""
    hits: list[dict] = []
    for kind, pattern in PATTERNS:
        for match in pattern.findall(text or ""):
            hits.append({"kind": kind, "value": match})
    return hits


def contact_keys_in(record: dict) -> list[str]:
    """列出记录里属于联系人信息范畴的键名（只用于审计报告，键值不进入请求）。"""
    found = set()
    for key in record or {}:
        lowered = str(key).lower()
        if lowered in CONTACT_KEYS or any(hint in lowered for hint in CONTACT_HINTS):
            found.add(str(key))
    return sorted(found)
