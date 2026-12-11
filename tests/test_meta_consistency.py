"""提示词文件、meta.yaml 与代码常量三者不许漂移。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup import constants  # noqa: E402
from lead_dedup.request_builder import PAIR_PLACEHOLDER, load_prompt  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


class PromptFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.prompt = load_prompt()

    def test_system_text_covers_four_relations(self) -> None:
        for relation in ("same_entity", "affiliated", "different", "uncertain"):
            self.assertIn(relation, self.prompt["system"])
        self.assertIn("不得建议删除", self.prompt["system"])
        self.assertIn("0.90", self.prompt["system"])

    def test_system_text_does_not_mention_credit_code_field(self) -> None:
        self.assertNotIn("uscc", self.prompt["system"].lower())
        self.assertNotIn("信用代码", self.prompt["user_template"])

    def test_user_template_has_single_placeholder(self) -> None:
        self.assertIn(PAIR_PLACEHOLDER, self.prompt["user_template"])
        self.assertEqual(1, self.prompt["user_template"].count(PAIR_PLACEHOLDER))
        self.assertIn("pairs", self.prompt["user_template"])

    @unittest.skipIf(yaml is None, "需要 pyyaml 才能校验 meta.yaml")
    def test_meta_matches_code_constants(self) -> None:
        meta = yaml.safe_load((ROOT / "prompt" / "meta.yaml").read_text(encoding="utf-8"))
        self.assertEqual(constants.PROMPT_ID, meta["prompt_id"])
        self.assertEqual(constants.PROMPT_VERSION, meta["version"])
        self.assertEqual(constants.MODEL_NAME, meta["model"]["name"])
        self.assertEqual(constants.TEMPERATURE, float(meta["parameters"]["temperature"]))
        self.assertEqual(constants.TOP_P, float(meta["parameters"]["top_p"]))
        self.assertEqual(constants.SEED, int(meta["parameters"]["seed"]))
        self.assertEqual(constants.MAX_TOKENS, int(meta["parameters"]["max_tokens"]))
        self.assertEqual("prompt/lead_dedup_v1.md", meta["runtime"]["entry"])
        self.assertTrue((ROOT / meta["output_schema"]).is_file())
        self.assertTrue((ROOT / meta["example_output"]).is_file())
        names = [item["name"] for item in meta["variables"]]
        self.assertIn("pair_json", names)


if __name__ == "__main__":
    unittest.main()
