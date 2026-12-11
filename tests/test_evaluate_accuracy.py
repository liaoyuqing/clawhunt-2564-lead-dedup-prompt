"""AC4：30 对样例在模拟模型端点上跑完，relation 准确率不低于 80%。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.evaluate import ACCURACY_FLOOR, evaluate, format_report  # noqa: E402


class AccuracyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = evaluate()

    def test_accuracy_meets_floor(self) -> None:
        accuracy = self.result["accuracy"]
        self.assertGreaterEqual(accuracy["final"]["value"], ACCURACY_FLOOR)
        self.assertTrue(accuracy["passed"])
        self.assertGreaterEqual(accuracy["final"]["correct"], 24)

    def test_all_thirty_pairs_pass_schema(self) -> None:
        counts = self.result["counts"]
        self.assertEqual(30, counts["selected"])
        self.assertEqual(30, counts["schema_pass"])
        self.assertEqual([], counts["defect_codes"])

    def test_no_pii_and_no_side_effects(self) -> None:
        counts = self.result["counts"]
        self.assertEqual(0, counts["pii_hits_total"])
        self.assertEqual(0, counts["records_deleted"])
        self.assertEqual(0, counts["applied_actions"])

    def test_label_distribution_and_per_label_recall(self) -> None:
        self.assertEqual(
            {"same_entity": 10, "affiliated": 10, "different": 8, "uncertain": 2},
            {label: stats["total"] for label, stats in self.result["by_label"].items()},
        )
        for label, stats in self.result["by_label"].items():
            self.assertGreaterEqual(stats["correct"] / stats["total"], 0.8, msg=label)

    def test_uscc_conflict_case_was_downgraded(self) -> None:
        self.assertIn("cand-0029", self.result["adjusted_candidates"])
        row = next(item for item in self.result["rows"] if item["candidate_id"] == "cand-0029")
        self.assertEqual("same_entity", row["raw_relation"])
        self.assertEqual("uncertain", row["final_relation"])
        self.assertFalse(row["raw_correct"])
        self.assertTrue(row["final_correct"])

    def test_report_is_printable(self) -> None:
        text = format_report(self.result)
        self.assertIn("ACCURACY OK", text)
        print("\n" + text)


if __name__ == "__main__":
    unittest.main()
