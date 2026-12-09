from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.costs import PriceRow, compute_cost, find_price

D = lambda y, m: datetime(y, m, 1, tzinfo=timezone.utc)  # noqa: E731
ROWS = [
    PriceRow(1, "acme", "m1", "USD", D(2026, 1), Decimal("1"), Decimal("2"), Decimal("0.5")),
    PriceRow(2, "acme", "m1", "USD", D(2026, 6), Decimal("3"), Decimal("6"), None),
    PriceRow(3, "other", "shared", "USD", D(2026, 1), Decimal("1"), Decimal("1"), None),
    PriceRow(4, "third", "shared", "EUR", D(2026, 1), Decimal("9"), Decimal("9"), None),
]


def test_effective_date_selection():
    assert find_price(ROWS, "acme", "m1", D(2026, 3)).id == 1
    assert find_price(ROWS, "acme", "m1", D(2026, 7)).id == 2
    assert find_price(ROWS, "acme", "m1", D(2025, 12)) is None


def test_provider_optional_but_ambiguity_refused():
    assert find_price(ROWS, None, "m1", D(2026, 3)).id == 1
    assert find_price(ROWS, None, "shared", D(2026, 3)) is None
    assert find_price(ROWS, "third", "shared", D(2026, 3)).id == 4


def test_compute_cost_with_cache_pricing():
    p = ROWS[0]
    # 1M input @1 + 1M cached @0.5 + 0.5M output @2 = 1 + 0.5 + 1
    assert compute_cost(p, 1_000_000, 500_000, 1_000_000) == Decimal("2.5")
    # cache price missing -> input price
    assert compute_cost(ROWS[1], 0, 0, 1_000_000) == Decimal("3")
    assert compute_cost(p, None, None, None) is None
