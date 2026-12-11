"""AC3 值级脱敏：白名单拦字段，自由文本里的联系人信息必须被替换且可审计。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.constants import REDACTION_MARK, SIDE_FIELDS  # noqa: E402
from lead_dedup.privacy import find_pii  # noqa: E402
from lead_dedup.request_builder import PIILeakError, build_request, load_pairs, load_prompt, pair_payload  # noqa: E402

CONTACT_VALUES = ("王小明", "13900002030", "wang.xiaoming@daixiu-med.example", "wx_wangxm2030")


class ValueRedactionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.prompt = load_prompt()
        cls.cand0030 = next(pair for pair in cls.pairs if pair["candidate_id"] == "cand-0030")

    def test_cand_0030_request_has_no_contact_values(self) -> None:
        request = build_request(self.cand0030, self.prompt)
        serialized = json.dumps(request, ensure_ascii=False)
        for value in CONTACT_VALUES:
            self.assertNotIn(value, serialized, msg="请求体仍含敏感值 %r" % value)
        audit = request["_audit"]
        self.assertGreaterEqual(audit["redaction_count"], 1)
        self.assertGreaterEqual(audit["sensitive_values_tracked"], 3)
        for field in ("contact_name", "phone", "email", "wechat"):
            self.assertIn(field, audit["dropped_contact_fields"])
        self.assertEqual(0, audit["pii_hits"])
        self.assertEqual([], find_pii(serialized))

    def test_free_text_is_redacted_but_field_set_is_unchanged(self) -> None:
        payload, dropped, redactions = pair_payload(self.cand0030)
        self.assertEqual(set(SIDE_FIELDS), set(payload["a"]))
        self.assertEqual(8, len(payload["a"]))
        self.assertIn(REDACTION_MARK, payload["a"]["scope_summary"])
        self.assertNotIn("王小明", json.dumps(payload, ensure_ascii=False))
        self.assertIn("contact_name", dropped)
        self.assertEqual(["a:scope_summary:1"], redactions)

    def test_thirty_requests_are_clean_and_audited(self) -> None:
        for pair in self.pairs:
            with self.subTest(candidate=pair["candidate_id"]):
                request = build_request(pair, self.prompt)
                serialized = json.dumps(request, ensure_ascii=False)
                self.assertEqual([], find_pii(serialized))
                self.assertEqual(0, request["_audit"]["pii_hits"])
                self.assertEqual(len(request["_audit"]["redactions"]), request["_audit"]["redaction_count"])
                for item in request["_audit"]["redactions"]:
                    side, field, _ = item.split(":")
                    self.assertIn(side, ("a", "b"))
                    self.assertIn(field, SIDE_FIELDS)
        self.assertEqual(30, len(self.pairs))

    def test_pii_in_free_text_after_redaction_still_fails_closed(self) -> None:
        pair = json.loads(json.dumps(self.cand0030))
        pair["a"]["scope_summary"] = "备选联系电话 13800001111；" + pair["a"]["scope_summary"]
        with self.assertRaises(PIILeakError):
            build_request(pair, self.prompt)


if __name__ == "__main__":
    unittest.main()
