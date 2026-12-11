"""后置校验的代码冲突判定只读原始记录，投影 payload 里没有代码。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.postcheck import load_schema, validate_output  # noqa: E402
from lead_dedup.request_builder import build_request, codes_differ_hint, load_pairs, load_prompt, pair_payload  # noqa: E402


def payload_of(pair: dict) -> dict:
    """把请求里的投影结构取出来：键集合不含 uscc，模拟「只有 payload」的调用方。"""
    payload, _, _ = pair_payload(pair)
    return payload


def output_for(pair: dict, relation: str = "same_entity", confidence: float = 0.95) -> str:
    entry = {
        "candidate_id": pair["candidate_id"],
        "relation": relation,
        "confidence": confidence,
        "evidence": [
            {
                "field": "normalized_name",
                "a_value": pair["a"].get("normalized_name", "（缺失）"),
                "b_value": pair["b"].get("normalized_name", "（缺失）"),
                "reason": "归一名比对",
            },
        ],
        "suggested_action": "merge" if relation == "same_entity" else "ask",
    }
    return json.dumps({"pairs": [entry]}, ensure_ascii=False)


class RecordsContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.schema = load_schema()
        cls.conflict_pair = next(pair for pair in cls.pairs if pair["candidate_id"] == "cand-0029")

    def test_payload_has_no_codes_but_record_still_downgrades(self) -> None:
        pair = self.conflict_pair
        request = build_request(pair, load_prompt())
        sent = json.dumps(request["messages"], ensure_ascii=False)
        self.assertNotIn("uscc", sent)
        self.assertNotIn(pair["a"]["uscc"], sent)
        self.assertNotIn(pair["b"]["uscc"], sent)
        payload = payload_of(pair)
        self.assertNotIn("uscc", json.dumps(payload, ensure_ascii=False))
        self.assertNotEqual(pair["a"]["uscc"], pair["b"]["uscc"])
        report = validate_output(output_for(pair), [payload], self.schema, records={pair["candidate_id"]: pair})
        self.assertEqual("uncertain", report["pairs"][0]["relation"])
        self.assertEqual("ask", report["pairs"][0]["suggested_action"])
        self.assertEqual(1, report["stats"]["downgraded"])

    def test_same_codes_keep_same_entity(self) -> None:
        pair = next(pair for pair in self.pairs if pair["a"]["uscc"] == pair["b"]["uscc"])
        report = validate_output(output_for(pair), [payload_of(pair)], self.schema, records={pair["candidate_id"]: pair})
        self.assertEqual("same_entity", report["pairs"][0]["relation"])
        self.assertEqual([], report["adjustments"])

    def test_missing_code_keeps_relation_but_caps_confidence(self) -> None:
        pair = json.loads(json.dumps(self.conflict_pair))
        pair["candidate_id"] = "cand-9030"
        pair["b"]["uscc"] = ""
        report = validate_output(output_for(pair), [pair], self.schema, records={pair["candidate_id"]: pair})
        item = report["pairs"][0]
        self.assertEqual("same_entity", item["relation"])
        self.assertEqual("ask", item["suggested_action"])
        self.assertLessEqual(item["confidence"], 0.6)
        self.assertEqual([], report["adjustments"])
        notices = [notice for notice in report["notices"] if notice["code"] == "uscc_unavailable"]
        self.assertEqual(1, len(notices))
        self.assertEqual("info", notices[0]["severity"])
        self.assertEqual(0, report["guarantees"]["records_deleted"])

    def test_payload_only_without_records_is_flagged(self) -> None:
        pair = self.conflict_pair
        report = validate_output(output_for(pair), [payload_of(pair)], self.schema, records=None)
        codes = [notice["code"] for notice in report["notices"]]
        self.assertIn("record_context_missing", codes)
        self.assertNotIn("uscc_conflict_downgraded", codes)
        self.assertEqual([], report["adjustments"])
        self.assertFalse(report["pairs"][0]["record_context"])

    def test_codes_differ_hint_matches_raw_records(self) -> None:
        for pair in self.pairs:
            with self.subTest(candidate=pair["candidate_id"]):
                left = str(pair["a"].get("uscc", "") or "").strip().upper()
                right = str(pair["b"].get("uscc", "") or "").strip().upper()
                if not left or not right:
                    expected = None
                else:
                    expected = left != right
                self.assertEqual(expected, codes_differ_hint(pair))
        self.assertEqual(30, len(self.pairs))


if __name__ == "__main__":
    unittest.main()
