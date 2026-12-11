#!/usr/bin/env python
"""一键离线自检：编译 -> 数据一致性 -> Schema 回放 -> 单元测试 -> 准确率评测。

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线一键自检")
    parser.add_argument("--no-evidence", action="store_true", help="不写 evidence/ 日志")
    args = parser.parse_args(argv)
    evidence = not args.no_evidence
    results: list[tuple[str, bool, str]] = []

    code, output = run_step("compileall", [PY, "-m", "compileall", "-q", "src", "tests", "scripts"], "compileall.log", evidence)
    files = count_py_files()
    results.append(("compileall", code == 0, "%d 个 .py 文件" % files))

    code, output = run_step("data check", [PY, "scripts/build_samples.py", "--check"], "data-check.log", evidence)
    data_line = next((line for line in output.splitlines() if line.startswith("DATA")), "DATA FAIL")
    results.append(("data check", code == 0 and data_line.startswith("DATA OK"), data_line))

    code, output = run_step("schema replay", [PY, "scripts/lead_dedup.py", "validate"], "schema-replay.log", evidence)
    replay = re.search(r"SCHEMA REPLAY OK \((\d+)/(\d+)\)", output)
    replay_text = "SCHEMA REPLAY OK %s/%s" % replay.groups() if replay else "SCHEMA REPLAY FAIL"
    results.append(("schema replay", bool(replay), replay_text))

    code, output = run_step("unit tests", [PY, "-m", "unittest", "discover", "-s", "tests", "-v"], "unittest.log", evidence)
    ran = re.search(r"Ran (\d+) tests?", output)
    tests_text = ("%s 个用例通过" % ran.group(1)) if (code == 0 and ran) else "FAILED"
    results.append(("unit tests", code == 0, tests_text))

    code, output = run_step("accuracy eval", [PY, "scripts/lead_dedup.py", "evaluate"], "accuracy.log", evidence)
    accuracy = re.search(r"final relation accuracy\s+(\d+)/(\d+) = ([0-9.]+)%", output)
    acc_text = "%s/%s = %s%%" % accuracy.groups() if accuracy else "FAILED"
    results.append(("accuracy eval", code == 0 and "ACCURACY OK" in output, acc_text))

    print("")
    lines = []
    for index, (name, ok, detail) in enumerate(results, start=1):
        line = "step %d/5 %-14s %-4s %s" % (index, name, "OK" if ok else "FAIL", detail)
        print(line)
        lines.append(line)

    passed = sum(1 for _, ok, _ in results if ok)
    summary = "OFFLINE %s (%d/5 steps, 30 samples, schema %s, accuracy %s)" % (
        "OK" if passed == len(results) else "FAIL",
        passed,
        results[2][2].replace("SCHEMA REPLAY OK ", ""),
        results[4][2],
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
