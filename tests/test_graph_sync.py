"""Connectors into Neo4j: schema, idempotency, time-bounded history, paths, round trip.

Runs in a throwaway database (`seamtest`) that is created and dropped per session.
Needs the core stack, seeded OpenFGA, and DataHub with the estate ingested.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml
from neo4j.exceptions import Neo4jError, ServiceUnavailable

from connectors import datahub_events, ossie
from connectors.base import Snapshot
from connectors.datahub import DataHubConnector
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.scenario import ScenarioConnector
from graph import queries
from graph.driver import driver as make_driver
from graph.model import ALL_LABELS
from graph.sync import apply, apply_schema

pytestmark = pytest.mark.stack

DB = "seamtest"
T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)  # first sync
T1 = T0 + timedelta(hours=1)  # second sync
T2 = T0 + timedelta(hours=2)  # after a concept was removed


@pytest.fixture(scope="module")
def driver():
    d = make_driver()
    try:
        d.verify_connectivity()
    except ServiceUnavailable:
        pytest.skip("Neo4j is not running")
    try:
        httpx.get("http://localhost:8085/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("DataHub is not running")
    with d.session(database="system") as s:
        s.run(f"CREATE OR REPLACE DATABASE {DB} WAIT").consume()
    apply_schema(d, database=DB)
    yield d
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


@pytest.fixture(scope="module")
def semantic_dir(tmp_path_factory):
    """A copy of the Ossie models this module may edit."""
    d = tmp_path_factory.mktemp("semantic")
    for p in ossie.DEFAULT_DIR.glob("*.ossie.yaml"):
        shutil.copy(p, d / p.name)
    return d


def _connectors(semantic_dir):
    return [OpaConnector(), DataHubConnector(), OssieConnector(semantic_dir),
            OpenFgaConnector(), ScenarioConnector()]  # fmt: skip


@pytest.fixture(scope="module")
def synced(driver, semantic_dir):
    reports = [apply(driver, c, c.extract(), database=DB, now=T0)
               for c in _connectors(semantic_dir)]  # fmt: skip
    return {r.connector: r for r in reports}


def _q(driver, cypher: str, **params) -> list[dict]:
    with driver.session(database=DB) as s:
        return [r.data() for r in s.run(cypher, **params)]


def _named(driver, name: str, **params) -> list[dict]:
    with driver.session(database=DB) as s:
        return list(s.run(queries.load(name), at=params.pop("at", T1), **params))


# --- Schema ------------------------------------------------------------------------------


def test_every_label_has_a_uid_constraint(driver, synced):
    names = {r["name"] for r in _q(driver, "SHOW CONSTRAINTS YIELD name RETURN name")}
    assert {f"{label.lower()}_uid" for label in ALL_LABELS} <= names


def test_crossings_without_governance_properties_are_rejected(driver, synced):
    with pytest.raises(Neo4jError):
        _q(driver, "MATCH (c:Concept), (a:Asset) WITH c, a LIMIT 1 CREATE (c)-[:BOUND_TO]->(a)")


# --- Sync semantics --------------------------------------------------------------------------


def test_every_connector_resolves_all_its_endpoints(synced):
    for name, report in synced.items():
        assert report.unresolved == [], (name, report.unresolved[:3])
        assert report.nodes_seen > 0 or name == "scenario", name


def test_resync_is_idempotent(driver, synced, semantic_dir):
    before = _q(driver, "MATCH (n) RETURN count(n) AS n")[0]["n"]
    rels_before = _q(driver, "MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"]
    for c in _connectors(semantic_dir):
        r = apply(driver, c, c.extract(), database=DB, now=T1)
        assert (r.nodes_changed, r.crossings_opened, r.crossings_ended) == (0, 0, 0), str(r)
    assert _q(driver, "MATCH (n) RETURN count(n) AS n")[0]["n"] == before
    assert _q(driver, "MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"] == rels_before


def test_guard_refuses_a_mass_retire(driver, synced):
    empty = DataHubConnector()
    report = apply(driver, empty, Snapshot(), database=DB, now=T1)
    assert report.guarded and report.nodes_retired == 0 and report.crossings_ended == 0
    assert (
        _q(driver, "MATCH (a:Asset) WHERE a.retiredAt IS NOT NULL RETURN count(a) AS n")[0]["n"]
        == 0
    )


# --- Governance paths (assert the result and the path) ---------------------------------------


def _path_labels(record) -> list[str]:
    return [sorted(n.labels)[0] if len(n.labels) == 1 else "/".join(sorted(n.labels))
            for n in record["p"].nodes]  # fmt: skip


def test_concept_binding_path_reaches_a_jurisdiction(driver, synced):
    rows = _named(driver, "path_concept_binding", concept="position")
    primary = next(r for r in rows if r["role"] == "primary")
    assert primary["asset"] == "virtual.investment.positions"
    assert primary["route"] == "virtual_view" and primary["status"] == "candidate"
    assert [type(r).__name__ for r in primary["p"].relationships] == [
        "BOUND_TO", "SERVED_BY", "LOCATED_IN"]  # fmt: skip
    assert primary["jurisdiction"] == "US"
    # The alternate is a Trino alias of an Iceberg table: residency follows SAME_AS.
    alternate = next(r for r in rows if r["role"] == "alternate")
    assert alternate["homeAsset"] == "warehouse.position_snapshot"
    assert alternate["platform"] == "iceberg" and alternate["jurisdiction"] == "LU"
    assert "SAME_AS" in [type(r).__name__ for r in alternate["p"].relationships]


def test_mnpi_asset_is_governed_by_the_wall_policy(driver, synced):
    rows = _named(driver, "path_dataclass_governance", asset="ops.deals.deal_pipeline")
    policies = {(r["platform"], r["policy"]) for r in rows}
    assert ("postgres", "seam.dataclass.deny_mnpi_cross_wall") in policies
    path = next(r["p"] for r in rows if r["policy"].endswith("deny_mnpi_cross_wall"))
    assert [type(r).__name__ for r in path.relationships] == ["CLASSIFIED_AS", "GOVERNS"]
    assert path.nodes[1]["name"] == "dc_mnpi"


def test_canonical_pm_and_agent_scopes(driver, synced):
    pm = _named(driver, "path_principal_scope", principal="u_pm_jordan")
    assert [(r["grant"], r["covers"]) for r in pm] == [("GRANTED", "m_nw_global_equity")]
    assert pm[0]["policyRef"] == "openfga:mandate#manager"
    agent = _named(driver, "path_principal_scope", principal="a_portfolio_analyst")
    assert [(r["grant"], r["covers"]) for r in agent] == [("HAS_CEILING", "bl_public")]
    assert [type(r).__name__ for r in agent[0]["p"].relationships] == ["HAS_CEILING", "COVERS"]


def test_aurora_holdings_share_is_aggregate_and_anonymized_only(driver, synced):
    rows = _named(driver, "path_share_contract", tenant="t_aurora")
    holdings = next(r for r in rows if r["exposes"] == "lakehouse.warehouse.position_snapshot")
    assert holdings["dataClass"] == "dc_holdings"
    assert holdings["aggregateOnly"] is True and holdings["anonymizedOnly"] is True


def test_view_lineage_reaches_native_physical_assets(driver, synced):
    rows = _q(driver, """
        MATCH (src:Asset)-[r:VIRTUALIZED_BY]->(v:VirtualView {qualifiedName: $v})
        WHERE r.validTo IS NULL RETURN src.platform AS platform, src.qualifiedName AS name""",
              v="virtual.investment.trade_history")  # fmt: skip
    assert {("postgres", "ops.trading.trade"), ("iceberg", "archive.trades")} <= {
        (r["platform"], r["name"]) for r in rows}  # fmt: skip


# --- Time-bounded history --------------------------------------------------------------------


def test_removing_a_concept_ends_its_crossings_and_history_still_answers(driver, synced,
                                                                         semantic_dir):  # fmt: skip
    path = semantic_dir / "portfolio_management.ossie.yaml"
    model = yaml.safe_load(path.read_text())
    model["datasets"] = [d for d in model["datasets"] if d["name"] != "restricted_security"]
    path.write_text(yaml.safe_dump(model, sort_keys=False))
    report = apply(driver, OssieConnector(semantic_dir), OssieConnector(semantic_dir).extract(),
                   database=DB, now=T2)  # fmt: skip
    assert report.nodes_retired >= 1 and report.crossings_ended >= 1

    query = """
        MATCH (c:Concept {name: 'restricted_security'})-[r:BOUND_TO]->(a)
        WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
        RETURN a.qualifiedName AS asset"""
    assert _q(driver, query, at=T1) == [{"asset": "ops.compliance.restricted_list"}]
    assert _q(driver, query, at=T2 + timedelta(minutes=1)) == []
    retired = _q(driver, "MATCH (c:Concept {name: 'restricted_security'}) RETURN c.retiredAt AS t")
    assert retired[0]["t"] is not None


# --- Ossie round trip through the graph ------------------------------------------------------


def test_export_from_the_graph_matches_the_models(driver, synced, semantic_dir):
    exported = ossie.export_models(ossie.read_graph_view(driver, DB))
    source = {m["name"]: m for m in ossie.load_models(semantic_dir)}
    for m in exported:
        assert ossie.validate(m) == []
        assert json.dumps(m, sort_keys=True) == json.dumps(source[m["name"]], sort_keys=True)


def test_graph_edits_export_back_to_valid_ossie(driver, synced):
    # A steward certifies the materialized alternate for `position`; an analyst adds a
    # metric node and proposes its DEFINED_ON link (the workflow, not raw writes).
    from authz import openfga as fga
    from graph import certification as cert

    fga.reset_cache()
    concept = "ossie:portfolio_management/position"
    cid = _q(driver, """
        MATCH (:Concept {uid: $c})-[b:BOUND_TO]->(a:Asset)
        WHERE b.validTo IS NULL AND a.qualifiedName = 'lakehouse.warehouse.position_snapshot'
        RETURN b.cid AS cid""", c=concept)[0]["cid"]  # fmt: skip
    cert.certify(driver, DB, cid, by="u_pm_priya", reason="Month-end snapshot is authoritative")
    ext = "portfolio_management/position.holding_count"
    _q(driver, """
        CREATE (:Metric {uid: 'ossie:' + $ext, homeSystem: 'ossie', externalId: $ext,
                         version: 'manual', syncedAt: datetime(), name: 'holding_count',
                         expression: 'COUNT(DISTINCT instrument_id)', ordinal: 9})""",
       ext=ext)  # fmt: skip
    cert.propose(driver, DB, rel_type="DEFINED_ON", from_uid=f"ossie:{ext}", to_uid=concept,
                 by="u_an_sam")  # fmt: skip
    models = {m["name"]: m for m in ossie.export_models(ossie.read_graph_view(driver, DB))}
    pm = models["portfolio_management"]
    assert ossie.validate(pm) == []
    position = next(d for d in pm["datasets"] if d["name"] == "position")
    assert position["source"] == "lakehouse.warehouse.position_snapshot"  # certified wins
    ext = next(e for e in position["nonportable_extensions"] if e["vendor_name"] == "seam_graph")
    assert ext["data"]["alternate_sources"] == ["virtual.investment.positions"]
    assert [m["name"] for m in position["metrics"]][-1] == "holding_count"


# --- Keeping current: DataHub change events ----------------------------------------------


def test_datahub_tag_change_reaches_the_graph(driver, synced):
    gql = "http://localhost:8085/api/graphql"
    urn = "urn:li:dataset:(urn:li:dataPlatform:postgres,ops.reference.staff,DEV)"

    def tag(op: str) -> None:
        m = (f'mutation {{ {op}(input: {{tagUrn: "urn:li:tag:dc_client_pii", '
             f'resourceUrn: "{urn}"}}) }}')  # fmt: skip
        assert httpx.post(gql, json={"query": m}, timeout=10).json()["data"][op] is True

    def classes() -> list[dict]:
        return _q(driver, """MATCH (:Asset {externalId: $u})-[r:CLASSIFIED_AS]->(dc)
                             RETURN dc.name AS dc, r.validTo IS NULL AS open""", u=urn)  # fmt: skip

    def wait_for(expected: list[dict], timeout: float = 30) -> list[dict]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if (got := classes()) == expected:
                return got
            time.sleep(1)
        return classes()

    worker = threading.Thread(target=datahub_events.watch, daemon=True, kwargs={
        "on_batch": datahub_events.mirror_batch(driver, DB), "seconds": 70})  # fmt: skip
    worker.start()
    time.sleep(8)  # let the consumer join the group
    try:
        tag("addTag")
        assert wait_for([{"dc": "dc_client_pii", "open": True}]) == [
            {"dc": "dc_client_pii", "open": True}
        ]
    finally:
        tag("removeTag")
    assert wait_for([{"dc": "dc_client_pii", "open": False}]) == [
        {"dc": "dc_client_pii", "open": False}
    ]
