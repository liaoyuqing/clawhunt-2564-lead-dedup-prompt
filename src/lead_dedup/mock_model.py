"""离线模拟模型端点。

用途：在不联网、不持有 API Key 的前提下跑通「请求 -> 判定 -> 后置校验」全链路，
为 30 对回归样例提供可复跑的模拟判定。它只读取请求体里渲染出来的 user 消息
（与真实模型看到的输入完全一致），拿不到标注文件，也不读两侧信用代码，
因此降级规则只能由后置校验触发，不会被 stub 提前规避。

两种用法：
1. 进程内（默认，零网络）：MockEndpoint().complete(request)
2. 回环 HTTP（可选）：python scripts/lead_dedup.py serve-mock --port 0
"""
from __future__ import annotations

import difflib
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CANDIDATE_BLOCK = "候选对数据（JSON）："
MISSING_MARK = "（缺失）"

SUFFIXES = (
    "股份有限公司", "有限责任公司", "有限公司", "集团有限公司",
    "集团", "分公司", "办事处", "分厂", "分部", "公司", "厂",
    # 常见修饰词：不剥离会把字号污染成「岱岳发展」这类噪声
    "发展", "建设", "开发",
)
INDUSTRY_WORDS = tuple(sorted((
    "供应链管理", "供应链", "智慧物流", "冷链物流", "物流", "仓储", "国际贸易", "贸易",
    "智造科技", "智能制造", "智能装备", "智造", "信息技术", "信息", "数据服务", "数据",
    "网络科技", "网络", "文化传播", "文化旅游", "文化", "旅游", "农业科技", "农业",
    "食品加工", "食品", "建材贸易", "建材", "商业管理", "物业管理", "物业服务", "物业",
    "环保科技", "环境工程", "环保", "医疗器械", "医疗", "精密制造", "机械", "电子",
    "商贸", "实业", "投资", "控股", "咨询", "设计", "装饰", "花艺", "教育", "餐饮",
    "服装", "纺织", "化工", "新能源", "科技", "智能",
), key=len, reverse=True))
REGION_WORDS = (
    "厦门", "福州", "泉州", "漳州", "南昌", "赣州", "深圳", "福建", "江西", "华南",
    "思明", "湖里", "海沧", "集美", "鼓楼", "台江",
)
BRANCH_MARKERS = ("分公司", "办事处", "分厂", "分部")
GROUP_MARKERS = ("集团", "控股")


def parse_pair_from_user(content: str) -> dict:
    """从 user 消息里取出候选对 JSON（真实模型也是这样「读题」的）。"""
    index = content.find(CANDIDATE_BLOCK)
    start = content.find("{", index if index >= 0 else 0)
    if start < 0:
        raise ValueError("user 消息里没有候选对 JSON")
    payload, _ = json.JSONDecoder().raw_decode(content[start:])
    return payload


def _clean(name: str) -> str:
    return (name or "").replace("（", "(").replace("）", ")").replace(" ", "").replace("　", "")


def brand_of(side: dict) -> str:
    """提取字号：去掉地名、行业词与组织形式后缀后剩下的品牌词。"""
    name = _clean(str(side.get("normalized_name") or side.get("registered_name") or ""))
    for _ in range(3):
        changed = False
        for token in REGION_WORDS + INDUSTRY_WORDS + SUFFIXES:
            if token and token in name:
                name = name.replace(token, "")
                changed = True
        if not changed:
            break
    return name.strip("()")


def _domain_brand(domain: str | None) -> str:
    host = str(domain or "").strip().lower()
    if not host:
        return ""
    host = host.split("//")[-1].split("/")[0]
    if host.startswith("www."):
        host = host[4:]
    label = host.split(".")[0]
    return label.split("-")[0]


def _norm_city(city: str | None) -> str:
    value = str(city or "").strip()
    for token in ("市", "区", "县", "省"):
        value = value.replace(token, "")
    for region in REGION_WORDS:
        if region in value:
            return region
    return value


def _populated(side: dict) -> int:
    fields = ("registered_name", "industry", "city", "website_domain", "scope_summary")
    return sum(1 for field in fields if str(side.get(field) or "").strip())


def _quote(side: dict, field: str, limit: int = 60) -> str:
    value = "" if side.get(field) is None else str(side.get(field))
    return value[:limit]


def _evidence(side_field: str, a: dict, b: dict, reason: str, pair_level: bool = False, value: str = "") -> dict:
    if pair_level:
        return {"field": side_field, "a_value": value, "b_value": "", "reason": reason}
    left = _quote(a, side_field)
    right = _quote(b, side_field)
    return {
        "field": side_field,
        "a_value": left if left else MISSING_MARK,
        "b_value": right if right else MISSING_MARK,
        "reason": reason,
    }


def _entry(payload: dict, relation: str, confidence: float, evidence: list[dict], action: str) -> dict:
    return {
        "candidate_id": str(payload["candidate_id"]),
        "relation": relation,
        "confidence": round(float(confidence), 2),
        "evidence": evidence[:3],
        "suggested_action": action,
    }


