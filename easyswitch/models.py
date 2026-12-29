"""Models behind one small interface: Claude for real runs, a rule-based stand-in for CI."""

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Protocol

from .tools import TOOLS


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass(frozen=True)
class Reply:
    content: Any  # sent back unchanged as the assistant turn
    calls: list[ToolCall]
    tokens: int = 0


class Model(Protocol):
    def reply(self, system: str, messages: list[dict]) -> Reply: ...


class ModelError(Exception):
    pass


def tool_schemas() -> list[dict]:
    return [
        {
            "name": name,
            "description": tool.description,
            "input_schema": tool.input.model_json_schema(),
            "strict": True,
        }
        for name, tool in TOOLS.items()
    ]


class Claude:
    def __init__(self, model: str | None = None, client: Any = None) -> None:
        if client is None:
            import anthropic  # only needed for live runs

            client = anthropic.Anthropic(timeout=60, max_retries=2)
        self.client = client
        self.model = model or os.getenv("EASYSWITCH_MODEL", "claude-sonnet-5-6")

    def reply(self, system: str, messages: list[dict]) -> Reply:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system,
            messages=messages,
            tools=tool_schemas(),
        )
        if response.stop_reason not in ("tool_use", "end_turn"):
            raise ModelError(response.stop_reason)  # cut-off or refused: do not run its calls
        calls = [ToolCall(b.id, b.name, b.input) for b in response.content if b.type == "tool_use"]
        usage = response.usage
        return Reply(response.content, calls, usage.input_tokens + usage.output_tokens)


class Offline:
    """NOT an LLM. Fixed rules that use the real tools, so tests and CI need no API key."""

    def __init__(self) -> None:
        self.plan = self._decide()
        self.count = 0

    def reply(self, system: str, messages: list[dict]) -> Reply:
        self.first = messages[0]["content"]
        last = messages[-1]["content"]
        self.last = json.loads(last[-1]["content"]) if isinstance(last, list) else {}
        name, args = next(self.plan)
        self.count += 1
        call = ToolCall(f"call_{self.count}", name, args)
        block = {"type": "tool_use", "id": call.id, "name": name, "input": args}
        return Reply([block], [call])

    def _field(self, label: str, default: str = "0") -> str:
        match = re.search(rf"^{label}:\s*-?\$?(.+)$", self.first, re.MULTILINE)
        return match.group(1).strip() if match else default

    def _decide(self):
        yield (
            "record_bill",
            {
                "carrier": self._field("Carrier"),
                "plan_name": self._field("Plan"),
                "lines": int(self._field("Lines")),
                "service_dollars": float(self._field("Service")),
                "discount_dollars": float(self._field("AutoPay discount")),
                "taxes_dollars": float(self._field("Taxes and fees")),
                "installment_dollars": float(self._field("Phone installments")),
                "total_dollars": float(self._field("Total due")),
                "device_balance_dollars": float(self._field("Remaining phone balance")),
                "devices": self._field("Phones").lower().split(", "),
            },
        )
        if "error" in self.last:
            yield "hand_off", {"reason": self.last["error"]}
        need = re.search(r"(\d+)\s?GB", self.first.split("<bill>")[0])
        yield "search_plans", {"min_hotspot_gb": int(need.group(1)) if need else 0}
        plans = self.last["plans"]
        if not plans:
            yield "hand_off", {"reason": "No plan meets the customer's hotspot need."}
        quotes = []
        for plan in plans:
            yield "search_promos", {"plan_id": plan["id"]}
            best: dict[str, dict] = {}
            for promo in self.last["promos"]:
                rank = float(promo["amount"].strip("$"))
                current = best.get(promo["stack_group"])
                if current is None or rank > float(current["amount"].strip("$")):
                    best[promo["stack_group"]] = promo
            yield "build_quote", {"plan_id": plan["id"], "promo_ids": [p["id"] for p in best.values()]}
            quotes.append(self.last)

        def cost(quote: dict) -> float:
            return float(quote["amounts"]["new_first_year"].replace("$", "").replace(",", ""))

        quote = min(quotes, key=cost)
        a = quote["amounts"]
        saves = not a["first_year_savings"].startswith("-") and a["first_year_savings"] != "$0.00"
        text = (
            f"{quote['plan_id'].title()} would cost {a['new_first_year']} in the first year, "
            f"against {a['current_first_year']} today."
        )
        yield (
            "finish",
            {
                "decision": "switch" if saves else "stay",
                "quote_id": quote["quote_id"],
                "explanation": text,
            },
        )
