"""模型端点适配器：离线确定性 stub 与真实 OpenAI 兼容 HTTP 端点共用同一接口。

两者都接收 `build_request()` 产出的请求体，返回 `{"choices":[0]["message"]["content"]}`
形状的响应；`evaluate(adapter=...)` 与 `postcheck` 因此不需要知道背后是哪种端点。

唯一刻意差异是运行记录：mock 运行标记 `network=offline-in-process`，http 运行标记
`network=http-openai-compatible`。96.67% 是**离线 stub 契约层基线**，不是真实模型精度；
真实模型必须用 `--adapter http` 自测后才能对外引用同一个数字。
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

from .constants import MODEL_NAME, RESPONSE_FORMAT, SAMPLING, SEED, TEMPERATURE, TOP_P
from .mock_model import MockEndpoint  # noqa: F401  进程内确定性端点，接口与 HTTP 版一致

Transport = Callable[[dict], dict]


def _transport_body(request: dict) -> dict:
    """剥掉只用于审计的 `_audit` 与传输用 `sampling` 块，返回 chat completions 请求体。

    发出去之前再核一次采样契约：只要 temperature/top_p/seed/response_format 与常量不一致，
    就说明「逐字节可复现」的前提被破坏了，直接抛错而不是悄悄发出去。
    """
    if request.get("temperature") != TEMPERATURE:
        raise ValueError("temperature 必须为 %r，实际 %r" % (TEMPERATURE, request.get("temperature")))
    if request.get("top_p") != TOP_P:
        raise ValueError("top_p 必须为 %r，实际 %r" % (TOP_P, request.get("top_p")))
    if request.get("seed") != SEED:
        raise ValueError("seed 必须为 %r，实际 %r" % (SEED, request.get("seed")))
    response_format = request.get("response_format") or {}
    if response_format.get("type") != RESPONSE_FORMAT:
        raise ValueError("response_format.type 必须为 %r，实际 %r" % (RESPONSE_FORMAT, response_format))
    if request.get("sampling") != dict(SAMPLING):
        raise ValueError("sampling 块与采样契约不一致：%r" % (request.get("sampling"),))
    body = {key: value for key, value in request.items() if key not in ("_audit", "sampling")}
    return body


class HttpEndpoint:
    """OpenAI 兼容 chat completions 端点（客户私有化网关或兼容服务）。

    配置全部来自环境变量：`OPENAI_BASE_URL`（如 `http://127.0.0.1:8000/v1`）、
    `OPENAI_API_KEY`（可选，存在时加 Bearer 头）、`OPENAI_TIMEOUT`（秒）。
    不做重试、不做流式；单对单请求，失败即抛出。`transport` 仅供测试注入，
    不配置真实网络。
    """

    name = "http-openai-compatible"

    def __init__(self, base_url: str | None = None, api_key: str | None = None, timeout: float | None = None, transport: Transport | None = None) -> None:
        self.base_url = (base_url if base_url is not None else os.environ.get("OPENAI_BASE_URL", "")).strip().rstrip("/")
        self.api_key = (api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")).strip()
        timeout_text = os.environ.get("OPENAI_TIMEOUT", "").strip()
        self.timeout = float(timeout if timeout is not None else (timeout_text or 30))
        self.transport = transport
        self.calls = 0
        if self.transport is None and not self.base_url:
            raise RuntimeError("--adapter http 需要设置 OPENAI_BASE_URL（OpenAI 兼容网关地址）")

    @classmethod
    def from_env(cls) -> "HttpEndpoint":
        return cls()

    def complete(self, request: dict) -> dict:
        body = _transport_body(request)
        body.setdefault("model", MODEL_NAME)
        self.calls += 1
        if self.transport is not None:
            return self.transport(body)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        http_request = urllib.request.Request(self.base_url + "/chat/completions", data=data, headers=headers, method="POST")
        with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not payload.get("choices"):
            raise RuntimeError("端点返回缺少 choices：%r" % (payload,))
        return payload


def make_endpoint(adapter: str = "mock"):
    """按名字构造端点；未知名字直接报错，避免悄悄回落到 mock。"""
    name = str(adapter or "mock")
    if name == "mock":
        return MockEndpoint()
    if name == "http":
        return HttpEndpoint.from_env()
    raise ValueError("未知 adapter %r（可选 mock|http）" % name)
