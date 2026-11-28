"""Checks against the seeded estate. Needs the core stack up and `uv run python -m seed` run."""

from __future__ import annotations

from datetime import timedelta

import psycopg
import pytest

from seamenv import postgres_dsn
from seed import iceberg, trino
from seed.generate import generate
from seed.scenario import load_scenario

pytestmark = pytest.mark.stack

ADMIN = postgres_dsn("admin")
APP_TOOL = postgres_dsn("app_tool")
TRINO_CONNECTOR = postgres_dsn("trino_connector")


@pytest.fixture(scope="module", autouse=True)
def require_seeded():
    try:
        with psycopg.connect(ADMIN, connect_timeout=2) as c:
            if c.execute("select to_regclass('trading.trade')").fetchone()[0] is None:
                pytest.skip("estate not seeded: run `uv run python -m seed`")
    except psycopg.OperationalError:
        pytest.skip("compose stack is not running")


@pytest.fixture(scope="module")
def scenario():
    return load_scenario()


@pytest.fixture(scope="module")
def estate(scenario):
    return generate(scenario)


@pytest.fixture(scope="module")
def seed_token():
    return trino.issue_token("svc_seed")


@pytest.fixture(scope="module")
def pm_token():
    return trino.issue_token("u_pm_jordan", "user")


# --- ops: Postgres with row-level security -----------------------------------------


def test_ops_row_counts_match_generator(estate):
    with psycopg.connect(ADMIN) as conn:
        for name, table in estate.ops.items():
            n = conn.execute(f"select count(*) from {name}").fetchone()[0]
            assert n == len(table.rows), name


def _visible(principal=None, actor=None, sql="select distinct portfolio_id from trading.position"):
    with psycopg.connect(APP_TOOL) as conn:
        if principal:
            conn.execute("select set_config('seam.principal', %s, true)", (principal,))
        if actor:
            conn.execute("select set_config('seam.actor', %s, true)", (actor,))
        return {r[0] for r in conn.execute(sql).fetchall()}


NW_EQUITY = {"p_nw_ge_growth", "p_nw_ge_value"}


def test_rls_without_a_principal_shows_nothing():
    assert _visible() == set()


def test_rls_canonical_case_autonomous_vs_delegated(estate):
    public = {
        p["portfolio_id"]
        for p in estate.ops["reference.portfolio"].dicts()
        if p["mandate_id"]
        in {m["mandate_id"] for m in estate.ops["reference.mandate"].dicts()
            if m["business_line_id"] == "bl_public"}
    }  # fmt: skip
    # Autonomous: the agent's own ceiling, one business line.
    assert _visible("a_portfolio_analyst") == public
    # On behalf of the PM: the PM's single mandate intersected with that ceiling.
    assert _visible("u_pm_jordan", "a_portfolio_analyst") == NW_EQUITY


def test_rls_delegation_cannot_widen_past_the_agent_ceiling():
    assert _visible("u_pm_alex") == {"p_nw_dl", "p_aurora_sl"}  # private side
    assert _visible("u_pm_alex", "a_portfolio_analyst") == set()  # ceiling is public only


def test_rls_wall_on_the_deal_pipeline():
    deals = "select deal_id from deals.deal_pipeline"
    assert len(_visible("u_an_noor", sql=deals)) == 10  # private-side analyst
    assert _visible("u_an_sam", sql=deals) == set()  # public-side analyst
    assert len(_visible("u_cmp_dana", sql=deals)) == 10  # compliance, above the wall
    with (
        psycopg.connect(TRINO_CONNECTOR) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute(deals)


# --- Iceberg: warehouse and archive namespaces ---------------------------------------


def test_iceberg_row_counts_match_generator(estate, seed_token):
    for ns, tables in (("warehouse", estate.warehouse), ("archive", estate.archive)):
        for name, table in tables.items():
            n = trino.run(f"SELECT count(*) FROM lakehouse.{ns}.{name}", seed_token)[0][0]
            assert n == len(table.rows), f"{ns}.{name}"


def test_iceberg_namespaces_record_retention():
    cat = iceberg.catalog()
    assert cat.load_namespace_properties("warehouse")["retention-days"] == "730"
    assert cat.load_namespace_properties("archive")["retention-days"] == "3650"


def test_archive_is_partitioned_by_year(seed_token):
    years = trino.run('SELECT count(*) FROM lakehouse.archive."trades$partitions"', seed_token)[0][
        0
    ]
    assert years >= 3


# --- Virtual layer: Trino logical views ----------------------------------------------


def test_virtual_views_are_stored_in_polaris():
    views = {v[1] for v in iceberg.catalog_named("virtual").list_views("investment")}
    assert views == {"positions", "portfolio_overview", "trade_history", "settlement_monitor"}


def test_federated_overview_joins_postgres_and_iceberg(estate, pm_token):
    rows = trino.run(
        "SELECT portfolio_id, nav, return_ytd FROM virtual.investment.portfolio_overview",
        pm_token,
    )
    assert len(rows) == len(estate.ops["reference.portfolio"].rows)
    assert all(nav is not None and ret is not None for _, nav, ret in rows)


def test_hot_cold_blend_splits_at_the_boundary(scenario, estate, pm_token):
    boundary = scenario["as_of"] - timedelta(days=scenario["windows"]["ops_trade_days"])
    rows = trino.run(
        "SELECT tier, count(*), min(trade_date), max(trade_date) "
        "FROM virtual.investment.trade_history GROUP BY tier",
        pm_token,
    )
    tiers = {r[0]: r[1:] for r in rows}
    assert tiers["hot"][0] == len(estate.ops["trading.trade"].rows)
    assert tiers["cold"][0] == len(estate.archive["trades"].rows)
    assert tiers["hot"][1] >= boundary.isoformat() > tiers["cold"][2]


def test_hot_cold_predicates_prune_the_other_side(seed_token):
    def plan(where: str) -> str:
        q = f"EXPLAIN SELECT count(*) FROM virtual.investment.trade_history WHERE {where}"
        return trino.run(q, seed_token)[0][0]

    recent = plan("trade_date >= DATE '2026-10-01'")
    assert "trading.trade" in recent or "trading" in recent
    assert "archive" not in recent
    old = plan("trade_date < DATE '2024-01-01'")
    assert "archive" in old
    assert "trading" not in old


def test_opa_enforces_the_callers_identity(pm_token):
    # A user reads views (DEFINER views: the owner's access covers the base tables)...
    assert trino.run("SELECT count(*) FROM virtual.investment.positions", pm_token)[0][0] > 0
    # ...but cannot reach ops through Trino, where RLS would not see them...
    with pytest.raises(trino.TrinoError, match="Access Denied"):
        trino.run("SELECT count(*) FROM ops.trading.trade", pm_token)
    # ...nor change anything.
    with pytest.raises(trino.TrinoError, match="Access Denied"):
        trino.run("CREATE SCHEMA lakehouse.scratch", pm_token)
