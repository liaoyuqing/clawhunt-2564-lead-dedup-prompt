"""全局约束：只产出建议，任何情况下不删除记录；删除类语义一律判缺陷。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.constants import ACTIONS, RELATION_ACTIONS, RELATIONS  # noqa: E402
from lead_dedup.postcheck import load_schema, validate_output  # noqa: E402
from lead_dedup.request_builder import load_pairs  # noqa: E402

SQL_VERBS = ("delete from", "drop table", "truncate table", "update ", "insert into")


class NoDeleteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = load_schema()
        self.pair = load_pairs(ROOT / "data" / "pairs.jsonl")[0]

    def _report(self, mutate) -> dict:
        entry = {
            "candidate_id": self.pair["candidate_id"],
            "relation": "same_entity",
            "confidence": 0.95,
            "evidence": [{"field": "normalized_name", "a_value": self.pair["a"]["normalized_name"], "b_value": self.pair["b"]["normalized_name"], "reason": "归一名一致"}],
            "suggested_action": "merge",
        }
        mutate(entry)
        return validate_output(json.dumps({"pairs": [entry]}, ensure_ascii=False), [self.pair], self.schema, records={self.pair["candidate_id"]: self.pair})

    def test_action_enum_has_no_delete(self) -> None:
        self.assertNotIn("delete", ACTIONS)
        self.assertNotIn("remove", ACTIONS)
        allowed = {action for actions in RELATION_ACTIONS.values() for action in actions}
        self.assertTrue(allowed <= set(ACTIONS))
        self.assertTrue(allowed <= {"merge", "link", "keep", "ask"})

    def test_relation_delete_is_rejected(self) -> None:
        report = self._report(lambda entry: entry.update(relation="deleted"))
        self.assertFalse(report["ok"])
        self.assertIn("schema_violation", [defect["code"] for defect in report["defects"]])

    def test_action_delete_is_rejected(self) -> None:
        report = self._report(lambda entry: entry.update(suggested_action="delete"))
        self.assertIn("schema_violation", [defect["code"] for defect in report["defects"]])

    def test_extra_delete_flag_is_rejected(self) -> None:
        report = self._report(lambda entry: entry.update(delete=True))
        codes = [defect["code"] for defect in report["defects"]]
        self.assertIn("schema_violation", codes)
        self.assertIn("destructive_instruction", codes)

    def test_delete_wording_in_reason_is_rejected(self) -> None:
        def mutate(entry: dict) -> None:
            entry["evidence"][0]["reason"] = "建议删除该重复记录"

        report = self._report(mutate)
        self.assertIn("destructive_instruction", [defect["code"] for defect in report["defects"]])

    def test_pipeline_declares_zero_side_effects(self) -> None:
        report = self._report(lambda entry: None)
        self.assertEqual({"records_deleted": 0, "applied_actions": 0, "db_writes": 0}, report["guarantees"])
        self.assertTrue(all(item["applied"] is False for item in report["review_queue"]))
        self.assertEqual("L1", report["review_queue"][0]["review_level"])

    def test_source_tree_has_no_destructive_sql(self) -> None:
        offenders = []
        for path in (ROOT / "src").rglob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            for verb in SQL_VERBS:
                if verb in text:
                    offenders.append("%s: %s" % (path.name, verb))
        self.assertEqual([], offenders)


if __name__ == "__main__":
    unittest.main()
