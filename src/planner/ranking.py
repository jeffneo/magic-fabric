"""Rank a concept's certified bindings: authority, freshness, latency, custody.

Every score is returned with its factors, so the plan says why a source won.
"""

from __future__ import annotations

AUTHORITY = {"system_of_record": 4, "governed_view": 3, "derived": 2, "archive": 1}
FRESHNESS = {"realtime": 4, "live": 4, "daily": 2, "historical": 1}
FRESHNESS_HISTORICAL = {"historical": 4, "daily": 3, "realtime": 1, "live": 1}
LATENCY = {"low": 3, "interactive": 2, "batch": 1}
WEIGHTS = {"authority": 3, "freshness": 2, "latency": 1, "custody": 1}


def score(binding: dict, *, historical: bool = False, jurisdiction: str | None = None) -> dict:
    fresh = FRESHNESS_HISTORICAL if historical else FRESHNESS
    factors = {
        "authority": AUTHORITY.get(binding.get("authority"), 0),
        "freshness": fresh.get(binding.get("freshness"), 0),
        "latency": LATENCY.get(binding.get("latencyClass"), 0),
        "custody": 1 if jurisdiction and binding.get("jurisdiction") == jurisdiction else 0,
    }
    return {"score": sum(WEIGHTS[k] * v for k, v in factors.items()), "factors": factors}


def rank(bindings: list[dict], *, historical: bool = False,
         jurisdiction: str | None = None) -> list[dict]:  # fmt: skip
    scored = [b | score(b, historical=historical, jurisdiction=jurisdiction) for b in bindings]
    scored.sort(key=lambda b: (-b["score"], b.get("ordinal", 99), b.get("asset") or ""))
    for i, b in enumerate(scored, start=1):
        b["rank"] = i
    return scored
