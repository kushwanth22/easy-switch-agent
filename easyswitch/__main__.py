import argparse
from pathlib import Path

from .harness import run
from .models import Claude, Offline


def show(event: dict) -> None:
    if event["type"] == "tool":
        mark = "ok " if event["ok"] else "ERR"
        print(f"  {event['step']:>2}. {mark} {event['name']}  {event['input']}")
        if not event["ok"]:
            print(f"          -> {event['output']['error']}")
    elif event["type"] in ("limit", "nudge"):
        print(f"  {event['step']:>2}. {event['type'].upper()} {event.get('reason', '')}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="easyswitch")
    parser.add_argument("bill", type=Path)
    parser.add_argument("--ask", default="Can I save money by switching?")
    parser.add_argument("--model", choices=["claude", "offline"], default="claude")
    args = parser.parse_args()

    model = Claude() if args.model == "claude" else Offline()
    if args.model == "offline":
        print("(offline: a rule-based stand-in, not an LLM)")
    print("Agent steps")
    trace = Path("traces") / f"{args.bill.stem}.jsonl"
    result = run(model, args.bill.read_text(), args.ask, trace_path=trace, on_event=show)

    outcome = result.outcome
    print(f"\nDecision: {outcome['decision'].upper()}")
    if outcome["decision"] == "hand_off":
        print(f"Reason: {outcome['reason']}")
    else:
        quote = outcome["quote"]
        print(f"Plan: {quote['plan_id']}  Promos: {', '.join(quote['promo_ids']) or 'none'}")
        print(outcome["explanation"])
        for note in outcome["disclosures"]:
            print(f"  * {note}")
    print(f"\n{result.steps} steps, {result.tokens} tokens, trace: {trace}")


if __name__ == "__main__":
    main()
