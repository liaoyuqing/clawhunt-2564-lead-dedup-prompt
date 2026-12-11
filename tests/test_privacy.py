"""AC3：任何一对样例的模型请求体都不含手机号、邮箱与联系人姓名。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.privacy import find_pii  # noqa: E402
from lead_dedup.request_builder import PIILeakError, build_request, load_pairs, load_prompt  # noqa: E402

CONTACT_NAME = "林某"
PHONE = "13800001234"
EMAIL = "contact@luyu-sc.example"


class PrivacyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.prompt = load_prompt()

    def test_thirty_requests_have_no_pii(self) -> None:
        hits = []
        for pair in self.pairs:
            request = build_request(pair, self.prompt)
            serialized = json.dumps(request, ensure_ascii=False)
            hits.extend(find_pii(serialized))
            messages_text = json.dumps(request["messages"], ensure_ascii=False)
            self.assertNotIn("uscc", messages_text)
            self.assertNotIn(pair["a"]["uscc"], messages_text)
            self.assertNotIn(pair["b"]["uscc"], messages_text)
            self.assertNotIn("90", request["_audit"].get("dropped_contact_fields", []))
        self.assertEqual([], hits)

    def test_contact_keys_are_dropped_not_sent(self) -> None:
        pair = json.loads(json.dumps(self.pairs[0]))
        pair["a"].update({"contact_name": CONTACT_NAME, "phone": PHONE, "email": EMAIL, "wechat": "linmou_wechat"})
        pair["b"]["contact_person"] = CONTACT_NAME
        request = build_request(pair, self.prompt)
        serialized = json.dumps(request, ensure_ascii=False)
        self.assertNotIn(CONTACT_NAME, serialized)
        self.assertNotIn(PHONE, serialized)
        self.assertNotIn(EMAIL, serialized)
        self.assertIn("contact_name", request["_audit"]["dropped_contact_fields"])
        self.assertIn("contact_person", request["_audit"]["dropped_contact_fields"])
        self.assertEqual(0, request["_audit"]["pii_hits"])

    def test_pii_smuggled_into_scope_summary_fails_closed(self) -> None:
        pair = json.loads(json.dumps(self.pairs[0]))
        # 未登记为联系人字段的陌生手机号：值级脱敏无从替换，必须在发送前拒发。
        pair["a"]["scope_summary"] = "供应链管理服务；备用电话 13800009999；"
        with self.assertRaises(PIILeakError):
            build_request(pair, self.prompt)

    def test_request_shape(self) -> None:
        request = build_request(self.pairs[0], self.prompt)
        self.assertEqual(["system", "user"], [message["role"] for message in request["messages"]])
        self.assertEqual("json_object", request["response_format"]["type"])
        self.assertEqual(0.0, request["temperature"])
        self.assertEqual("lead_dedup", request["metadata"]["task"])
        self.assertEqual("cand-0001", request["_audit"]["candidate_id"])


if __name__ == "__main__":
    unittest.main()
