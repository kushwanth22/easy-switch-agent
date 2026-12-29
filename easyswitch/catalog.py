"""Read-only catalog queries. SQLite here; the same tables work in Postgres."""

import json
import sqlite3
from pathlib import Path

# Plan family, line count, expiry, phone status and phone model, in one query.
# This is the lookup that used to be a multi-hop graph traversal.
ELIGIBLE_PROMOS = """
SELECT p.id, p.name, p.kind, p.amount_cents, p.months, p.stack_group, p.condition
FROM promos p
JOIN promo_families pf ON pf.promo_id = p.id
JOIN plans pl          ON pl.family = pf.family
WHERE pl.id = :plan_id
  AND p.min_lines <= :lines
  AND p.expires_on >= :today
  AND p.device_rule IN ('any', :device_status)
  AND (NOT EXISTS (SELECT 1 FROM promo_devices d WHERE d.promo_id = p.id)
       OR EXISTS (SELECT 1 FROM promo_devices d
                  JOIN json_each(:devices) mine ON mine.value = d.device
                  WHERE d.promo_id = p.id))
ORDER BY p.id
"""


class Catalog:
    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        self.db.execute("PRAGMA query_only = ON")  # no tool can write to the catalog

    def _rows(self, sql: str, **params) -> list[dict]:
        return [dict(row) for row in self.db.execute(sql, params)]

    def plans(self, lines: int, min_hotspot_gb: int = 0) -> list[dict]:
        return self._rows(
            """SELECT pl.id, pl.name, pl.family, pl.hotspot_gb, pr.monthly_cents
               FROM plans pl JOIN plan_prices pr ON pr.plan_id = pl.id
               WHERE pr.lines = :lines AND pl.hotspot_gb >= :hotspot
               ORDER BY pr.monthly_cents""",
            lines=lines,
            hotspot=min_hotspot_gb,
        )

    def competitor_plan(self, carrier: str, name: str) -> dict | None:
        rows = self._rows(
            """SELECT hotspot_gb, similar_family FROM competitor_plans
               WHERE lower(carrier) = lower(:carrier) AND lower(name) = lower(:name)""",
            carrier=carrier,
            name=name,
        )
        return rows[0] if rows else None

    def eligible_promos(self, plan_id: str, lines: int, devices: list[str], financed: bool, today: str) -> list[dict]:
        return self._rows(
            ELIGIBLE_PROMOS,
            plan_id=plan_id,
            lines=lines,
            today=today,
            device_status="financed" if financed else "paid_off",
            devices=json.dumps([d.lower() for d in devices]),
        )
