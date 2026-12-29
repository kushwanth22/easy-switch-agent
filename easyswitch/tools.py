"""The agent's six tools. The model chooses; this code checks and does all the math."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .catalog import Catalog


class ToolError(Exception):
    """A mistake the model can fix. The message goes back to it as the tool result."""


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordBill(Input):
    carrier: str
    plan_name: str
    lines: int
    service_dollars: float  # plan charges for all lines, before discounts
    discount_dollars: float  # positive number, 0 if none
    taxes_dollars: float
    installment_dollars: float  # monthly phone payments, 0 if none
    total_dollars: float
    device_balance_dollars: float  # still owed on phones, 0 if none
    devices: list[str]


class SearchPlans(Input):
    min_hotspot_gb: int


class SearchPromos(Input):
    plan_id: str


class BuildQuote(Input):
    plan_id: str
    promo_ids: list[str]


class Finish(Input):
    decision: Literal["switch", "stay"]
    quote_id: str
    explanation: str


class HandOff(Input):
    reason: str


def cents(dollars: float) -> int:
    return int((Decimal(str(dollars)) * 100).to_integral_value())


def money(amount: int) -> str:
    return f"{'-' if amount < 0 else ''}${abs(amount) / 100:,.2f}"


MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s?(?:dollars|bucks)\b", re.IGNORECASE)


def amounts_in(text: str) -> set[int]:
    found = (a or b for a, b in MONEY.findall(text))
    return {cents(float(value.replace(",", ""))) for value in found}


@dataclass
class Session:
    """Everything known about one customer run. Code owns this, not the model."""

    catalog: Catalog
    bill_text: str
    today: str
    bill: dict | None = None
    offered: set[str] = field(default_factory=set)  # plan ids from the latest search
    quotes: dict[str, dict] = field(default_factory=dict)
    outcome: dict | None = None

    def need_bill(self) -> dict:
        if self.bill is None:
            raise ToolError("Call record_bill first.")
        return self.bill


def record_bill(s: Session, a: RecordBill) -> dict:
    values = {k: cents(v) for k, v in a.model_dump().items() if k.endswith("_dollars")}
    if a.lines < 1 or min(values.values()) < 0:
        raise ToolError("lines must be at least 1 and amounts cannot be negative.")
    # Check 1: each amount has to be on the bill, so the model cannot invent one.
    missing = [k for k, v in values.items() if v and v not in amounts_in(s.bill_text)]
    if missing:
        raise ToolError(f"These amounts are not on the bill: {', '.join(missing)}. Read it again.")
    # Check 2: the parts have to add up to the total.
    parts = (
        values["service_dollars"] - values["discount_dollars"] + values["taxes_dollars"] + values["installment_dollars"]
    )
    if parts != values["total_dollars"]:
        raise ToolError(
            f"The parts add up to {money(parts)} but the total is {money(values['total_dollars'])}. "
            "Fix the fields, or call hand_off if the bill itself does not add up."
        )
    s.bill = {
        "lines": a.lines,
        "devices": a.devices,
        "balance": values["device_balance_dollars"],
        # Phone payments are owed whether the customer switches or not, so leave them out.
        "monthly": values["total_dollars"] - values["installment_dollars"],
    }
    s.quotes.clear()
    s.offered.clear()
    known = s.catalog.competitor_plan(a.carrier, a.plan_name)
    s.bill["hotspot_gb"] = known["hotspot_gb"] if known else None
    return {
        "status": "bill checks passed",
        "current_monthly_service": money(s.bill["monthly"]),
        "current_plan": known or "not in catalog; rely on the bill and the customer's request",
    }


def search_plans(s: Session, a: SearchPlans) -> dict:
    plans = s.catalog.plans(s.need_bill()["lines"], a.min_hotspot_gb)
    s.offered = {p["id"] for p in plans}
    return {"plans": [{**p, "monthly": money(p.pop("monthly_cents"))} for p in plans]}


def _eligible(s: Session, plan_id: str) -> dict[str, dict]:
    bill = s.need_bill()
    if plan_id not in s.offered:
        raise ToolError(f"{plan_id!r} is not in the plans you found. Use an id from your latest search_plans call.")
    promos = s.catalog.eligible_promos(plan_id, bill["lines"], bill["devices"], bill["balance"] > 0, s.today)
    return {p["id"]: p for p in promos}


def search_promos(s: Session, a: SearchPromos) -> dict:
    promos = _eligible(s, a.plan_id).values()
    return {
        "promos": [{**p, "amount": money(p.pop("amount_cents"))} for p in promos],
        "rule": "Use at most one promo from each stack_group.",
    }


def build_quote(s: Session, a: BuildQuote) -> dict:
    eligible = _eligible(s, a.plan_id)
    bad = [p for p in a.promo_ids if p not in eligible]
    if bad:
        raise ToolError(f"Customer does not qualify for: {', '.join(bad)}. Eligible: {list(eligible)}")
    chosen = [eligible[p] for p in a.promo_ids]
    groups = [p["stack_group"] for p in chosen]
    if len(groups) != len(set(groups)):
        raise ToolError("Those promos cannot be combined. Use one per stack_group.")

    bill = s.need_bill()
    plan = next(p for p in s.catalog.plans(bill["lines"]) if p["id"] == a.plan_id)
    credit = sum(p["amount_cents"] for p in chosen if p["kind"] == "monthly_credit")
    credit_months = max((p["months"] for p in chosen if p["kind"] == "monthly_credit"), default=0)
    one_time = sum(p["amount_cents"] for p in chosen if p["kind"] == "one_time")
    one_time += sum(min(p["amount_cents"], bill["balance"]) for p in chosen if p["kind"] == "device_payoff")
    first_year = plan["monthly_cents"] * 12 - credit * min(credit_months, 12) - one_time
    quote = {
        "quote_id": f"Q{len(s.quotes) + 1}",
        "plan_id": plan["id"],
        "promo_ids": a.promo_ids,
        "credit_months": credit_months,
        "taxes": "Current and new prices both include taxes and fees.",
        "conditions": [p["condition"] for p in chosen if p["condition"]],
        "hotspot_gb": {"current": bill["hotspot_gb"], "new": plan["hotspot_gb"]},
        "cents": {
            "current_monthly": bill["monthly"],
            "new_monthly_with_credit": plan["monthly_cents"] - credit,
            "new_monthly_after_credit_ends": plan["monthly_cents"],
            "one_time_credit": one_time,
            "current_first_year": bill["monthly"] * 12,
            "new_first_year": first_year,
            "first_year_savings": bill["monthly"] * 12 - first_year,
            "monthly_savings_with_credit": bill["monthly"] - plan["monthly_cents"] + credit,
            "monthly_savings_after_credit_ends": bill["monthly"] - plan["monthly_cents"],
            "device_balance_due": bill["balance"],
        },
    }
    s.quotes[quote["quote_id"]] = quote
    return show(quote)


def show(quote: dict) -> dict:
    shown = {k: v for k, v in quote.items() if k != "cents"}
    return shown | {"amounts": {k: money(v) for k, v in quote["cents"].items()}}


def finish(s: Session, a: Finish) -> dict:
    quote = s.quotes.get(a.quote_id)
    if quote is None:
        raise ToolError("Unknown quote_id. Call build_quote first.")
    if quote["plan_id"] not in s.offered:
        raise ToolError("That plan is not in your latest search, so it may not meet the customer's needs.")
    saves = quote["cents"]["first_year_savings"] > 0
    if (a.decision == "switch") != saves:
        raise ToolError(
            f"This quote saves {money(quote['cents']['first_year_savings'])} in the first year, "
            f"so the decision cannot be {a.decision!r}."
        )
    allowed = {abs(v) for v in quote["cents"].values()}
    invented = amounts_in(a.explanation) - allowed
    if invented or "%" in a.explanation:
        raise ToolError(
            f"Only use dollar amounts from {a.quote_id}, and no percentages. "
            f"Not in the quote: {', '.join(money(v) for v in sorted(invented)) or 'percentage'}."
        )
    s.outcome = {
        "decision": a.decision,
        "quote": show(quote),
        "explanation": a.explanation,
        "disclosures": disclosures(quote) if a.decision == "switch" else [],
    }
    return {"status": "accepted"}


def disclosures(quote: dict) -> list[str]:
    """Written by code, so the model cannot leave out the bad news."""
    c, notes = quote["cents"], list(quote["conditions"])
    if quote["credit_months"]:
        notes.append(
            f"After {quote['credit_months']} months the credit ends and the price becomes "
            f"{money(c['new_monthly_after_credit_ends'])} a month."
        )
    if c["monthly_savings_after_credit_ends"] <= 0:
        notes.append("Once credits end, this costs as much as or more than the current plan each month.")
    hotspot = quote["hotspot_gb"]
    if hotspot["current"] is not None and hotspot["new"] < hotspot["current"]:
        notes.append(f"Hotspot data drops from {hotspot['current']} GB to {hotspot['new']} GB.")
    if c["device_balance_due"]:
        notes.append(f"The {money(c['device_balance_due'])} still owed on phones is due to the current carrier.")
    return notes


def hand_off(s: Session, a: HandOff) -> dict:
    s.outcome = {"decision": "hand_off", "reason": a.reason}
    return {"status": "accepted"}


@dataclass(frozen=True)
class Tool:
    run: Callable[[Session, BaseModel], dict]
    input: type[BaseModel]
    description: str


TOOLS = {
    "record_bill": Tool(
        record_bill,
        RecordBill,
        "Save the fields you read from the bill. Checks that amounts are on the bill and add up. Call this first.",
    ),
    "search_plans": Tool(
        search_plans,
        SearchPlans,
        "List plans for this customer's line count with at least this much hotspot data. Use 0 if hotspot does not matter.",
    ),
    "search_promos": Tool(search_promos, SearchPromos, "List the promos this customer qualifies for on one plan."),
    "build_quote": Tool(
        build_quote,
        BuildQuote,
        "Price a plan with promos. All math happens here. You can build several quotes and compare them.",
    ),
    "finish": Tool(
        finish,
        Finish,
        "Give the final answer, based on one quote. Use 'stay' if the best quote does not save money in the first year.",
    ),
    "hand_off": Tool(
        hand_off, HandOff, "Send the case to a person when the bill is unreadable, does not add up, or no plan fits."
    ),
}
