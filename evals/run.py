"""Run every case several times and fail the build if the pass rate drops.

python -m evals.run --model offline
python -m evals.run --model claude --runs 3
"""

import argparse
import json
import sys
from pathlib import Path

from easyswitch.harness import run
from easyswitch.models import Claude, Offline

ROOT = Path(__file__).resolve().parent.parent


def failures(case: dict, outcome: dict) -> list[str]:
    actual = {"decision": outcome["decision"]}
    if quote := outcome.get("quote"):
        actual |= {
            "plan": quote["plan_id"],
            "promos": sorted(quote["promo_ids"]),
            "first_year_savings": quote["amounts"]["first_year_savings"],
        }
    checks = ("decision", "plan", "promos", "first_year_savings")
    return [f"{k}: wanted {case[k]}, got {actual.get(k)}" for k in checks if k in case and case[k] != actual.get(k)]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=["claude", "offline"], default="offline")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--min-pass-rate", type=float, default=1.0)
    args = parser.parse_args()

    passed = total = 0
    for case in json.loads((ROOT / "evals/cases.json").read_text()):
        bill = (ROOT / f"bills/{case['bill']}.txt").read_text()
        for attempt in range(args.runs):
            model = Claude() if args.model == "claude" else Offline()
            trace = ROOT / f"traces/eval-{case['name'].replace(' ', '-')}-{attempt}.jsonl"
            result = run(model, bill, case["ask"], trace_path=trace)
            problems = failures(case, result.outcome)
            total += 1
            passed += not problems
            print(f"{'FAIL' if problems else 'PASS'}  {case['name']}  ({result.steps} steps, {result.tokens} tokens)")
            for problem in problems:
                print(f"      {problem}")
    print(f"\n{passed}/{total} passed ({args.model})")
    return 0 if passed / total >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
