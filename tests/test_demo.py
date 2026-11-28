"""Milestone 8: the standards demo against the running stack.

One run with every side option on (trace -> episode, lineage in DataHub, a skill, an
A2A hand-off, the Ossie round trip, a Browser query that returns the paths), the A2A
delegation chain, and a slice of the modularity matrix. The full factored matrix is
`uv run demo matrix`; it is not repeated here.
"""

from __future__ import annotations

import urllib.parse

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from demo import matrix
from demo.hops import GATEWAYS
from demo.options import Options
from demo.run import execute
from graph.driver import driver as make_driver

pytestmark = pytest.mark.stack


@pytest.fixture(scope="module")
def driver():
    d = make_driver()
    try:
        d.verify_connectivity()
        for url in ("http://localhost:8085/health", "http://localhost:9100/health",
                    "http://localhost:8003/health"):  # fmt: skip
            httpx.get(url, timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("Neo4j, DataHub, the planner or the agents service is not running")
    yield d
    d.close()


def _gateway_up(name: str) -> bool:
    try:
        GATEWAYS[name].check()
        return True
    except RuntimeError:
        return False


@pytest.fixture(scope="module")
def full_run(driver):
    gw = "agentgateway" if _gateway_up("agentgateway") else "none"
    opts = Options("portfolio_manager", gateway=gw, a2a="human", token="obo",
                   telemetry=True, lineage=True, skills=True, exchange=True)  # fmt: skip
    return execute(opts)


def test_a_run_shows_plan_decisions_ids_and_hops(full_run):
    plan = full_run["plan"]
    assert plan and plan["mode"] == "delegated" and plan["onBehalfOf"] == "u_pm_jordan"
    assert plan["filters"]["mandate_id"] == ["m_nw_global_equity"]
    dec = full_run["decisions"]
    assert dec["decidedBy"] == ["opa", "openfga"]
    assert {r["policy"] for r in dec["applied"]} >= {"openfga:domain#worker",
                                                     "opa:seam.dataclass/allow"}  # fmt: skip
    assert any(x["concept"] == "settlement" for x in dec["prefiltered"])
    assert {r["hop"] for r in full_run["hops"]} >= {
        "Principal",
        "Agent → planner",
        "Gateway",
        "Decision behind AuthZEN",
        "Lineage",
    }
    assert all(c["status"] == "ok" for c in full_run["calls"])


def test_telemetry_becomes_an_episode_linked_to_the_plan(full_run):
    ep = full_run["episode"]
    assert ep["episode"] == f"otel:trace/{full_run['traceId']}"
    assert ep["plan"] == full_run["plan"]["planId"]
    assert ep["toolCalls"][0] == "plan_context:ok"


def test_lineage_reaches_datahub_against_the_ingested_datasets(full_run):
    assert full_run["lineage"]
    first = full_run["lineage"][0]
    urn = urllib.parse.quote(first["job"], safe="")
    r = httpx.get(f"http://localhost:8085/openapi/v3/entity/datajob/{urn}",
                  params={"aspects": "dataJobInputOutput"}, timeout=30)  # fmt: skip
    edges = r.raise_for_status().json()["dataJobInputOutput"]["value"]["inputDatasetEdges"]
    assert first["dataset"] in [e["destinationUrn"] for e in edges]
    assert first["dataset"].endswith(",DEV)")


def test_procedures_come_from_an_agent_skill(full_run):
    assert full_run["skill"] == "portfolio-review-for-tenant-t-northwind"


def test_a2a_hand_off_to_the_human_queue_waits_for_a_person(full_run):
    a = full_run["a2a"]
    assert a["state"] == "TASK_STATE_INPUT_REQUIRED"
    assert a["data"]["planId"] == full_run["plan"]["planId"]
    assert a["data"]["onBehalfOf"] == "u_pm_jordan"


def test_semantic_exchange_round_trips(full_run):
    x = full_run["exchange"]
    assert x["valid"] and x["roundTripIdentical"] and x["models"] == 3


def test_the_browser_query_returns_the_paths_behind_the_plan(full_run, driver):
    with driver.session() as s:
        rec = s.run(full_run["browserQuery"]).single()
    assert len(rec["request"]) == 2  # the agent, and the user it acts for
    assert rec["scope"] and rec["sources"] and rec["governance"] and rec["applied"]
    starts = {p.start_node["uid"] for p in rec["scope"]}
    assert starts == {"openfga:agent:a_portfolio_analyst", "openfga:user:u_pm_jordan"}
    assert all(p.end_node.labels == {"Jurisdiction"} for p in rec["sources"])


def test_a2a_delegation_runs_for_the_autonomous_agent_and_is_refused_when_delegated(driver):
    alone = execute(Options(a2a="delegate", telemetry=False))["a2a"]
    assert alone["state"] == "TASK_STATE_COMPLETED"
    assert alone["data"]["chain"] == ["a_portfolio_analyst", "a_settlement_ops"]
    assert "trading_operations" in alone["data"]["scope"]["domains"]
    for_jordan = execute(Options("portfolio_manager", a2a="delegate", telemetry=False))["a2a"]
    assert for_jordan["state"] == "TASK_STATE_FAILED"
    assert "may act ['autonomous'], not delegated" in for_jordan["text"]


def test_modularity_on_a_slice_of_the_matrix(driver):
    gateways = ["none"] + [g for g in ("agentgateway", "agent-router") if _gateway_up(g)]
    options = [Options(p, route, "none", gw, eng, tok, telemetry=False)
               for p in ("autonomous", "portfolio_manager")
               for route in ("mcp", "http") for gw in gateways
               for eng in ("openfga", "opa", "both")
               for tok in (("rfc8693", "obo") if p != "autonomous" else ("rfc8693",))
               if route == "mcp" or gw == "none"]  # fmt: skip
    report = matrix.check(matrix.run_matrix(options))
    assert report["ok"], report["failures"]
    assert {p: s["distinctPlans"] for p, s in report["principals"].items()} == {
        "autonomous": 1, "portfolio_manager": 1}  # fmt: skip
