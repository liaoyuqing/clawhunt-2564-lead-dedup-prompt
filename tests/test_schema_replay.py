"""AC1：30 对样例回放全部通过 Schema 校验，且 Schema 真的会拒绝非法输出。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.evaluate import run_batch  # noqa: E402
from lead_dedup.postcheck import load_schema, schema_errors, validate_output  # noqa: E402
from lead_dedup.request_builder import load_pairs  # noqa: E402

GOOD_ENTRY = {
    "candidate_id": "cand-0001",
    "relation": "same_entity",
    "confidence": 0.95,
    "evidence": [
        {"field": "normalized_name", "a_value": "厦门鹭屿供应链管理有限公司", "b_value": "厦门鹭屿供应链管理有限公司", "reason": "归一名完全一致"}
    ],
    "suggested_action": "merge",
}


class SchemaReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.schema = load_schema()
        cls.batch = run_batch(cls.pairs, schema=cls.schema)

    def test_thirty_pairs_all_pass_schema(self) -> None:
        self.assertEqual(30, len(self.batch["rows"]))
        self.assertEqual(30, sum(1 for row in self.batch["rows"] if row["schema_ok"]))

    def test_thirty_pairs_have_no_semantic_defect(self) -> None:
        codes = [code for row in self.batch["rows"] for code in row["defects"]]
        self.assertEqual([], codes)

    def test_every_pair_gets_review_action(self) -> None:
        actions = {row["suggested_action"] for row in self.batch["rows"]}
        self.assertTrue(actions <= {"merge", "link", "keep", "ask"})
        self.assertTrue(all(row["evidence_items"] >= 1 for row in self.batch["rows"]))

    def test_example_output_passes_schema_and_postcheck(self) -> None:
        example = json.loads((ROOT / "schema" / "example_output.json").read_text(encoding="utf-8"))
        self.assertEqual([], schema_errors(example, self.schema))
        batch = [pair for pair in self.pairs if pair["candidate_id"] in ("cand-0001", "cand-0011")]
        report = validate_output(json.dumps(example, ensure_ascii=False), batch, self.schema, records={pair["candidate_id"]: pair for pair in batch})
        self.assertTrue(report["ok"], msg=report["defects"])
        self.assertEqual(["merge", "link"], [item["suggested_action"] for item in report["pairs"]])

    def test_schema_rejects_unknown_relation(self) -> None:
        bad = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
        bad["pairs"][0]["relation"] = "merged"
        self.assertTrue(schema_errors(bad, self.schema))

    def test_schema_rejects_four_evidence_items(self) -> None:
        bad = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
        bad["pairs"][0]["evidence"] = [GOOD_ENTRY["evidence"][0]] * 4
        self.assertTrue(schema_errors(bad, self.schema))

    def test_schema_rejects_confidence_out_of_range(self) -> None:
        for value in (-0.1, 1.1):
            bad = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
            bad["pairs"][0]["confidence"] = value
            self.assertTrue(schema_errors(bad, self.schema), msg="confidence=%r 应被拒绝" % value)

    def test_schema_rejects_extra_and_missing_fields(self) -> None:
        extra = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
        extra["pairs"][0]["note"] = "模型想多说两句"
        self.assertTrue(schema_errors(extra, self.schema))
        missing = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
        del missing["pairs"][0]["suggested_action"]
        self.assertTrue(schema_errors(missing, self.schema))

    def test_schema_rejects_evidence_field_outside_input(self) -> None:
        bad = json.loads(json.dumps({"pairs": [GOOD_ENTRY]}))
        bad["pairs"][0]["evidence"][0]["field"] = "legal_rep"
        self.assertTrue(schema_errors(bad, self.schema))


if __name__ == "__main__":
    unittest.main()
