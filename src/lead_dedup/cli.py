"""命令行入口：validate / evaluate / demo / serve-mock。

用法（仓库根目录）：
    python scripts/lead_dedup.py validate      # 30 对 Schema 回放
    python scripts/lead_dedup.py evaluate      # 30 对准确率评测并落运行记录
    python scripts/lead_dedup.py demo          # 单对请求/响应/校验全链路打印
    python scripts/lead_dedup.py serve-mock    # 可选：回环 HTTP 模拟端点
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluate import evaluate, format_report, run_batch
from .mock_model import MockEndpoint, serve
from .postcheck import load_schema
from .request_builder import build_request, load_pairs, load_prompt, select_needs_ai

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PAIRS = REPO_ROOT / "data" / "pairs.jsonl"
DEFAULT_RECORD = REPO_ROOT / "evidence" / "accuracy-run.json"


def cmd_validate(args: argparse.Namespace) -> int:
    pairs = load_pairs(args.pairs)
    selected, skipped = select_needs_ai(pairs)
    batch = run_batch(selected)
    print("candidate_id  schema  relation      action  evidence  defects")
    for row in batch["rows"]:
        print("%-12s  %-6s  %-12s  %-6s  %-8d  %s" % (
            row["candidate_id"],
            "pass" if row["schema_ok"] else "FAIL",
            row["final_relation"],
            row["suggested_action"],
            row["evidence_items"],
            ",".join(row["defects"]) or "-",
        ))
    passed = sum(1 for row in batch["rows"] if row["schema_ok"])
    print("")
    print("pairs %d | skipped(needs_ai=false) %d | schema pass %d/%d" % (len(pairs), len(skipped), passed, len(batch["rows"])))
    if passed == len(batch["rows"]) and batch["rows"]:
        print("SCHEMA REPLAY OK (%d/%d)" % (passed, len(batch["rows"])))
        return 0
    print("SCHEMA REPLAY FAIL")
    return 4


def cmd_evaluate(args: argparse.Namespace) -> int:
    result = evaluate(
        record_path=args.record or None,
        generated_at=getattr(args, "generated_at", None),
        adapter=getattr(args, "adapter", "mock"),
    )
    print(format_report(result))
    if result["accuracy"]["passed"]:
        record = Path(args.record or DEFAULT_RECORD).resolve()
        try:
            shown = record.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            shown = record.name
        print("record: %s" % shown)
        return 0
    return 3


def cmd_demo(args: argparse.Namespace) -> int:
    pairs = load_pairs(args.pairs)
    pair = next((item for item in pairs if item["candidate_id"] == args.candidate), pairs[0])
    prompt = load_prompt()
    request = build_request(pair, prompt)
    response = MockEndpoint().complete(request)
    content = response["choices"][0]["message"]["content"]
    from .postcheck import validate_output

    report = validate_output(content, [pair], load_schema(), records={str(pair["candidate_id"]): pair})
    print("== request ==")
    print(json.dumps(request, ensure_ascii=False, indent=2)[:2000])
    print("== response (mock) ==")
    print(content)
    print("== post-check ==")
    print(json.dumps({key: report[key] for key in ("schema_ok", "ok", "adjustments", "notices", "review_queue")}, ensure_ascii=False, indent=2))
    return 0


def cmd_serve_mock(args: argparse.Namespace) -> int:
    server = serve(port=args.port)
    host, port = server.server_address[:2]
    print("mock endpoint ready: http://%s:%d/v1/chat/completions" % (host, port))
    print("Ctrl+C 结束；只绑定回环地址，不对局域网或公网开放。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lead_dedup", description="lead_dedup 提示词 v1 工具")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="30 对 Schema 回放")
    validate.add_argument("--pairs", default=str(DEFAULT_PAIRS))
    validate.set_defaults(func=cmd_validate)

    evaluate_cmd = sub.add_parser("evaluate", help="30 对准确率评测")
    evaluate_cmd.add_argument("--record", default=str(DEFAULT_RECORD))
    evaluate_cmd.add_argument(
        "--generated-at",
        default=None,
        help="固定运行记录里的 generated_at（UTC ISO8601），用于两次运行逐字节比对；"
        "未给时读环境变量 SOURCE_DATE_EPOCH，再退化为当前时间",
    )
    evaluate_cmd.add_argument(
        "--adapter",
        choices=("mock", "http"),
        default="mock",
        help="mock=进程内确定性 stub（离线基线）；http=OPENAI 兼容网关（需 OPENAI_BASE_URL/OPENAI_API_KEY）",
    )
    evaluate_cmd.set_defaults(func=cmd_evaluate)

    demo = sub.add_parser("demo", help="单对全链路演示")
    demo.add_argument("--pairs", default=str(DEFAULT_PAIRS))
    demo.add_argument("--candidate", default="cand-0029")
    demo.set_defaults(func=cmd_demo)

    mock = sub.add_parser("serve-mock", help="回环 HTTP 模拟端点（可选）")
    mock.add_argument("--port", type=int, default=0)
    mock.set_defaults(func=cmd_serve_mock)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
