"""One command for the A/B comparison.

    python3 -m evals run                      # 5 scenarios x 3 trials x (A, B) = 30 runs
    python3 -m evals run --cases c1,c2,c3     # level-4 subset (18 runs)
    python3 -m evals run --resume evals/results/<dir>   # continue, saved trials are skipped
    python3 -m evals summary evals/results/<dir>        # rebuild summary.md
    python3 -m evals list
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .ab import run_ab
from .runner import load_cases, read_rows, render_summary, summarize


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m evals")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--cases", help="comma-separated ids or prefixes (c1,c2,...)")
    run.add_argument("--trials", type=int, default=None)
    run.add_argument("--resume", type=Path)
    run.add_argument("--name", default=None)
    summary = sub.add_parser("summary")
    summary.add_argument("directory", type=Path)
    sub.add_parser("list")
    args = parser.parse_args()
    if args.command == "list":
        for case in load_cases():
            print(f"{case['id']}: {case['title']} — {case['request']}")
        return
    if args.command == "summary":
        config = json.loads((args.directory / "config.json").read_text(encoding="utf-8"))
        rows = read_rows(args.directory / "results.jsonl")
        data = summarize(rows, [v["label"] for v in config["variants"]], config["cases"])
        (args.directory / "summary.md").write_text(render_summary(data, rows, config), encoding="utf-8")
        print(args.directory / "summary.md")
        return
    result = run_ab(cases=args.cases.split(",") if args.cases else None, trials=args.trials,
                    name=args.name, resume=args.resume, progress=print)
    print(f"\nСводка: {result.out_dir / 'summary.md'}")
    for label, s in result.summary["totals"].items():
        print(f"{label}: успешно {s['passed']}/{s['trials']}, ср. токенов {s['avg_total_tokens']}")


if __name__ == "__main__":
    main()
