"""AC2：信用代码不同却判 same_entity 时，后置校验强制降级为 uncertain 并报出。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.postcheck import load_schema, validate_output  # noqa: E402

CODE_A = "91000000MAF1C0901K"
CODE_B = "91000000MAF1C0902L"

SIDE = {
    "registered_name": "厦门示例甲科技有限公司",
    "normalized_name": "厦门示例甲科技有限公司",
    "industry": "软件开发",
    "city": "厦门",
    "scale": "20-49人",
    "website_domain": "shili-jia.example",
    "scope_summary": "软件开发；信息系统集成服务；技术咨询。",
    "source_channel": "官网表单",
}


def make_pair(uscc_a: str, uscc_b: str) -> dict:
    return {
        "candidate_id": "cand-9001",
        "needs_ai": True,
        "similarity": 0.97,
        "match_rules": ["normalized_name_exact", "domain_equal"],
        "a": dict(SIDE, uscc=uscc_a),
        "b": dict(SIDE, uscc=uscc_b, source_channel="第三方名录"),
    }


def output(relation: str = "same_entity", action: str = "merge", confidence: float = 0.95) -> str:
    entry = {
        "candidate_id": "cand-9001",
        "relation": relation,
        "confidence": confidence,
        "evidence": [
            {"field": "normalized_name", "a_value": "厦门示例甲科技有限公司", "b_value": "厦门示例甲科技有限公司", "reason": "归一名完全一致"},
            {"field": "website_domain", "a_value": "shili-jia.example", "b_value": "shili-jia.example", "reason": "官网域名一致"},
        ],
        "suggested_action": action,
    }
    return json.dumps({"pairs": [entry]}, ensure_ascii=False)


class UsccConflictTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = load_schema()

    def test_conflict_downgrades_same_entity_to_uncertain(self) -> None:
        pair = make_pair(CODE_A, CODE_B)
        report = validate_output(output("same_entity", "merge", 0.95), [pair], self.schema, records={"cand-9001": pair})
        item = report["pairs"][0]
        self.assertEqual("uncertain", item["relation"])
        self.assertEqual("ask", item["suggested_action"])
        self.assertLessEqual(item["confidence"], 0.5)
        self.assertEqual(1, len(report["adjustments"]))
        adjustment = report["adjustments"][0]
        self.assertEqual(("same_entity", "uncertain"), (adjustment["before"], adjustment["after"]))
        self.assertEqual("uscc_conflict", adjustment["reason"])
        self.assertTrue(report["ok"], msg=report["defects"])

    def test_conflict_is_reported_at_validation_layer(self) -> None:
        pair = make_pair(CODE_A, CODE_B)
        report = validate_output(output("same_entity", "merge", 0.95), [pair], self.schema, records={"cand-9001": pair})
        codes = [notice["code"] for notice in report["notices"]]
        self.assertIn("uscc_conflict_downgraded", codes)
        notice = next(item for item in report["notices"] if item["code"] == "uscc_conflict_downgraded")
        self.assertEqual("warn", notice["severity"])
        self.assertEqual(1, report["stats"]["downgraded"])
        self.assertEqual(0, report["guarantees"]["records_deleted"])

    def test_same_code_keeps_same_entity(self) -> None:
        pair = make_pair(CODE_A, CODE_A)
        report = validate_output(output(), [pair], self.schema, records={"cand-9001": pair})
        item = report["pairs"][0]
        self.assertEqual("same_entity", item["relation"])
        self.assertEqual("merge", item["suggested_action"])
        self.assertEqual([], report["adjustments"])

    def test_missing_code_does_not_downgrade(self) -> None:
        pair = make_pair(CODE_A, "")
        report = validate_output(output(), [pair], self.schema, records={"cand-9001": pair})
        self.assertEqual("same_entity", report["pairs"][0]["relation"])
        self.assertEqual([], report["adjustments"])
        self.assertEqual("ask", report["pairs"][0]["suggested_action"])
        self.assertLessEqual(report["pairs"][0]["confidence"], 0.6)
        notices = [notice for notice in report["notices"] if notice["code"] == "uscc_unavailable"]
        self.assertEqual(1, len(notices))
        self.assertEqual("info", notices[0]["severity"])

    def test_conflict_does_not_touch_affiliated(self) -> None:
        pair = make_pair(CODE_A, CODE_B)
        report = validate_output(output("affiliated", "link", 0.83), [pair], self.schema, records={"cand-9001": pair})
        item = report["pairs"][0]
        self.assertEqual("affiliated", item["relation"])
        self.assertEqual([], report["adjustments"])

    def test_real_sample_cand_0029_is_downgraded(self) -> None:
        pairs = [json.loads(line) for line in (ROOT / "data" / "pairs.jsonl").read_text(encoding="utf-8").splitlines()]
        pair = next(item for item in pairs if item["candidate_id"] == "cand-0029")
        self.assertNotEqual(pair["a"]["uscc"], pair["b"]["uscc"])
        report = validate_output(output("same_entity", "merge", 0.95).replace("cand-9001", "cand-0029"), [pair], self.schema, records={"cand-0029": pair})
        self.assertEqual("uncertain", report["pairs"][0]["relation"])
        self.assertEqual(1, report["stats"]["downgraded"])

    def test_payload_only_is_explicitly_flagged(self) -> None:
        # 只给投影后的 payload、不给原始记录：不得静默通过，必须留下可检索的告警。
        pair = make_pair(CODE_A, CODE_B)
        payload = {key: pair[key] for key in ("candidate_id", "similarity", "match_rules")}
        payload["a"] = {key: value for key, value in pair["a"].items() if key != "uscc"}
        payload["b"] = {key: value for key, value in pair["b"].items() if key != "uscc"}
        report = validate_output(output("same_entity", "merge", 0.95), [payload], self.schema)
        codes = [notice["code"] for notice in report["notices"]]
        self.assertIn("record_context_missing", codes)
        notice = next(item for item in report["notices"] if item["code"] == "record_context_missing")
        self.assertEqual("warn", notice["severity"])
        self.assertEqual([], report["adjustments"])
        self.assertFalse(report["pairs"][0]["record_context"])


if __name__ == "__main__":
    unittest.main()
