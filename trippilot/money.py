"""Money helpers. Conversions are indicative and use fixed sample rates."""
from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

from .config import DATA_DIR

_RATES = {k: Decimal(str(v)) for k, v in json.loads((DATA_DIR / "fx_rates.json").read_text("utf-8"))["per_usd"].items()}
CENT = Decimal("0.01")


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def q(x) -> Decimal:
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def convert(amount, from_cur: str, to_cur: str) -> Decimal:
    f, t = from_cur.upper(), to_cur.upper()
    if f not in _RATES or t not in _RATES:
        raise ValueError(f"No sample rate for {f} to {t}")
    if f == t:
        return q(amount)
    return q(D(amount) / _RATES[f] * _RATES[t])


def num(x) -> float:
    return float(q(x))


def fmt(amount, cur: str) -> str:
    return f"{cur} {q(amount):,.2f}"


def total_key(by_currency: dict) -> str:
    """Canonical string for a set of per-currency totals. Approvals bind to it."""
    parts = [f"{c}:{q(v)}" for c, v in sorted(by_currency.items())]
    return "|".join(parts) if parts else "none"


def sum_by_currency(items: list[tuple[str, Decimal]]) -> dict:
    out: dict[str, Decimal] = {}
    for cur, amt in items:
        out[cur] = out.get(cur, Decimal(0)) + D(amt)
    return {c: q(v) for c, v in out.items()}