def decide(payload: dict) -> dict:
    """确定性判定规则（模拟一个纪律良好的判定模型，不读取任何标注）。"""
    a, b = payload.get("a", {}), payload.get("b", {})
    similarity = float(payload.get("similarity", 0.0))
    name_a = _clean(str(a.get("normalized_name") or a.get("registered_name") or ""))
    name_b = _clean(str(b.get("normalized_name") or b.get("registered_name") or ""))
    name_eq = bool(name_a) and name_a == name_b
    brand_a, brand_b = brand_of(a), brand_of(b)
    brand_eq = bool(brand_a) and brand_a == brand_b and len(brand_a) >= 2
    branch_a = any(marker in name_a for marker in BRANCH_MARKERS)
    branch_b = any(marker in name_b for marker in BRANCH_MARKERS)
    group_word = any(marker in name_a + name_b for marker in GROUP_MARKERS)
    brand_domain_a, brand_domain_b = _domain_brand(a.get("website_domain")), _domain_brand(b.get("website_domain"))
    domain_brand_eq = bool(brand_domain_a) and brand_domain_a == brand_domain_b
    scope_ratio = difflib.SequenceMatcher(
        None, str(a.get("scope_summary") or ""), str(b.get("scope_summary") or "")
    ).ratio()
    city_eq = _norm_city(a.get("city")) == _norm_city(b.get("city")) and bool(_norm_city(a.get("city")))
    industry_eq = bool(a.get("industry")) and a.get("industry") == b.get("industry")

    if min(_populated(a), _populated(b)) <= 2 and not name_eq:
        return _entry(payload, "uncertain", 0.42, [
            _evidence("normalized_name", a, b, "归一名不一致，且一侧关键字段缺失"),
            _evidence("city", a, b, "城市/官网/经营范围不足以支撑判定"),
        ], "ask")

    if name_eq:
        evidence = [_evidence("normalized_name", a, b, "归一名完全一致")]
        if domain_brand_eq:
            evidence.append(_evidence("website_domain", a, b, "官网域名一致"))
        confidence = 0.95 if domain_brand_eq else 0.93
        return _entry(payload, "same_entity", confidence, evidence, "merge")

    if brand_eq:
        support = 0.0
        reasons = ["字号相同：%s" % brand_a]
        if branch_a != branch_b:
            support += 0.60
            reasons.append("一侧为分支机构")
        if group_word:
            support += 0.25
            reasons.append("名称含集团/控股字样")
        if domain_brand_eq:
            support += 0.25
            reasons.append("官网域名同品牌")
        if scope_ratio >= 0.45:
            support += 0.20
            reasons.append("经营范围摘要高度重合")
        if city_eq:
            support += 0.10
        if industry_eq:
            support += 0.10
        evidence = [_evidence("normalized_name", a, b, "；".join(reasons[:2]))]
        if domain_brand_eq:
            evidence.append(_evidence("website_domain", a, b, "官网域名同品牌"))
        elif scope_ratio >= 0.45:
            evidence.append(_evidence("scope_summary", a, b, "经营范围摘要重合度高"))
        else:
            evidence.append(_evidence("industry", a, b, "行业对照：%s / %s" % (a.get("industry") or "", b.get("industry") or "")))
        if support >= 0.35:
            confidence = min(0.94, 0.68 + 0.25 * min(support, 1.2))
            action = "link" if confidence >= 0.75 else "keep"
            return _entry(payload, "affiliated", confidence, evidence, action)
        return _entry(payload, "different", 0.58, evidence, "keep")

    evidence = [_evidence("normalized_name", a, b, "字号不同：%s / %s" % (brand_a or "-", brand_b or "-"))]
    if similarity >= 0.86:
        evidence.append(_evidence("similarity", a, b, "相似度高但字号存在一字之差", pair_level=True, value="%.2f" % similarity))
        return _entry(payload, "different", 0.66, evidence, "keep")
    evidence.append(_evidence("similarity", a, b, "召回相似度：%.2f" % similarity, pair_level=True, value="%.2f" % similarity))
    if similarity < 0.62:
        evidence.append(_evidence("industry", a, b, "行业与经营范围均不重叠"))
        return _entry(payload, "different", 0.86, evidence, "keep")
    evidence.append(_evidence("scope_summary", a, b, "经营范围摘要无实质重合"))
    return _entry(payload, "different", 0.72, evidence, "keep")


class MockEndpoint:
    """进程内模拟端点：接口形状对齐 chat completions，调用零网络。"""

    name = "offline-mock-v1"

    def __init__(self) -> None:
        self.calls = 0
        self.last_request: dict | None = None

    def complete(self, request: dict) -> dict:
        self.calls += 1
        self.last_request = request
        user = next(message["content"] for message in request["messages"] if message["role"] == "user")
        payload = parse_pair_from_user(user)
        content = json.dumps({"pairs": [decide(payload)]}, ensure_ascii=False)
        return {
            "id": "mock-%04d" % self.calls,
            "object": "chat.completion",
            "model": request.get("model", "dedup-instruct-v1"),
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "mock": {"endpoint": self.name, "candidate_id": payload["candidate_id"]},
        }


class HttpEndpoint:
    """可选：走回环 HTTP 的客户端，接口与 MockEndpoint 一致（便于替换成真实网关）。"""

    def __init__(self, url: str, timeout: float = 10.0) -> None:
        self.url = url
        self.timeout = timeout
        self.name = "http-endpoint"

    def complete(self, request: dict) -> dict:
        import urllib.request

        body = json.dumps({k: v for k, v in request.items() if not k.startswith("_")}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as response:  # noqa: S310 - 只用于本机回环自测
            return json.loads(response.read().decode("utf-8"))


class _Handler(BaseHTTPRequestHandler):
    endpoint = MockEndpoint()

    def do_GET(self) -> None:  # noqa: N802
        payload = json.dumps({"status": "ok", "endpoint": self.endpoint.name}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(length).decode("utf-8"))
        payload = json.dumps(self.endpoint.complete(request), ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:  # 静默
        return


def serve(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """启动回环 HTTP 模拟端点（仅本机可访问，不对外网开放）。"""
    server = ThreadingHTTPServer((host, port), _Handler)
    return server
