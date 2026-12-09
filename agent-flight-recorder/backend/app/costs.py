"""Pricing registry and cost estimation.

Costs are *estimates* computed from a configurable price table with effective
dates. They are never presented as billed amounts.

Token semantics used for estimation:
  cost = input_tokens * input_price
       + cached_tokens * (cached_input_price or input_price)
       + output_tokens * output_price          (prices per 1M tokens)
``input_tokens`` therefore means *non-cached* input tokens. If a provider reports
cached tokens as a subset of input, the producer should subtract them.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import AuditLog, Pricing

MTOK = Decimal(1_000_000)


class PricingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(..., min_length=1, max_length=100)
    model: str = Field(..., min_length=1, max_length=200)
    currency: str = Field(..., pattern=r"^[A-Z]{3}$")
    effective_from: datetime
    input_per_mtok: Decimal = Field(..., ge=0)
    output_per_mtok: Decimal = Field(..., ge=0)
    cached_input_per_mtok: Decimal | None = Field(None, ge=0)
    source: str | None = Field(None, max_length=500)


@dataclass(frozen=True)
class PriceRow:
    id: int
    provider: str
    model: str
    currency: str
    effective_from: datetime
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cached_input_per_mtok: Decimal | None


class PricingCache:
    """Small in-process cache of the pricing table, refreshed on change or every 60 s."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: list[PriceRow] = []
        self._loaded_at = 0.0

    def invalidate(self) -> None:
        with self._lock:
            self._loaded_at = 0.0

    def rows(self, db: Session) -> list[PriceRow]:
        with self._lock:
            if time.monotonic() - self._loaded_at < 60:
                return self._rows
        rows = [PriceRow(r.id, r.provider, r.model, r.currency, r.effective_from, r.input_per_mtok,
                         r.output_per_mtok, r.cached_input_per_mtok)
                for r in db.execute(select(Pricing)).scalars()]
        with self._lock:
            self._rows, self._loaded_at = rows, time.monotonic()
        return rows


pricing_cache = PricingCache()


def find_price(rows: list[PriceRow], provider: str | None, model: str,
               at: datetime) -> PriceRow | None:
    candidates = [r for r in rows if r.model == model and r.effective_from <= at
                  and (provider is None or r.provider == provider)]
    if provider is None and len({r.provider for r in candidates}) > 1:
        return None  # ambiguous: refuse to guess
    if not candidates:
        return None
    return max(candidates, key=lambda r: r.effective_from)


def compute_cost(price: PriceRow, input_tokens: int | None, output_tokens: int | None,
                 cached_tokens: int | None) -> Decimal | None:
    if input_tokens is None and output_tokens is None and cached_tokens is None:
        return None
    cached_rate = price.cached_input_per_mtok if price.cached_input_per_mtok is not None \
        else price.input_per_mtok
    total = (Decimal(input_tokens or 0) * price.input_per_mtok
             + Decimal(cached_tokens or 0) * cached_rate
             + Decimal(output_tokens or 0) * price.output_per_mtok) / MTOK
    return total.quantize(Decimal("0.00000001"))


def upsert_pricing(db: Session, items: list[PricingIn], actor: str) -> int:
    n = 0
    for it in items:
        stmt = pg_insert(Pricing).values(**it.model_dump())
        stmt = stmt.on_conflict_do_update(
            index_elements=["provider", "model", "effective_from"],
            set_={k: stmt.excluded[k] for k in ("currency", "input_per_mtok", "output_per_mtok",
                                                 "cached_input_per_mtok", "source")},
        )
        db.execute(stmt)
        n += 1
    db.add(AuditLog(actor=actor, action="pricing.upsert",
                    details={"count": n, "models": sorted({f"{i.provider}/{i.model}"
                                                           for i in items})[:50]}))
    db.commit()
    pricing_cache.invalidate()
    recompute_costs(db)
    return n


def load_pricing_file(path: str | Path) -> list[PricingIn]:
    data: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return [PricingIn(**item) for item in data.get("prices", [])]


RECOMPUTE_SQL = text("""
WITH priced AS (
  SELECT e.event_id, p.id AS pricing_id, p.currency,
         ROUND(( COALESCE(e.input_tokens,0) * p.input_per_mtok
               + COALESCE(e.cached_tokens,0) * COALESCE(p.cached_input_per_mtok, p.input_per_mtok)
               + COALESCE(e.output_tokens,0) * p.output_per_mtok) / 1000000, 8) AS cost
  FROM events e
  JOIN LATERAL (
    SELECT * FROM pricing p
    WHERE p.model = e.model_name AND p.effective_from <= e.occurred_at
      AND (e.provider IS NULL OR p.provider = e.provider)
    ORDER BY p.effective_from DESC LIMIT 1
  ) p ON TRUE
  WHERE e.kind = 'model_call' AND (e.input_tokens IS NOT NULL OR e.output_tokens IS NOT NULL
                                   OR e.cached_tokens IS NOT NULL)
)
UPDATE events e SET computed_cost = priced.cost, computed_cost_currency = priced.currency,
                    pricing_id = priced.pricing_id
FROM priced WHERE e.event_id = priced.event_id
""")

RECOMPUTE_RUNS_SQL = text("""
UPDATE runs r SET
  estimated_cost = COALESCE(s.cost, 0),
  unpriced_model_calls = COALESCE(s.unpriced, 0)
FROM (
  SELECT run_id,
         SUM(computed_cost) AS cost,
         COUNT(*) FILTER (WHERE computed_cost IS NULL AND event_type = ANY(:end_types)) AS unpriced
  FROM events WHERE kind = 'model_call'
  GROUP BY run_id
) s WHERE r.run_id = s.run_id
""")


def recompute_costs(db: Session) -> None:
    """Re-price stored model-call events after a pricing change (single SQL pass)."""
    from app.event_types import Kind, Phase, types_where
    db.execute(RECOMPUTE_SQL)
    db.execute(RECOMPUTE_RUNS_SQL,
               {"end_types": types_where(kind=Kind.MODEL_CALL, phase=Phase.END)})
    db.commit()
