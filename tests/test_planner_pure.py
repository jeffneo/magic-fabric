"""Intent classification and source ranking, without a graph."""

from __future__ import annotations

from planner.intent import Term, classify, is_historical, tokens
from planner.ranking import rank


def _vocab() -> list[Term]:
    def t(phrase: str, concept: str, kind: str = "name", domain: str = "pm") -> Term:
        return Term(tuple(tokens(phrase)), f"ossie:pm/{concept}", domain, kind)

    return [t("portfolio", "portfolio"), t("portfolio performance", "portfolio_performance"),
            t("holding", "position", "synonym"), t("market value", "position", "metric"),
            t("settlement", "settlement", domain="ops")]  # fmt: skip


def test_longest_phrase_wins_and_tokens_are_used_once():
    found = classify("Show portfolio performance for each portfolio", _vocab())
    assert [m.concept for m in found] == ["ossie:pm/portfolio", "ossie:pm/portfolio_performance"]
    perf = next(m for m in found if m.concept.endswith("portfolio_performance"))
    assert perf.term == "portfolio performance"


def test_plurals_synonyms_and_metrics_match():
    found = {m.concept: m for m in classify("My holdings and their market values", _vocab())}
    assert set(found) == {"ossie:pm/position"}
    assert found["ossie:pm/position"].kind in {"synonym", "metric"}


def test_no_match_means_no_concepts():
    assert classify("What's the weather like?", _vocab()) == []


def test_historical_intents():
    assert is_historical("How has NAV trended over the last year?")
    assert is_historical("month-end positions history")
    assert not is_historical("current holdings")


LIVE = {"asset": "view", "authority": "governed_view", "freshness": "live",
        "latencyClass": "interactive", "ordinal": 0, "jurisdiction": "US"}  # fmt: skip
SNAPSHOT = {"asset": "snapshot", "authority": "derived", "freshness": "daily",
            "latencyClass": "interactive", "ordinal": 1, "jurisdiction": "LU"}  # fmt: skip


def test_current_intents_prefer_fresh_sources():
    ranked = rank([SNAPSHOT, LIVE])
    assert [b["asset"] for b in ranked] == ["view", "snapshot"]
    assert ranked[0]["rank"] == 1 and set(ranked[0]["factors"]) == {
        "authority", "freshness", "latency", "custody"}  # fmt: skip


def test_historical_intents_prefer_materialized_history():
    assert [b["asset"] for b in rank([LIVE, SNAPSHOT], historical=True)] == ["snapshot", "view"]


def test_custody_is_a_scored_factor():
    ranked = rank([LIVE, SNAPSHOT], jurisdiction="LU")
    snap = next(b for b in ranked if b["asset"] == "snapshot")
    assert snap["factors"]["custody"] == 1
