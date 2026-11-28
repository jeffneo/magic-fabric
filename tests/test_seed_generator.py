"""Generator invariants. Pure: no stack needed."""

from __future__ import annotations

from datetime import timedelta

import pytest

from seed.generate import generate
from seed.scenario import load_scenario


@pytest.fixture(scope="module")
def scenario():
    return load_scenario()


@pytest.fixture(scope="module")
def estate(scenario):
    return generate(scenario)


def _ids(table, col):
    return {r[col] for r in table.dicts()}


def test_deterministic(scenario, estate):
    again = generate(scenario)
    for part in ("ops", "warehouse", "archive"):
        a, b = getattr(estate, part), getattr(again, part)
        assert a.keys() == b.keys()
        for name in a:
            assert a[name].rows == b[name].rows, f"{part}.{name} differs between runs"


def test_canonical_pm_manages_exactly_one_mandate(estate):
    portfolios = estate.ops["reference.portfolio"].dicts()
    mandates = {p["mandate_id"] for p in portfolios if p["manager_id"] == "u_pm_jordan"}
    assert mandates == {"m_nw_global_equity"}


def test_wall_restricted_securities_never_in_public_portfolios(estate):
    restricted = _ids(estate.ops["compliance.restricted_list"], "instrument_id")
    assert restricted, "scenario should produce wall-crossing restrictions"
    mandates = {m["mandate_id"]: m for m in estate.ops["reference.mandate"].dicts()}
    portfolio_bl = {
        p["portfolio_id"]: mandates[p["mandate_id"]]["business_line_id"]
        for p in estate.ops["reference.portfolio"].dicts()
    }
    public_holdings = {
        r["instrument_id"]
        for r in estate.ops["trading.position"].dicts()
        if portfolio_bl[r["portfolio_id"]] == "bl_public"
    }
    public_trades = {
        r["instrument_id"]
        for t in ("trading.trade",)
        for r in estate.ops[t].dicts()
        if portfolio_bl[r["portfolio_id"]] == "bl_public"
    } | {
        r["instrument_id"]
        for r in estate.archive["trades"].dicts()
        if portfolio_bl[r["portfolio_id"]] == "bl_public"
    }
    assert not restricted & public_holdings
    assert not restricted & public_trades


def test_mnpi_deals_link_to_restricted_issuers(estate):
    restricted_issuers = _ids(estate.ops["compliance.restricted_list"], "issuer")
    deals = estate.ops["deals.deal_pipeline"].dicts()
    linked = {d["linked_public_issuer"] for d in deals if d["mnpi"]}
    assert linked and linked <= restricted_issuers
    assert all(d["business_line_id"] == "bl_private" for d in deals)


def test_holdings_respect_strategy(scenario, estate):
    strategies = scenario["strategies"]
    mandates = {m["mandate_id"]: m for m in estate.ops["reference.mandate"].dicts()}
    portfolios = {p["portfolio_id"]: p for p in estate.ops["reference.portfolio"].dicts()}
    instruments = {i["instrument_id"]: i for i in estate.ops["reference.instrument"].dicts()}
    for pos in estate.ops["trading.position"].dicts():
        strat = strategies[mandates[portfolios[pos["portfolio_id"]]["mandate_id"]]["strategy"]]
        ins = instruments[pos["instrument_id"]]
        assert ins["asset_class"] in strat["asset_classes"]
        if "currencies" in strat:
            assert ins["currency"] in strat["currencies"]


def test_trades_split_between_ops_and_archive_by_window(scenario, estate):
    ops_start = scenario["as_of"] - timedelta(days=scenario["windows"]["ops_trade_days"])
    ops_trades = estate.ops["trading.trade"].dicts()
    archive_trades = estate.archive["trades"].dicts()
    assert ops_trades and archive_trades
    assert all(ops_start <= t["trade_date"] <= scenario["as_of"] for t in ops_trades)
    assert all(t["trade_date"] < ops_start for t in archive_trades)
    assert not _ids(estate.ops["trading.trade"], "trade_id") & _ids(
        estate.archive["trades"], "trade_id"
    )


def test_ops_referential_integrity(estate):
    trade_ids = _ids(estate.ops["trading.trade"], "trade_id")
    assert _ids(estate.ops["custody.settlement"], "trade_id") <= trade_ids
    assert _ids(estate.ops["compliance.compliance_check"], "trade_id") <= trade_ids
    cancelled = {
        t["trade_id"] for t in estate.ops["trading.trade"].dicts() if t["status"] == "cancelled"
    }
    assert not cancelled & _ids(estate.ops["custody.settlement"], "trade_id")


def test_warehouse_history_window(scenario, estate):
    as_of = scenario["as_of"]
    wh_start = as_of - timedelta(days=scenario["windows"]["warehouse_history_days"])
    navs = estate.warehouse["nav_daily"].dicts()
    assert min(r["as_of_date"] for r in navs) >= wh_start
    assert max(r["as_of_date"] for r in navs) == as_of
    perf = estate.warehouse["portfolio_performance"].dicts()
    latest = {(r["portfolio_id"], r["period"]) for r in perf if r["as_of_date"] == as_of}
    assert len(latest) == len(scenario["portfolios"]) * 4


def test_exposure_weights_sum_to_one(estate):
    totals: dict[tuple, float] = {}
    for r in estate.warehouse["exposure"].dicts():
        key = (r["portfolio_id"], r["dimension"])
        totals[key] = totals.get(key, 0) + r["weight"]
    assert all(abs(v - 1) < 1e-4 for v in totals.values())


def test_rls_scope_rows(scenario, estate):
    rows = estate.ops["security.principal_scope"].dicts()
    by_principal: dict[str, set] = {}
    for r in rows:
        by_principal.setdefault(r["principal_id"], set()).add(
            (r["business_line_id"], r["mandate_id"])
        )
    # The canonical PM is scoped to exactly one mandate.
    assert by_principal["u_pm_jordan"] == {("bl_public", "m_nw_global_equity")}
    # Compliance sits above the wall: whole-line scope on both sides.
    assert by_principal["u_cmp_dana"] == {("bl_public", None), ("bl_private", None)}
    # Agents get their ceiling, which never crosses into a line it doesn't name.
    for agent in scenario["agents"]:
        assert by_principal[agent["id"]] == {
            (bl, None) for bl in agent["ceiling"]["business_lines"]
        }
