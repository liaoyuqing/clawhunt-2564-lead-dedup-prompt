"""端点适配器：mock 与 http 共用接口，http 请求体固定采样契约。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.evaluate import evaluate  # noqa: E402
from lead_dedup.model_adapter import HttpEndpoint, make_endpoint  # noqa: E402
from lead_dedup.request_builder import build_request, load_pairs, load_prompt  # noqa: E402


class AdapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.prompt = load_prompt()

    def test_http_transport_body_is_fixed_and_codetag_free(self) -> None:
        captured: list[dict] = []

        def transport(body: dict) -> dict:
            captured.append(json.loads(json.dumps(body)))
            return {"choices": [{"message": {"content": "{\"pairs\": []}"}}]}

        endpoint = HttpEndpoint(base_url="http://127.0.0.1:9/v1", transport=transport)
        pair = next(item for item in self.pairs if item["candidate_id"] == "cand-0030")
        request = build_request(pair, self.prompt)
        endpoint.complete(request)
        self.assertEqual(1, len(captured))
        body = captured[0]
        self.assertNotIn("_audit", body)
        self.assertNotIn("sampling", body)
        self.assertEqual(0.0, body["temperature"])
        self.assertEqual(1.0, body["top_p"])
        self.assertEqual(0, body["seed"])
        self.assertEqual({"type": "json_object"}, body["response_format"])
        self.assertEqual(["system", "user"], [message["role"] for message in body["messages"]])
        serialized = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("uscc", serialized)
        self.assertNotIn("王小明", serialized)
        self.assertNotIn("13900002030", serialized)

    def test_http_rejects_tampered_sampling(self) -> None:
        endpoint = HttpEndpoint(base_url="http://127.0.0.1:9/v1", transport=lambda body: {"choices": []})
        request = build_request(self.pairs[0], self.prompt)
        for key, value in (("temperature", 0.7), ("top_p", 0.9), ("seed", 5)):
            tampered = json.loads(json.dumps(request))
            tampered[key] = value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    endpoint.complete(tampered)

    def test_make_endpoint_names(self) -> None:
        self.assertEqual("MockEndpoint", type(make_endpoint("mock")).__name__)
        with self.assertRaises(ValueError):
            make_endpoint("grpc")
        saved = {key: os.environ.pop(key, None) for key in ("OPENAI_BASE_URL", "OPENAI_API_KEY")}
        try:
            with self.assertRaises(RuntimeError):
                make_endpoint("http")
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value

    def test_evaluate_records_adapter_and_sampling(self) -> None:
        result = evaluate()
        self.assertEqual("mock", result["adapter"])
        self.assertEqual("offline-in-process", result["network"])
        self.assertEqual({"temperature": 0.0, "top_p": 1.0, "seed": 0, "response_format": "json_object"}, result["sampling"])
        self.assertEqual(30, result["counts"]["selected"])


if __name__ == "__main__":
    unittest.main()
