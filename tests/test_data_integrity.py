"""样例与标注的完整性：数量、分布、虚构标记、字段口径、可复现生成。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.append(str(ROOT / "scripts"))  # append：避免 scripts/lead_dedup.py 遮蔽 src 下的同名包

from lead_dedup.privacy import find_pii  # noqa: E402
from lead_dedup.request_builder import load_pairs  # noqa: E402

import build_samples  # noqa: E402

RULE_VOCABULARY = {
    "normalized_name_exact",
    "normalized_name_ratio>=0.90",
    "normalized_name_ratio>=0.75",
    "brand_token_equal",
    "city_equal",
    "domain_equal",
    "industry_equal",
    "scope_overlap>=0.50",
    "source_channel_equal",
}
NAME_CODE_EXCEPTION = {"cand-0029"}  # 故意构造的信用代码冲突样例


def labels_path() -> Path:
    return ROOT / "data" / "labels.jsonl"


def load_labels() -> list[dict]:
    return [json.loads(line) for line in labels_path().read_text(encoding="utf-8").splitlines() if line.strip()]


class DataIntegrityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.labels = load_labels()

    def test_counts_and_ids_align(self) -> None:
        self.assertEqual(30, len(self.pairs))
        self.assertEqual(30, len(self.labels))
        self.assertEqual([pair["candidate_id"] for pair in self.pairs], [label["candidate_id"] for label in self.labels])

    def test_label_distribution(self) -> None:
        counts = {}
        for label in self.labels:
            counts[label["label"]] = counts.get(label["label"], 0) + 1
        self.assertEqual({"same_entity": 10, "affiliated": 10, "different": 8, "uncertain": 2}, counts)

    def test_fictional_conventions(self) -> None:
        for pair in self.pairs:
            for side in ("a", "b"):
                record = pair[side]
                self.assertLessEqual(len(record["scope_summary"]), 200, msg=pair["candidate_id"])
                domain = record["website_domain"]
                if domain:
                    self.assertTrue(domain.endswith(".example"), msg=domain)
                uscc = record["uscc"]
                self.assertEqual(18, len(uscc))
                self.assertTrue(uscc.startswith("91000000"), msg=uscc)
                self.assertTrue(all(char in "0123456789ABCDEFGHJKLMNPQRTUWXY" for char in uscc))

    def test_scope_summary_is_never_over_200(self) -> None:
        worst = max(len(pair[side]["scope_summary"]) for pair in self.pairs for side in ("a", "b"))
        self.assertLessEqual(worst, 200)

    def test_no_pii_anywhere_in_data(self) -> None:
        # cand-0030 是唯一一条「故意把联系人信息混进自由文本」的脱敏样例；
        # 其余 29 条不得含任何电话/邮箱/证件号。
        for pair in self.pairs:
            hits = find_pii(json.dumps(pair, ensure_ascii=False))
            if pair["candidate_id"] == "cand-0030":
                self.assertTrue(hits, msg="脱敏样例必须真的含敏感值才能测到替换")
                self.assertIn("王小明", pair["a"]["scope_summary"])
            else:
                self.assertEqual([], hits, msg=pair["candidate_id"])
        self.assertEqual([], find_pii("\n".join(json.dumps(label, ensure_ascii=False) for label in self.labels)))

    def test_name_to_code_is_consistent(self) -> None:
        seen: dict[str, set] = {}
        for pair in self.pairs:
            if pair["candidate_id"] in NAME_CODE_EXCEPTION:
                continue
            for side in ("a", "b"):
                record = pair[side]
                seen.setdefault(record["normalized_name"], set()).add(record["uscc"])
        conflicts = {name: codes for name, codes in seen.items() if len(codes) > 1}
        self.assertEqual({}, conflicts)

    def test_similarity_and_rules(self) -> None:
        for pair in self.pairs:
            self.assertTrue(pair["needs_ai"])
            self.assertGreaterEqual(pair["similarity"], 0.0)
            self.assertLessEqual(pair["similarity"], 1.0)
            self.assertTrue(pair["match_rules"], msg=pair["candidate_id"])
            unknown = set(pair["match_rules"]) - RULE_VOCABULARY
            self.assertEqual(set(), unknown, msg=pair["candidate_id"])

    def test_labels_carry_facts(self) -> None:
        for label in self.labels:
            self.assertIn(label["label"], ("same_entity", "affiliated", "different", "uncertain"))
            self.assertGreaterEqual(len(label["fact"]), 10)
            self.assertEqual("manual-baseline-v1", label["annotated_by"])

    def test_data_files_match_generator(self) -> None:
        pairs_text, labels_text = build_samples.build()
        self.assertEqual((ROOT / "data" / "pairs.jsonl").read_text(encoding="utf-8"), pairs_text)
        self.assertEqual(labels_path().read_text(encoding="utf-8"), labels_text)


if __name__ == "__main__":
    unittest.main()
