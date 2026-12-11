#!/usr/bin/env python
"""可复现性检查：两次独立运行必须得到逐字节相同的结果。

检查四层，任意一层不一致即 exit 1：
  1. 同一进程内 evaluate() 连跑两次（各自 build_request -> MockEndpoint -> postcheck），
     固定 generated_at 后两次写出的运行记录 JSON 字节相同；忽略时间戳字段后，
     结构化结果（准确率、混淆矩阵、逐对行）深比较也相同；
  2. 30 对样例各连续调用 build_request 两次，序列化请求字节相同；
  3. `scripts/lead_dedup.py demo --candidate cand-0029` 的 stdout 跑两次逐字节比对；
  4. `scripts/lead_dedup.py evaluate --generated-at ...` 的 stdout 跑两次逐字节比对。

    python scripts/determinism_check.py

末行 DETERMINISM OK (2 runs identical, N pairs, sha256=...)，退出码 0 表示全部一致。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.constants import SAMPLING  # noqa: E402
from lead_dedup.evaluate import evaluate  # noqa: E402
from lead_dedup.request_builder import build_request, load_pairs, load_prompt  # noqa: E402

FIXED_AT = "2026-01-01T00:00:00Z"
TIMESTAMP_KEYS = ("generated_at", "created_at", "timestamp", "run_at")
PY = sys.executable


def _env() -> dict:
    """子进程用干净环境：显式固定时间戳，不让外部 SOURCE_DATE_EPOCH 影响本检查。"""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("SOURCE_DATE_EPOCH", None)
    return env


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, *args], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=_env(),
    )


def _strip_timestamps(obj):
    """去掉时间戳字段后的副本；其余字段原样保留，供逐字段深比较。"""
    if isinstance(obj, dict):
        return {key: _strip_timestamps(value) for key, value in obj.items() if key not in TIMESTAMP_KEYS}
    if isinstance(obj, list):
        return [_strip_timestamps(value) for value in obj]
    return obj


def _canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _first_difference(left, right, path: str = "") -> str | None:
    """返回第一个差异的路径；完全相等返回 None。"""
    if type(left) is not type(right):
        return "%s (类型 %s != %s)" % (path or "/", type(left).__name__, type(right).__name__)
    if isinstance(left, dict):
        if set(left) != set(right):
            missing = sorted(set(left) - set(right))
            extra = sorted(set(right) - set(left))
            return "%s (缺 %s / 多 %s)" % (path or "/", missing or "-", extra or "-")
        for key in sorted(left):
            found = _first_difference(left[key], right[key], path + "/" + str(key))
            if found:
                return found
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return "%s (长度 %d != %d)" % (path or "/", len(left), len(right))
        for index, (a_item, b_item) in enumerate(zip(left, right)):
            found = _first_difference(a_item, b_item, path + "/%d" % index)
            if found:
                return found
        return None
    if left != right:
        return "%s (%r != %r)" % (path or "/", left, right)
    return None


def check_evaluate_twice(tmpdir: Path) -> tuple[str | None, str, int]:
    """同一进程两次完整评测：比较 JSON 字节与去掉时间戳后的结构化结果。"""
    paths = [tmpdir / "run-1.json", tmpdir / "run-2.json"]
    results = [evaluate(record_path=str(path), generated_at=FIXED_AT) for path in paths]
    payloads = [path.read_bytes() for path in paths]
    digest = hashlib.sha256(payloads[0]).hexdigest()
    if payloads[0] != payloads[1]:
        structured = _first_difference(_strip_timestamps(results[0]), _strip_timestamps(results[1]))
        return ("evaluate() 两次写出的 JSON 字节不同（结构化差异：%s）" % (structured or "无")), digest, len(results[0]["rows"])
    structured = _first_difference(_strip_timestamps(results[0]), _strip_timestamps(results[1]))
    if structured:
        return "evaluate() 两次结构化结果不同：%s" % structured, digest, len(results[0]["rows"])
    if results[0]["generated_at"] != FIXED_AT:
        return "generated_at 未被固定（实际 %r）" % results[0]["generated_at"], digest, len(results[0]["rows"])
    if results[0]["sampling"] != SAMPLING:
        return "采样契约与常量不一致：%r" % (results[0]["sampling"],), digest, len(results[0]["rows"])
    if not any(row["redactions"] for row in results[0]["rows"]):
        return "没有任何值级脱敏记录，cand-0030 的脱敏样例未被覆盖", digest, len(results[0]["rows"])
    return None, digest, len(results[0]["rows"])


def check_request_bytes(pairs: list[dict], prompt: dict) -> str | None:
    """30 对各自连续两次构造请求，序列化字节必须一致。"""
    for pair in pairs:
        first = json.dumps(build_request(pair, prompt), ensure_ascii=False).encode("utf-8")
        second = json.dumps(build_request(pair, prompt), ensure_ascii=False).encode("utf-8")
        if first != second:
            return "%s 的请求字节不一致" % pair.get("candidate_id")
    return None


def check_same_stdout(name: str, args: list[str]) -> str | None:
    """同一命令跑两次，stdout 与退出码必须一致。"""
    outputs = [_run(args) for _ in range(2)]
    for index, proc in enumerate(outputs, start=1):
        if proc.returncode != 0:
            return "%s 第 %d 次运行退出码 %d：%s" % (name, index, proc.returncode, (proc.stderr or "").strip()[:300])
    if outputs[0].stdout != outputs[1].stdout:
        return "%s 两次 stdout 不同" % name
    return None


def main() -> int:
    pairs = load_pairs(ROOT / "data" / "pairs.jsonl")
    prompt = load_prompt()
    failures: list[str] = []
    print("== determinism check ==")
    print("fixed generated_at %s | pairs %d | python %s" % (FIXED_AT, len(pairs), sys.version.split()[0]))

    with tempfile.TemporaryDirectory(prefix="dedup-determinism-") as raw:
        tmpdir = Path(raw)
        error, digest, rows = check_evaluate_twice(tmpdir)
        if error:
            failures.append(error)
        print("evaluate() x2        %s  rows %d  sha256 %s" % ("IDENTICAL" if not error else "DIFF", rows, digest))
        print("sampling fixed       temperature=%.1f top_p=%.1f seed=%d response_format=%s" % (
            SAMPLING["temperature"], SAMPLING["top_p"], SAMPLING["seed"], SAMPLING["response_format"],
        ))

        cli_record = tmpdir / "cli-evaluate.json"
        error = check_same_stdout("lead_dedup.py evaluate", ["scripts/lead_dedup.py", "evaluate", "--record", str(cli_record), "--generated-at", FIXED_AT])
        if error:
            failures.append(error)
        print("evaluate stdout x2   %s  记录 %d 字节" % ("IDENTICAL" if not error else "DIFF", cli_record.stat().st_size if cli_record.exists() else 0))

    error = check_request_bytes(pairs, prompt)
    if error:
        failures.append(error)
    print("build_request x2      %s  %d 对 x 2 次 = %d 条请求" % ("IDENTICAL" if not error else "DIFF", len(pairs), len(pairs) * 2))

    error = check_same_stdout("lead_dedup.py demo --candidate cand-0029", ["scripts/lead_dedup.py", "demo", "--candidate", "cand-0029"])
    if error:
        failures.append(error)
    print("demo stdout x2        %s" % ("IDENTICAL" if not error else "DIFF"))

    if failures:
        print("")
        for item in failures:
            print("[FAIL] %s" % item)
        print("")
        print("DETERMINISM FAIL")
        return 1
    print("")
    print("DETERMINISM OK (2 runs identical, %d pairs, sha256=%s)" % (len(pairs), digest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
