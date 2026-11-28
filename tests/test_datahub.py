"""DataHub holds the estate's assets and the virtual layer's lineage.

Needs `docker compose --profile datahub up` and a `datahub-ingest` run; skipped otherwise.
"""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.stack

GMS = "http://localhost:8085/api/graphql"


def _gql(query: str, variables: dict | None = None) -> dict:
    r = httpx.post(GMS, json={"query": query, "variables": variables or {}}, timeout=30)
    r.raise_for_status()
    body = r.json()
    assert "errors" not in body, body["errors"]
    return body["data"]


@pytest.fixture(scope="module", autouse=True)
def require_datahub():
    try:
        total = _gql('{ searchAcrossEntities(input:{types:[DATASET], query:"*", count:1}) '
                     "{ total } }")["searchAcrossEntities"]["total"]  # fmt: skip
    except httpx.HTTPError:
        pytest.skip("DataHub is not running")
    if total == 0:
        pytest.skip("DataHub has no datasets: run the datahub-ingest job")


def _urn(platform: str, name: str) -> str:
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},DEV)"


def _upstreams(urn: str) -> set[str]:
    q = """query($u:String!){ dataset(urn:$u){ lineage(input:{direction:UPSTREAM,start:0,count:50})
           { relationships { entity { urn type } } } } }"""
    rels = _gql(q, {"u": urn})["dataset"]["lineage"]["relationships"]
    return {r["entity"]["urn"] for r in rels if r["entity"]["type"] == "DATASET"}


def _siblings(urn: str) -> set[str]:
    d = _gql("query($u:String!){ dataset(urn:$u){ siblings { siblings { urn } } } }", {"u": urn})
    return {s["urn"] for s in (d["dataset"]["siblings"] or {}).get("siblings", [])}


@pytest.mark.parametrize(
    ("platform", "name"),
    [("postgres", "ops.trading.trade"), ("iceberg", "archive.trades"),
     ("iceberg", "warehouse.nav_daily"), ("trino", "virtual.investment.trade_history")],
)  # fmt: skip
def test_assets_from_every_source_are_registered(platform, name):
    assert _gql("query($u:String!){ dataset(urn:$u){ urn } }", {"u": _urn(platform, name)})[
        "dataset"
    ]


def test_hot_cold_view_lineage_reaches_both_tiers():
    ups = _upstreams(_urn("trino", "virtual.investment.trade_history"))
    assert ups == {_urn("trino", "ops.trading.trade"), _urn("trino", "lakehouse.archive.trades")}


def test_federated_view_lineage_spans_postgres_and_iceberg():
    ups = _upstreams(_urn("trino", "virtual.investment.portfolio_overview"))
    assert _urn("trino", "ops.reference.portfolio") in ups
    assert _urn("trino", "lakehouse.warehouse.nav_daily") in ups


def test_trino_datasets_are_siblings_of_native_assets():
    assert _siblings(_urn("trino", "ops.trading.trade")) == {_urn("postgres", "ops.trading.trade")}
    assert _siblings(_urn("trino", "lakehouse.archive.trades")) == {
        _urn("iceberg", "archive.trades")
    }
