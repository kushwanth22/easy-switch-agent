"""Each test plays a model that misbehaves and checks that the harness holds."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from easyswitch.harness import Limits, redact, run
from easyswitch.models import Claude, Offline, Reply, ToolCall, tool_schemas

BILLS = Path(__file__).resolve().parent.parent / "bills"
FAMILY = (BILLS / "family.txt").read_text()
RECORD = {
    "carrier": "Summit Wireless", "plan_name": "Unlimited Pro", "lines": 3,
    "service_dollars": 165, "discount_dollars": 15, "taxes_dollars": 14.85,
    "installment_dollars": 0, "total_dollars": 164.85, "device_balance_dollars": 0,
    "devices": ["nova", "nova", "aurora"],
}  # fmt: skip
SEARCH = ("search_plans", {"min_hotspot_gb": 0})
QUOTE = {"plan_id": "PLUS", "promo_ids": ["FAMILY20", "TRADEIN200"]}


class Script:
    """Plays back fixed tool calls, then hands off."""

    def __init__(self, *calls, tokens=0):
        self.calls, self.tokens, self.seen = list(calls), tokens, []

    def reply(self, system, messages):
        self.seen.append(json.dumps(messages, default=str))
        name, args = self.calls.pop(0) if self.calls else ("hand_off", {"reason": "end of script"})
        return Reply([], [ToolCall("id", name, args)], self.tokens)


def play(*calls, **kwargs):
    return run(Script(*calls), FAMILY, "Save me money", **kwargs)


def errors(result):
    return [e["output"]["error"] for e in result.trace if e["type"] == "tool" and not e["ok"]]


def finish(text, decision="switch"):
    return "finish", {"decision": decision, "quote_id": "Q1", "explanation": text}


def test_good_run():
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", QUOTE), finish("You save $738.20 in year one."))
    assert result.outcome["decision"] == "switch"
    assert result.outcome["quote"]["amounts"]["new_first_year"] == "$1,240.00"
    notes = " ".join(result.outcome["disclosures"])
    assert "After 24 months" in notes and "requires trading in" in notes
    assert "include taxes" in result.outcome["quote"]["taxes"]


def test_model_can_correct_its_own_mistake():
    wrong = {**RECORD, "discount_dollars": 0}
    result = play(("record_bill", wrong), ("record_bill", RECORD), SEARCH, ("build_quote", QUOTE), finish("Good deal."))
    assert "add up to $179.85" in errors(result)[0]
    assert result.outcome["decision"] == "switch"


@pytest.mark.parametrize("text", ["You save $900.", "You save 900 dollars.", "You save 40%."])
def test_invented_numbers_are_rejected(text):
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", QUOTE), finish(text))
    assert "Only use dollar amounts" in errors(result)[0]
    assert result.outcome["decision"] == "hand_off"


def test_invented_bill_amount_is_rejected():
    assert "not on the bill" in errors(play(("record_bill", {**RECORD, "taxes_dollars": 99})))[0]


@pytest.mark.parametrize("promo", ["OLD50", "PAYOFF500", "MADE_UP"])
def test_ineligible_promos_are_rejected(promo):
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", {"plan_id": "PLUS", "promo_ids": [promo]}))
    assert "does not qualify" in errors(result)[0]


def test_promos_that_do_not_stack_are_rejected():
    both = {"plan_id": "PLUS", "promo_ids": ["SWITCH10", "FAMILY20"]}
    assert "cannot be combined" in errors(play(("record_bill", RECORD), SEARCH, ("build_quote", both)))[0]


def test_decision_must_match_the_math():
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", QUOTE), finish("Stay put.", "stay"))
    assert "cannot be 'stay'" in errors(result)[0]


def test_out_of_order_unknown_and_malformed_calls():
    result = play(("search_plans", {"min_hotspot_gb": 0}), ("delete_everything", {}), ("record_bill", {"lines": "x"}))
    first, second, third = errors(result)
    assert "record_bill first" in first and "No tool named" in second and "Invalid input" in third


def test_repeated_calls_stop_the_run():
    result = play(*[("record_bill", RECORD)] * 10)
    assert result.outcome == {"decision": "hand_off", "reason": "repeated the same record_bill call"}
    assert result.steps == 3


def test_step_and_token_limits():
    calls = [("search_plans", {"min_hotspot_gb": n}) for n in range(50)]
    assert play(*calls, limits=Limits(steps=5)).outcome["reason"] == "step limit reached"
    result = run(Script(*calls, tokens=600), FAMILY, "x", limits=Limits(tokens=1000))
    assert result.outcome["reason"] == "token limit reached" and result.steps == 2


def test_model_failure_and_plain_text_end_in_hand_off():
    class Broken:
        def reply(self, system, messages):
            raise TimeoutError

    class Chatty:
        def reply(self, system, messages):
            return Reply("Let me think about that.", [])

    assert run(Broken(), FAMILY, "x").outcome["reason"] == "model error: TimeoutError"
    assert run(Chatty(), FAMILY, "x").outcome["reason"] == "step limit reached"


def test_private_details_never_reach_the_model_or_the_trace():
    model = Script(("record_bill", RECORD))
    result = run(model, FAMILY, "Call me at 206-555-0100 or me@example.com")
    everything = "".join(model.seen) + json.dumps(result.trace)
    for secret in ("Jordan", "Sample Street", "000-111-222", "206-555-0100", "me@example.com"):
        assert secret not in everything
    assert "$164.85" in redact(FAMILY)


def test_offline_run_writes_a_trace(tmp_path):
    path = tmp_path / "t" / "run.jsonl"
    run(Offline(), FAMILY, "cheapest", trace_path=path)
    assert json.loads(path.read_text().splitlines()[-1])["type"] == "outcome"


def test_schemas_are_valid_for_strict_mode():
    unsupported = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "oneOf"}
    for tool in tool_schemas():
        schema = tool["input_schema"]
        assert tool["strict"] and schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        assert not any(f'"{word}"' in json.dumps(schema) for word in unsupported)


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "schema_enforcement_failed"])
def test_unfinished_claude_replies_are_never_executed(reason):
    block = SimpleNamespace(type="tool_use", id="1", name="record_bill", input=RECORD)
    response = SimpleNamespace(stop_reason=reason, content=[block])
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: response))
    result = run(Claude(client=client), FAMILY, "x")
    assert result.outcome["reason"] == "model error: ModelError"
    assert not [e for e in result.trace if e["type"] == "tool"]


def test_quote_must_meet_the_stated_need():
    need, cheap = ("search_plans", {"min_hotspot_gb": 30}), {"plan_id": "ESSENTIALS", "promo_ids": []}
    result = play(("record_bill", RECORD), need, ("build_quote", cheap))
    assert "not in the plans you found" in errors(result)[0]
    # Quoting first and then searching for the real need does not get around it.
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", cheap), need, finish("Cheaper."))
    assert "may not meet" in errors(result)[0]


def test_hotspot_loss_is_disclosed():
    cheap = {"plan_id": "ESSENTIALS", "promo_ids": []}
    result = play(("record_bill", RECORD), SEARCH, ("build_quote", cheap), finish("Cheaper."))
    assert "Hotspot data drops from 40 GB to 5 GB." in result.outcome["disclosures"]
