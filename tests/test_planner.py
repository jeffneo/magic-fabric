"""Milestone 5: the context planner, plan persistence, and the HTTP and MCP interfaces.

Planner tests run in a throwaway database with every connector synced and the
scenario's certifications applied (all but one, to leave a gap). The end-to-end tests
call the running planner and MCP server, which read the main graph.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from agent import client
from authz import openfga as fga
from connectors.a2a import A2AConnector
from connectors.datahub import DataHubConnector
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.scenario import ScenarioConnector
from graph import certification as cert
from graph.driver import driver as make_driver
from graph.sync import apply, apply_schema
from planner import plan as planner
from seed import openfga as fga_seed
from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

pytestmark = pytest.mark.stack

DB = "plantest"
T0 = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)
T3 = T0 + timedelta(hours=3)
AGENT = "a_portfolio_analyst"
INTENT = "Show the holdings and market value of my portfolios, and any failed settlements"
LEFT_UNCERTIFIED = "portfolio_management/exposure"


@pytest.fixture(scope="module")
def driver():
    d = make_driver()
    try:
        d.verify_connectivity()
        httpx.get("http://localhost:8085/health", timeout=3).raise_for_status()
        httpx.get("http://localhost:9100/health", timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("Neo4j, DataHub or the agents service is not running")
    sc = load_scenario()
    fga_seed.seed(sc, DEFAULT_SCENARIO_DIR / "openfga" / "model.json")
    fga.reset_cache()
    with d.session(database="system") as s:
        s.run(f"CREATE OR REPLACE DATABASE {DB} WAIT").consume()
    apply_schema(d, database=DB)
    for c in (OpaConnector(), DataHubConnector(), OssieConnector(), OpenFgaConnector(),
              A2AConnector(), ScenarioConnector()):  # fmt: skip
        apply(d, c, c.extract(), database=DB, now=T0)
    decisions = [x for x in sc["certifications"] if x["concept"] != LEFT_UNCERTIFIED]
    cert.apply_scenario(d, DB, decisions, now=T0 + timedelta(minutes=1))
    yield d
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


def _plan(driver, text: str, *, user: str | None = None, agent: str = AGENT,
          at: datetime = T1, **kwargs) -> dict:  # fmt: skip
    req = planner.PlanRequest(text, agent, user, **kwargs)
    return planner.plan(driver, DB, req, decide=planner.local_decider(driver, DB, at), at=at)


def _concept(plan: dict, name: str) -> dict:
    return next(c for c in plan["concepts"] if c["name"] == name)


def _q(driver, cypher: str, **params) -> list[dict]:
    with driver.session(database=DB) as s:
        return [r.data() for r in s.run(cypher, **params)]


# --- The canonical case, through the planner ----------------------------------------------


@pytest.fixture(scope="module")
def plans(driver):
    return {"autonomous": _plan(driver, INTENT),
            "delegated": _plan(driver, INTENT, user="u_pm_jordan")}  # fmt: skip


def test_same_intent_gives_different_scopes(plans):
    alone, for_jordan = plans["autonomous"], plans["delegated"]
    assert alone["mode"] == "autonomous" and for_jordan["mode"] == "delegated"
    public = ["m_aurora_euro_credit", "m_harbor_core_fi", "m_kestrel_balanced",
              "m_nw_global_equity"]  # fmt: skip
    assert alone["filters"]["mandate_id"] == public
    assert for_jordan["filters"] == {"mandate_id": ["m_nw_global_equity"],
                                     "tenant_id": ["t_northwind"]}  # fmt: skip
    # The concepts and the sources chosen for them do not depend on who is asking...
    assert [(c["name"], c["status"]) for c in alone["concepts"]] == [
        (c["name"], c["status"]) for c in for_jordan["concepts"]]  # fmt: skip
    assert alone["selected"] == for_jordan["selected"]
    # ...and the scope paths explain the difference.
    paths = for_jordan["scope"]["paths"]["mandate"]["m_nw_global_equity"]
    assert any(p[0] == "openfga:user:u_pm_jordan" and "GRANTED" in p for p in paths)


def test_concepts_outside_the_scope_are_named_with_a_reason(plans):
    settlement = _concept(plans["delegated"], "settlement")
    assert settlement["status"] == "out_of_scope"
    assert settlement["matchedBy"] == {"term": "failed settlement", "kind": "metric"}
    assert "trading_operations" in settlement["reason"]


def test_sources_are_ranked_with_their_factors_and_residency(plans):
    position = _concept(plans["delegated"], "position")
    assert position["status"] == "included" and position["decision"]["allowed"] is True
    top, *rest = position["bindings"]
    assert top["selected"] and top["asset"] == "virtual.investment.positions"
    assert top["route"] == "virtual_view" and top["factors"]["freshness"] == 4
    assert top["path"][-1] == "scenario:jurisdiction/US"
    snapshot = next(b for b in rest if b["asset"] == "lakehouse.warehouse.position_snapshot")
    assert snapshot["homeAsset"] == "warehouse.position_snapshot"
    assert snapshot["jurisdiction"] == "LU" and not snapshot["selected"]
    assert "dc_holdings" in top["dataClasses"]
    assert "opa:seam.dataclass/deny_external_holdings_detail" in top["policies"]


def test_historical_intents_select_materialized_history(driver):
    p = _plan(driver, "How have month-end positions trended over the last year?")
    position = _concept(p, "position")
    assert p["historical"] is True
    assert next(b for b in position["bindings"] if b["selected"])["asset"] == (
        "lakehouse.warehouse.position_snapshot"
    )


def test_a_concept_without_a_certified_binding_is_a_gap(driver):
    p = _plan(driver, "exposure by asset class")
    exposure = _concept(p, "exposure")
    assert exposure["status"] == "no_certified_source"
    assert p["gaps"] and p["gaps"][0].startswith("exposure:")


# --- Persistence ---------------------------------------------------------------------------


def test_the_plan_is_recorded_with_its_request_selections_and_decisions(driver, plans):
    p = plans["delegated"]
    rows = _q(driver, """
        MATCH (cp:ContextPlan {uid: $id})-[:FOR]->(r:Request)-[b:BY]->(who)
        RETURN r.intent AS intent, r.mode AS mode, b.role AS role,
               coalesce(who.agentId, who.name) AS who
        ORDER BY role""", id=p["planId"])  # fmt: skip
    assert [(r["role"], r["who"]) for r in rows] == [("agent", AGENT),
                                                     ("on_behalf_of", "u_pm_jordan")]  # fmt: skip
    assert rows[0]["intent"] == INTENT and rows[0]["mode"] == "delegated"

    # SELECTED points at the exact binding version the plan used.
    sel = _q(driver, """
        MATCH (cp:ContextPlan {uid: $id})-[s:SELECTED]->(a:Asset)
        MATCH (c:Concept {uid: s.concept})-[b:BOUND_TO]->(a) WHERE b.cid = s.bindingCid
        RETURN c.name AS concept, a.qualifiedName AS asset, b.status AS status""",
             id=p["planId"])  # fmt: skip
    assert {(r["concept"], r["asset"]) for r in sel} == {
        ("portfolio", "ops.reference.portfolio"),
        ("position", "virtual.investment.positions"),
    }
    assert {r["status"] for r in sel} == {"certified"}

    applied = _q(driver, """
        MATCH (:ContextPlan {uid: $id})-[x:APPLIED]->(pr:PolicyRef)
        RETURN pr.uid AS policy, x.engine AS engine, x.principal AS principal,
               x.decision AS decision""", id=p["planId"])  # fmt: skip
    principals = {(r["policy"], r["principal"]) for r in applied}
    assert ("openfga:domain#worker", f"agent:{AGENT}") in principals
    assert ("openfga:domain#worker", "user:u_pm_jordan") in principals
    assert ("opa:seam.dataclass/allow", "user:u_pm_jordan") in principals


def test_explain_reconstructs_the_plan_and_reports_drift(driver, plans):
    p = plans["delegated"]
    before = planner.explain(driver, DB, p["planId"], now=T1)
    assert before["drift"] == [] and before["plan"]["planId"] == p["planId"]
    assert any("on behalf of u_pm_jordan" in line for line in before["explanation"])

    # A steward deprecates the selected position binding after the plan was made.
    cid = next(
        s["bindingCid"] for s in p["selected"] if s["asset"] == "virtual.investment.positions"
    )
    cert.deprecate(driver, DB, cid, by="u_an_sam", reason="View under maintenance", now=T2)
    after = planner.explain(driver, DB, p["planId"], now=T3)
    assert [d["binding"] for d in after["drift"]] == [cid]
    assert "deprecated" in after["drift"][0]["change"]
    # The recorded plan is unchanged; a new plan picks the next certified source.
    assert after["plan"]["selected"] == p["selected"]
    fresh = _plan(driver, INTENT, user="u_pm_jordan", at=T3)
    position = _concept(fresh, "position")
    assert next(b for b in position["bindings"] if b["selected"])["asset"] == (
        "lakehouse.warehouse.position_snapshot"
    )


# --- Who may ask ------------------------------------------------------------------------------


def test_an_agent_may_act_only_in_its_declared_modes(driver):
    with pytest.raises(planner.PlanRefused, match="may act \\['autonomous'\\], not delegated"):
        _plan(driver, "failed settlements", agent="a_settlement_ops", user="u_ops_casey")
    with pytest.raises(planner.PlanRefused, match="unknown agent"):
        _plan(driver, INTENT, agent="a_nobody")


def test_each_agent_plans_within_its_own_domains(driver):
    p = _plan(driver, "Which settlements failed, by custodian?", agent="a_settlement_ops")
    assert {c["name"]: c["status"] for c in p["concepts"]} == {
        "custodian": "included", "settlement": "included"}  # fmt: skip
    assert p["scope"]["domains"] == ["trading_operations"]


# --- The same plan over HTTP and over MCP --------------------------------------------------


def _stable(plan: dict) -> dict:
    """What must not depend on the route: scope, concepts, selections, decisions."""
    return {"scope": {k: plan["scope"][k] for k in ("mandates", "tenants", "domains")},
            "concepts": [(c["name"], c["status"]) for c in plan["concepts"]],
            "selected": [(s["concept"], s["asset"]) for s in plan["selected"]],
            "policies": sorted((x["policy"], x["principal"], x["decision"])
                               for x in plan["policies"])}  # fmt: skip


def test_http_and_mcp_routes_give_the_same_plan():
    try:
        httpx.get("http://localhost:8003/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("planner service is not running")
    bearer = client.acting_token(AGENT, "u_pm_jordan")
    over_http = client.plan_http(bearer, INTENT)
    over_mcp = client.plan_mcp(bearer, INTENT)
    assert over_http["planId"] != over_mcp["planId"]  # each request is its own record
    assert _stable(over_http) == _stable(over_mcp)
    explained = client.call_mcp(bearer, "explain_plan", {"plan_id": over_mcp["planId"]})
    assert explained["planId"] == over_mcp["planId"]


def test_refusals_reach_the_caller_on_both_routes():
    bearer = client.acting_token("a_settlement_ops", "u_ops_casey")
    with pytest.raises(RuntimeError, match="not delegated"):
        client.plan_http(bearer, "failed settlements")
    with pytest.raises(RuntimeError, match="not delegated"):
        client.plan_mcp(bearer, "failed settlements")
    user_only = client.token("u_pm_jordan", "user")
    with pytest.raises(RuntimeError, match="only an agent"):
        client.plan_http(user_only, INTENT)
