#!/usr/bin/env python
"""一键离线自检：编译 -> 数据一致性 -> Schema 回放 -> 准确率 -> 请求完整性 -> 脱敏 -> 原始记录校验 -> 适配器契约 -> 单元测试 -> 可复现性。

全部步骤只读本地文件、不联网、不读任何凭据；末尾按步打印结果，最后一行是
OFFLINE OK 或 OFFLINE FAIL，退出码 0 表示全绿。

    python scripts/run_offline.py
    python scripts/run_offline.py --no-evidence   # 不写 evidence/ 日志
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
PY = sys.executable
STEPS = 10
EVIDENCE_AT = "2026-12-12T00:00:00Z"  # 固定证据时间戳：两次 run_offline 的 accuracy-run.json 逐字节相同


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def run_step(name: str, args: list[str], log_name: str | None, evidence: bool) -> tuple[int, str]:
    proc = subprocess.run(
        args, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env()
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    if evidence and log_name:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        shown = ["python" if arg == PY else arg for arg in args]
        header = "== %s ==\ncommand: %s\n\n" % (name, " ".join(shown))
        (EVIDENCE / log_name).write_text(header + output, encoding="utf-8")
    return proc.returncode, output


def count_py_files() -> int:
    total = 0
    for folder in ("src", "tests", "scripts"):
        total += len(list((ROOT / folder).rglob("*.py")))
    return total


def parse_accuracy(output: str) -> re.Match | None:
    return re.search(r"final relation accuracy\s+(\d+)/(\d+) = ([0-9.]+)%", output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线一键自检")
    parser.add_argument("--no-evidence", action="store_true", help="不写 evidence/ 日志")
    args = parser.parse_args(argv)
    evidence = not args.no_evidence
    results: list[tuple[str, bool, str]] = []

    code, _ = run_step("compileall", [PY, "-m", "compileall", "-q", "src", "tests", "scripts"], "compileall.log", evidence)
    files = count_py_files()
    results.append(("compileall", code == 0, "%d 个 .py 文件" % files))

    code, output = run_step("data check", [PY, "scripts/build_samples.py", "--check"], "data-check.log", evidence)
    data_line = next((line for line in output.splitlines() if line.startswith("DATA")), "DATA FAIL")
    results.append(("data check", code == 0 and data_line.startswith("DATA OK"), data_line))

    code, output = run_step("schema replay", [PY, "scripts/lead_dedup.py", "validate"], "schema-replay.log", evidence)
    replay = re.search(r"SCHEMA REPLAY OK \((\d+)/(\d+)\)", output)
    replay_text = "SCHEMA REPLAY OK %s/%s" % replay.groups() if replay else "SCHEMA REPLAY FAIL"
    results.append(("schema replay", bool(replay), replay_text))

    code, output = run_step(
        "accuracy eval",
        [PY, "scripts/lead_dedup.py", "evaluate", "--generated-at", EVIDENCE_AT],
        "accuracy.log",
        evidence,
    )
    accuracy = parse_accuracy(output)
    acc_text = "%s/%s = %s%%" % accuracy.groups() if accuracy else "FAILED"
    results.append(("accuracy eval", code == 0 and "ACCURACY OK" in output and accuracy is not None, acc_text))

    code, output = run_step(
        "request completeness",
        [PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_request_completeness.py", "-v"],
        "request-completeness.log",
        evidence,
    )
    ran = re.search(r"Ran (\d+) tests?", output)
    completeness_text = ("%s 个用例通过（30 对 x 两侧 8 字段 + 30 条请求字节）" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("request completeness", code == 0 and bool(ran), completeness_text))

    code, output = run_step(
        "pii redaction",
        [PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_pii_redaction.py", "-v"],
        "pii-redaction.log",
        evidence,
    )
    ran = re.search(r"Ran (\d+) tests?", output)
    pii_text = ("%s 个用例通过（cand-0030 值级替换 + 30 条请求零命中）" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("pii redaction", code == 0 and bool(ran), pii_text))

    code, output = run_step(
        "postcheck records",
        [PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_postcheck_records.py", "-v"],
        "postcheck-records.log",
        evidence,
    )
    ran = re.search(r"Ran (\d+) tests?", output)
    records_text = ("%s 个用例通过（原始记录判冲突 + 缺码告警）" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("postcheck records", code == 0 and bool(ran), records_text))

    code, output = run_step(
        "adapter contract",
        [PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_model_adapter.py", "-v"],
        "model-adapter.log",
        evidence,
    )
    ran = re.search(r"Ran (\d+) tests?", output)
    adapter_text = ("%s 个用例通过（temperature=0 / seed=0 / 无 _audit）" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("adapter contract", code == 0 and bool(ran), adapter_text))

    code, output = run_step("unit tests", [PY, "-m", "unittest", "discover", "-s", "tests", "-v"], "unittest.log", evidence)
    ran = re.search(r"Ran (\d+) tests?", output)
    tests_text = ("%s 个用例通过" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("unit tests", code == 0, tests_text))

    code, output = run_step("determinism", [PY, "scripts/determinism_check.py"], "determinism.log", evidence)
    determinism = re.search(r"DETERMINISM OK \(2 runs identical, (\d+) pairs, sha256=([0-9a-f]{8,})\)", output)
    determinism_text = ("2 runs identical (%s pairs, sha256 %s)" % (determinism.group(1), determinism.group(2)[:12])) if determinism else "FAILED"
    results.append(("determinism", code == 0 and determinism is not None, determinism_text))

    print("")
    lines = []
    for index, (name, ok, detail) in enumerate(results, start=1):
        line = "step %d/%d %-19s %-4s %s" % (index, STEPS, name, "OK" if ok else "FAIL", detail)
        print(line)
        lines.append(line)

    passed = sum(1 for _, ok, _ in results if ok)
    by_name = {name: (ok, detail) for name, ok, detail in results}
    summary = "OFFLINE %s (%d/%d steps, 30 samples, schema %s, accuracy %s, determinism %s)" % (
        "OK" if passed == len(results) else "FAIL",
        passed,
        STEPS,
        by_name["schema replay"][1].replace("SCHEMA REPLAY OK ", ""),
        by_name["accuracy eval"][1],
        "2 runs identical" if by_name["determinism"][0] else "FAIL",
    )
    print("")
    print(summary)
    if evidence:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / "run-offline.log").write_text("\n".join(lines + ["", summary]) + "\n", encoding="utf-8")
        print("evidence: %s" % EVIDENCE.relative_to(ROOT).as_posix())
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
