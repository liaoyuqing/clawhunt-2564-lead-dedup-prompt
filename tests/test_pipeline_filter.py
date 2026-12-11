"""只对 needs_ai=true 的候选对调用模型；输出必须与请求一一对应。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.evaluate import run_batch  # noqa: E402
from lead_dedup.mock_model import MockEndpoint  # noqa: E402
from lead_dedup.postcheck import load_schema, validate_output  # noqa: E402
from lead_dedup.request_builder import load_pairs, select_needs_ai  # noqa: E402


def entry(candidate_id: str) -> dict:
    return {
        "candidate_id": candidate_id,
        "relation": "uncertain",
        "confidence": 0.4,
        "evidence": [{"field": "normalized_name", "a_value": "（缺失）", "b_value": "（缺失）", "reason": "字段缺失"}],
        "suggested_action": "ask",
    }


class NeedsAiFilterTest(unittest.TestCase):
    def test_only_needs_ai_pairs_are_selected(self) -> None:
        records = [
            {"candidate_id": "cand-0001", "needs_ai": True},
            {"candidate_id": "cand-0002", "needs_ai": False},
            {"candidate_id": "cand-0003", "needs_ai": True},
        ]
        selected, skipped = select_needs_ai(records)
        self.assertEqual(["cand-0001", "cand-0003"], [item["candidate_id"] for item in selected])
        self.assertEqual(["cand-0002"], [item["candidate_id"] for item in skipped])
        self.assertEqual("recall_auto_handled", skipped[0]["reason"])

    def test_skipped_pairs_trigger_no_model_call(self) -> None:
        pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        selected, skipped = select_needs_ai(pairs)
        self.assertEqual(30, len(selected))
        self.assertEqual([], skipped)
        endpoint = MockEndpoint()
        run_batch(selected, endpoint=endpoint)
        self.assertEqual(30, endpoint.calls)

        mixed = [dict(pairs[0], needs_ai=True), dict(pairs[1], needs_ai=False)]
        chosen, left_out = select_needs_ai(mixed)
        endpoint = MockEndpoint()
        run_batch(chosen, endpoint=endpoint)
        self.assertEqual(1, endpoint.calls)
        self.assertEqual(1, len(left_out))


class CoverageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = load_schema()
        self.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")[:2]

    def test_missing_candidate_is_a_defect(self) -> None:
        text = json.dumps({"pairs": [entry("cand-0001")]})
        report = validate_output(text, self.pairs, self.schema, records={pair["candidate_id"]: pair for pair in self.pairs})
        codes = [defect["code"] for defect in report["defects"]]
        self.assertIn("missing_candidate", codes)
        self.assertFalse(report["ok"])

    def test_unknown_candidate_is_a_defect(self) -> None:
        text = json.dumps({"pairs": [entry("cand-0001"), entry("cand-0002"), entry("cand-0777")]})
        report = validate_output(text, self.pairs, self.schema, records={pair["candidate_id"]: pair for pair in self.pairs})
        codes = [defect["code"] for defect in report["defects"]]
        self.assertIn("unknown_candidate", codes)

    def test_duplicate_candidate_is_a_defect(self) -> None:
        text = json.dumps({"pairs": [entry("cand-0001"), entry("cand-0001"), entry("cand-0002")]})
        report = validate_output(text, self.pairs, self.schema, records={pair["candidate_id"]: pair for pair in self.pairs})
        codes = [defect["code"] for defect in report["defects"]]
        self.assertIn("duplicate_candidate", codes)

    def test_ungrounded_evidence_is_a_defect(self) -> None:
        pair = self.pairs[0]
        bad = entry(pair["candidate_id"])
        bad["relation"] = "different"
        bad["suggested_action"] = "keep"
        bad["confidence"] = 0.8
        bad["evidence"] = [{"field": "normalized_name", "a_value": "完全不存在的名称", "b_value": "完全不存在的名称", "reason": "编造"}]
        report = validate_output(json.dumps({"pairs": [bad]}), [pair], self.schema, records={pair["candidate_id"]: pair})
        codes = [defect["code"] for defect in report["defects"]]
        self.assertIn("evidence_not_grounded", codes)

    def test_markdown_fence_is_stripped(self) -> None:
        pair = self.pairs[0]
        text = "```json\n" + json.dumps({"pairs": [entry(pair["candidate_id"])]}) + "\n```"
        report = validate_output(text, [pair], self.schema, records={pair["candidate_id"]: pair})
        self.assertTrue(report["schema_ok"])
        self.assertIn("code_fence_stripped", [notice["code"] for notice in report["notices"]])


if __name__ == "__main__":
    unittest.main()
