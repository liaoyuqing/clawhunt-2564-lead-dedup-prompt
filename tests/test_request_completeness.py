"""请求完整性：30 条请求的字段集合、字段值与字节数逐条可重建。

这道检查对着「白名单投影可能丢字段/改数据」的怀疑：不只断言投影后的键集合
恰为 SIDE_FIELDS、值与源数据逐字段相等，还把请求体里真正发送出去的 user 消息
反解析回结构逐字段比对，并与 evidence/accuracy-run.json 记录的每对请求字节数
对齐——字段被丢、被改写或渲染不同，都会在这里变红。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.constants import SIDE_FIELDS  # noqa: E402
from lead_dedup.mock_model import parse_pair_from_user  # noqa: E402
from lead_dedup.request_builder import build_request, load_pairs, load_prompt, pair_payload  # noqa: E402

EVIDENCE = ROOT / "evidence" / "accuracy-run.json"


def _expected_side(side: dict) -> dict:
    """源数据按 SIDE_FIELDS 白名单、None 落空串后的期望投影。"""
    return {field: ("" if side.get(field) is None else str(side[field])) for field in SIDE_FIELDS}


class RequestCompletenessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
        cls.prompt = load_prompt()
        cls.evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        cls.recorded_bytes = {str(row["candidate_id"]): row["request_bytes"] for row in cls.evidence["rows"]}

    def test_side_payload_keeps_every_field_unchanged(self) -> None:
        for pair in self.pairs:
            payload, dropped = pair_payload(pair)
            for side in ("a", "b"):
                with self.subTest(candidate=pair["candidate_id"], side=side):
                    raw = pair[side]
                    for field in SIDE_FIELDS:
                        self.assertIn(field, raw, msg="源数据缺少字段 %s" % field)
                    self.assertEqual(set(SIDE_FIELDS), set(payload[side]))
                    self.assertEqual(_expected_side(raw), payload[side])
                    self.assertEqual(8, len(payload[side]))
                    self.assertNotIn("uscc", payload[side])
            self.assertIn("uscc", dropped)
        self.assertEqual(30, len(self.pairs))

    def test_sent_user_message_carries_the_projected_payload(self) -> None:
        for pair in self.pairs:
            with self.subTest(candidate=pair["candidate_id"]):
                request = build_request(pair, self.prompt)
                user = next(message["content"] for message in request["messages"] if message["role"] == "user")
                payload, _ = pair_payload(pair)
                rendered = json.dumps(payload, ensure_ascii=False, indent=2)
                self.assertIn(rendered, user)
                sent = parse_pair_from_user(user)
                self.assertEqual(payload, sent)
                for side in ("a", "b"):
                    self.assertEqual(set(SIDE_FIELDS), set(sent[side]))
                    self.assertEqual(_expected_side(pair[side]), sent[side])

    def test_request_bytes_match_the_recorded_run(self) -> None:
        self.assertEqual(30, len(self.recorded_bytes))
        measured = {}
        for pair in self.pairs:
            request = build_request(pair, self.prompt)
            measured[pair["candidate_id"]] = request["_audit"]["request_bytes"]
            with self.subTest(candidate=pair["candidate_id"]):
                self.assertEqual(self.recorded_bytes[pair["candidate_id"]], measured[pair["candidate_id"]])
        self.assertEqual(set(self.recorded_bytes), set(measured))
        self.assertEqual(sum(self.recorded_bytes.values()), sum(measured.values()))

    def test_same_pair_built_twice_is_byte_identical(self) -> None:
        for pair in self.pairs:
            with self.subTest(candidate=pair["candidate_id"]):
                first = json.dumps(build_request(pair, self.prompt), ensure_ascii=False).encode("utf-8")
                second = json.dumps(build_request(pair, self.prompt), ensure_ascii=False).encode("utf-8")
                self.assertEqual(first, second)
                self.assertEqual(len(first), len(second))


if __name__ == "__main__":
    unittest.main()
