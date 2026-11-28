"""Milestone 6: impact of change, access-path audit, process verification, and the tools
and workflows they run over. Every traversal asserts on its result and its path.

Graph tests run in a throwaway database with every connector synced; end-to-end tests
call the running analytics and MCP services (which read the main graph).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from agent import client
from authz import decision as authz
from authz import openfga as fga
from connectors.a2a import A2AConnector
from connectors.datahub import DataHubConnector
from connectors.mcp_tools import McpToolsConnector, registries_to_snapshot
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.scenario import ScenarioConnector
from connectors.workflows import WorkflowsConnector, workflows_to_snapshot
from graph import certification as cert
from graph.audit import audit
from graph.driver import driver as make_driver
from graph.impact import impact
from graph.process import dominates, verify
from graph.sync import apply, apply_schema
from seed import openfga as fga_seed
from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

DB = "traversaltest"
T0 = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
POSITION_TABLE = "ops.trading.position"


# --- Pure: workflow and registry mapping ------------------------------------------------

WF = {
    "document": {"dsl": "1.0.0", "namespace": "t", "name": "wf", "version": "1",
                 "metadata": {"agent": "a1", "controls": [
                     {"id": "c1", "name": "C", "protects": ["d"]}]}},
    "use": {"functions": {"f": {"call": "http", "metadata": {"mcpServer": "s", "mcpTool": "t1"}}}},
    "do": [
        {"a": {"call": "f"}},
        {"b": {"switch": [{"x": {"then": "d"}}, {"default": {"then": "c"}}]}},
        {"c": {"set": {}, "metadata": {"controls": ["c1"]}}},
        {"d": {"set": {}, "then": "end"}},
    ],
}  # fmt: skip


@pytest.mark.parametrize("_", [None])
def test_workflow_transitions_controls_and_tools(_):
    snap = workflows_to_snapshot([WF])
    nxt = {(c.from_uid.split("/")[-1], c.to_uid.split("/")[-1], c.key)
           for c in snap.crossings if c.type == "NEXT"}  # fmt: skip
    # a -> b (order), b -> d / c (switch cases), c -> d (order), d is terminal (then: end)
    assert nxt == {("a", "b", ""), ("b", "d", "x"), ("b", "c", "default"), ("c", "d", "")}
    by_type = {c.type: c for c in snap.crossings}
    assert by_type["USES"].to_uid == "mcp:s/t1"
    assert by_type["GUARDS"].to_uid == "workflow:wf/c"
    assert by_type["EXECUTES"].from_uid == "a2a:a1"
    control = next(n for n in snap.nodes if n.label == "Control")
    assert control.props["protects"] == ["workflow:wf/d"]


def test_workflow_rejects_a_transition_to_nowhere():
    bad = WF | {"do": [{"a": {"set": {}, "then": "missing"}}]}
    with pytest.raises(ValueError, match="unknown task"):
        workflows_to_snapshot([bad])


def test_tool_registry_meta_becomes_crossings():
    snap = registries_to_snapshot({"srv": ("http://x/mcp", [
        {"name": "t", "description": "", "meta": {
            "io.seam-graph/reads": ["ossie:m/c"], "io.seam-graph/produces": ["ossie:m/c.k"],
            "io.seam-graph/requires": ["openfga:scope/domain:m"]}},
        {"name": "bare", "description": "", "meta": None},
    ])})  # fmt: skip
    assert {(c.type, c.to_uid) for c in snap.crossings} == {
        ("READS", "ossie:m/c"), ("PRODUCES", "ossie:m/c.k"),
        ("REQUIRES", "openfga:scope/domain:m")}  # fmt: skip
    assert {n.uid for n in snap.nodes} == {"mcp:srv/t", "mcp:srv/bare"}


# --- Graph: a throwaway database with every connector ---------------------------------------


@pytest.fixture(scope="module")
def driver():
    d = make_driver()
    try:
        d.verify_connectivity()
        for url in ("http://localhost:8085/health", "http://localhost:9100/health",
                    "http://localhost:8000/health"):  # fmt: skip
            httpx.get(url, timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("the stack (Neo4j, DataHub, agents, analytics, MCP) is not running")
    sc = load_scenario()
    fga_seed.seed(sc, DEFAULT_SCENARIO_DIR / "openfga" / "model.json")
    fga.reset_cache()
    with d.session(database="system") as s:
        s.run(f"CREATE OR REPLACE DATABASE {DB} WAIT").consume()
    apply_schema(d, database=DB)
    connectors = (OpaConnector(), DataHubConnector(), OssieConnector(), OpenFgaConnector(),
                  A2AConnector(), McpToolsConnector(), WorkflowsConnector(),
                  ScenarioConnector())  # fmt: skip
    for c in connectors:
        report = apply(d, c, c.extract(), database=DB, now=T0)
        assert report.unresolved == [], (c.name, report.unresolved[:3])
    cert.apply_scenario(d, DB, sc["certifications"], now=T0 + timedelta(minutes=1))
    yield d
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


AT = T0 + timedelta(minutes=5)


# --- Impact of change ----------------------------------------------------------------------


def test_impact_reaches_tenants_through_tools_workflows_and_agents(driver):
    r = impact(driver, DB, POSITION_TABLE, at=AT)
    assert [c["name"] for c in r["concepts"]] == ["position"]
    assert {m["name"] for m in r["metrics"]} == {
        "market_value", "position_count", "equity_share_of_holdings", "invested_value"}  # fmt: skip
    assert [t["name"] for t in r["tools"]] == ["get_positions"]
    assert [(s["workflow"], s["name"]) for s in r["steps"]] == [
        ("portfolio-review", "getPositions")
    ]
    assert [a["agentId"] for a in r["agents"]] == ["a_portfolio_analyst"]
    assert [t["tenant"] for t in r["tenants"]] == [
        "t_aurora",
        "t_harbor",
        "t_kestrel",
        "t_northwind",
    ]
    # The path is the answer: table -> view -> concept -> tool -> step -> workflow -> agent
    # -> principal -> ceiling -> business line -> mandate -> tenant.
    chain = next(t for t in r["tenants"] if t["tenant"] == "t_northwind")["path"]
    assert chain[1::2] == [
        "VIRTUALIZED_BY", "<BOUND_TO", "<READS", "<USES", "<NEXT", "<STARTS_AT", "<EXECUTES",
        "ACTS_AS", "HAS_CEILING", "COVERS", "<IN_BUSINESS_LINE", "OF_TENANT"]  # fmt: skip
    assert chain[0].endswith("postgres,ops.trading.position,DEV)")
    assert chain[-1] == "openfga:tenant:t_northwind"


def test_field_level_impact_follows_the_column(driver):
    used = impact(driver, DB, POSITION_TABLE, field="market_value_base", at=AT)
    assert [(c["name"], c["fields"]) for c in used["concepts"]] == [
        ("position", ["market_value_base"])]  # fmt: skip
    assert {m["name"] for m in used["metrics"]} == {
        "market_value", "equity_share_of_holdings", "invested_value"}  # fmt: skip
    quantity = impact(driver, DB, POSITION_TABLE, field="quantity", at=AT)
    assert quantity["metrics"] == []  # bound, but no metric uses the column
    unused = impact(driver, DB, POSITION_TABLE, field="no_such_column", at=AT)
    assert unused["concepts"] == [] and unused["tenants"] == []


def test_impact_reports_tenants_reached_by_a_share(driver):
    r = impact(driver, DB, "lakehouse.warehouse.position_snapshot", at=AT)
    share = next(s for s in r["shares"] if s["share"] == "sh_aurora_holdings")
    assert share["tenant"] == "t_aurora"
    assert share["path"][-2:] == ["TO", "openfga:tenant:t_aurora"]


def test_impact_is_as_of(driver):
    view = "datahub:urn:li:dataset:(urn:li:dataPlatform:trino,virtual.investment.positions,DEV)"
    with driver.session(database=DB) as s:
        cid = s.run(
            """MATCH (:Concept {name: 'position'})-[b:BOUND_TO]->({uid: $v})
                       WHERE b.validTo IS NULL RETURN b.cid AS cid""",
            v=view,
        ).single()["cid"]
    cert.deprecate(driver, DB, cid, by="u_an_sam", reason="View retired", now=T1)
    assert [c["name"] for c in impact(driver, DB, POSITION_TABLE, at=AT)["concepts"]] == [
        "position"
    ]
    assert impact(driver, DB, POSITION_TABLE, at=T1 + timedelta(minutes=1))["concepts"] == []


# --- Access-path audit ------------------------------------------------------------------------


def _decider(driver):
    def decide(actor: str, asset: str) -> dict:
        req = {"subject": {"type": "agent", "id": actor}, "action": {"name": "read"},
               "resource": {"type": "asset", "id": asset}}  # fmt: skip
        return authz.evaluate(req, driver=driver, database=DB, at=AT).as_dict()

    return decide


def test_audit_holdings_every_route_and_the_share(driver):
    r = audit(driver, DB, "a_portfolio_analyst", "dc_holdings", at=AT, decide=_decider(driver))
    assert r["reachable"] and r["routes"] == ["planning", "tool:produces", "tool:reads"]
    assert "virtual.investment.positions" in r["assets"]
    tool_path = next(p for p in r["paths"] if p["route"] == "tool:reads"
                     and p["concept"].endswith("/position"))["path"]  # fmt: skip
    assert tool_path[1::2][:4] == ["EXECUTES", "STARTS_AT", "NEXT", "USES"]
    assert tool_path[-2:] == ["CLASSIFIED_AS", "opa:dataclass/dc_holdings"]
    assert all(p["decision"]["permitted"] for p in r["paths"])
    assert [(s["share"], s["tenant"], s["aggregateOnly"], s["anonymizedOnly"])
            for s in r["shares"]] == [("sh_aurora_holdings", "t_aurora", True, True)]  # fmt: skip


def test_audit_finds_no_path_across_the_wall(driver):
    r = audit(driver, DB, "a_portfolio_analyst", "dc_mnpi", at=AT)
    assert r["reachable"] is False and r["paths"] == []


def test_audit_follows_delegation_chains(driver):
    r = audit(driver, DB, "a_portfolio_analyst", "dc_reference", at=AT)
    assert "a_settlement_ops" in r["viaDelegation"]
    delegated = next(p for p in r["paths"] if p["delegated"])
    assert delegated["path"][:3] == ["a2a:a_portfolio_analyst", "MAY_DELEGATE_TO",
                                     "a2a:a_settlement_ops"]  # fmt: skip


# --- Process verification ----------------------------------------------------------------------


def test_portfolio_review_is_sound(driver):
    v = verify(driver, DB, "portfolio-review")
    assert v["unreachable"] == [] and v["cycles"] == [] and v["violations"] == []
    assert [d["dominates"] for d in v["dominance"]] == [True]


def test_settlement_triage_flaws_are_found_with_counterexamples(driver):
    v = verify(driver, DB, "settlement-triage")
    assert [set(c["loop"]) for c in v["cycles"]] == [
        {"getSettlements", "route", "waitForCustodian"}
    ]
    (violation,) = v["violations"]
    assert violation["control"] == "workflow:control/ctl_four_eyes"
    assert violation["bypass"] == ["planContext", "getSettlements", "route", "notifyCustodian"]
    # Through the escalation branch the control is passed: a direct check confirms the
    # guarded step itself is dominated.
    assert dominates(driver, DB, "settlement-triage", "workflow:control/ctl_four_eyes",
                     "workflow:settlement-triage/escalate")["dominates"] is True  # fmt: skip


# --- End to end: tools execute plans; traversals over MCP ------------------------------------

ANALYTICS = "http://localhost:8000/mcp"


def test_tools_execute_the_plan_and_the_sources_enforce():
    jordan = client.acting_token("a_portfolio_analyst", "u_pm_jordan")
    plan = client.plan_http(jordan, "holdings and overview of my portfolios")
    positions = client.call_mcp(jordan, "get_positions", {"plan_id": plan["planId"]}, ANALYTICS)
    assert positions["enforcedBy"].startswith("trino") and positions["rowCount"] > 0
    assert "mandate_id IN ('m_nw_global_equity')" in positions["query"]
    overview = client.call_mcp(jordan, "get_portfolio_overview", {"plan_id": plan["planId"]},
                               ANALYTICS)  # fmt: skip
    assert overview["enforcedBy"] == "postgres row-level security"
    assert overview["rowCount"] == 2  # Jordan's two sleeves, and RLS agrees
    other = client.acting_token("a_portfolio_analyst")
    with pytest.raises(RuntimeError, match="another principal"):
        client.call_mcp(other, "get_positions", {"plan_id": plan["planId"]}, ANALYTICS)


def test_traversals_over_mcp_and_who_may_audit():
    agent = client.acting_token("a_portfolio_analyst")
    r = client.call_mcp(agent, "impact_of_change", {"asset": POSITION_TABLE})
    assert "t_northwind" in [t["tenant"] for t in r["tenants"]]
    dana = client.token("u_cmp_dana", "user")
    a = client.call_mcp(dana, "audit_access_paths",
                        {"agent": "a_portfolio_analyst", "data_class": "dc_holdings"})  # fmt: skip
    assert a["reachable"] and a["authorizedBy"].endswith("domain:estate=allow")
    with pytest.raises(RuntimeError, match="not authorized"):
        client.call_mcp(client.token("u_an_sam", "user"), "audit_access_paths",
                        {"agent": "a_portfolio_analyst", "data_class": "dc_holdings"})  # fmt: skip
