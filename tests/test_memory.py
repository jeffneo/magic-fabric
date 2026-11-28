"""Milestone 7: traces -> episodes -> candidates -> ratification -> knowledge -> skills.

Graph tests use a throwaway database: real plans from the planner, and traces in the
collector's file format built over those plans (tests/otlp.py). Three procedures with
different evidence give three different shareability verdicts:

  A  Jordan's runs, Northwind only    -> tenant_only (no term for Northwind holdings)
  B  Mateo's runs, Aurora only        -> aggregated_anonymized_only (Aurora's terms)
  C  the agent alone, all four public tenants -> tenant_only, but agent-private is fine
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from agent import client
from agent import skills as agent_skills
from authz import openfga as fga
from connectors.a2a import A2AConnector
from connectors.datahub import DataHubConnector
from connectors.mcp_tools import McpToolsConnector
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.otel import OtelConnector
from connectors.scenario import ScenarioConnector
from connectors.workflows import WorkflowsConnector
from graph import certification as cert
from graph.driver import driver as make_driver
from graph.sync import apply, apply_schema
from memory import knowledge, shareability, skills
from memory.candidates import MemoryMiner
from planner import plan as planner
from seed import openfga as fga_seed
from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

from .otlp import trace_line

DB = "memorytest"
T0 = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)
T = {i: T0 + timedelta(hours=i) for i in range(1, 8)}
AGENT = "a_portfolio_analyst"
PM = "ossie:portfolio_management"
TOOLS_A = ["get_positions", "get_exposure", "get_performance"]
TOOLS_B = ["get_exposure", "get_positions"]
TOOLS_C = ["get_positions"]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = make_driver()
    try:
        d.verify_connectivity()
        for url in ("http://localhost:8085/health", "http://localhost:9100/health",
                    "http://localhost:8000/health"):  # fmt: skip
            httpx.get(url, timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("the stack is not running")
    sc = load_scenario()
    fga_seed.seed(sc, DEFAULT_SCENARIO_DIR / "openfga" / "model.json")
    fga.reset_cache()
    with d.session(database="system") as s:
        s.run(f"CREATE OR REPLACE DATABASE {DB} WAIT").consume()
    apply_schema(d, database=DB)
    for c in (
        OpaConnector(),
        DataHubConnector(),
        OssieConnector(),
        OpenFgaConnector(),
        A2AConnector(),
        McpToolsConnector(),
        WorkflowsConnector(),
        ScenarioConnector(),
    ):
        apply(d, c, c.extract(), database=DB, now=T0)
    cert.apply_scenario(d, DB, sc["certifications"], now=T0 + timedelta(minutes=1))

    def make_plan(user: str | None) -> str:
        at = T0 + timedelta(minutes=5)
        req = planner.PlanRequest(
            "portfolio review",
            AGENT,
            user,
            concepts=(f"{PM}/position", f"{PM}/exposure", f"{PM}/portfolio_performance"),
        )
        return planner.plan(d, DB, req, decide=planner.local_decider(d, DB, at), at=at)["planId"]

    traces = tmp_path_factory.mktemp("traces")
    lines = []
    for user, tools in (("u_pm_jordan", TOOLS_A), ("u_pm_mateo", TOOLS_B), (None, TOOLS_C)):
        for _ in range(2):
            lines.append(trace_line(agent=AGENT, plan_id=make_plan(user), tools=tools,
                                    on_behalf_of=user)[1])  # fmt: skip
    (traces / "traces.jsonl").write_text("\n".join(lines) + "\n")
    apply(d, OtelConnector(traces), OtelConnector(traces).extract(), database=DB, now=T0)
    miner = MemoryMiner(d, DB)
    apply(d, miner, miner.extract(), database=DB, now=T0 + timedelta(minutes=10))
    yield {"driver": d, "traces": traces, "skills": tmp_path_factory.mktemp("skills")}
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


def _q(env, cypher: str, **params) -> list[dict]:
    with env["driver"].session(database=DB) as s:
        return [r.data() for r in s.run(cypher, **params)]


def _procedure(env, tools: list[str]) -> str:
    return _q(env, "MATCH (k:Candidate {kind: 'procedural'}) WHERE k.procedure = $t "
                   "RETURN k.uid AS uid", t=tools)[0]["uid"]  # fmt: skip


# --- Episodes and candidates ------------------------------------------------------------


def test_episodes_follow_plans_and_record_the_tools_they_used(env):
    rows = _q(env, """
        MATCH p = (e:Episode)-[:FOLLOWED]->(cp:ContextPlan)-[:FOR]->(:Request)-[:BY]->(a:Agent)
        RETURN count(DISTINCT e) AS episodes, collect(DISTINCT a.agentId) AS agents,
               [r IN relationships(head(collect(p))) | type(r)] AS hops""")  # fmt: skip
    assert rows[0]["episodes"] == 6 and rows[0]["agents"] == [AGENT]
    assert rows[0]["hops"] == ["FOLLOWED", "FOR", "BY"]
    used = _q(env, "MATCH (:Episode)-[u:USED]->(t:Tool) RETURN DISTINCT t.name AS tool")
    assert {r["tool"] for r in used} == {"plan_context", *TOOLS_A}


def test_each_repeated_procedure_is_a_candidate_with_its_evidence(env):
    for tools in (TOOLS_A, TOOLS_B, TOOLS_C):
        uid = _procedure(env, tools)
        ev = _q(env, "MATCH (:Candidate {uid: $u})-[d:DERIVED_FROM]->(e:Episode) "
                     "RETURN count(e) AS n, collect(DISTINCT d.method) AS m", u=uid)  # fmt: skip
        assert ev == [{"n": 2, "m": ["inferred"]}]


# --- Shareability (traversal 5) ---------------------------------------------------------------


def test_shareability_verdicts_follow_the_tenants_contract_terms(env):
    d = env["driver"]
    a = shareability.check(d, DB, _procedure(env, TOOLS_A))
    assert a["tenantsTouched"] == ["t_northwind"] and a["verdict"] == "tenant_only"
    assert a["missingTerms"] == [{"tenant": "t_northwind", "dataClass": "dc_holdings"}]
    b = shareability.check(d, DB, _procedure(env, TOOLS_B))
    assert b["tenantsTouched"] == ["t_aurora"]
    assert b["verdict"] == "aggregated_anonymized_only"
    c = shareability.check(d, DB, _procedure(env, TOOLS_C))
    assert c["tenantsTouched"] == ["t_aurora", "t_harbor", "t_kestrel", "t_northwind"]
    assert c["verdict"] == "tenant_only"
    # The evidence trail is a path: candidate -> episode -> plan -> selected asset.
    hops = a["evidence"][0]["path"][1::2]
    assert hops == ["DERIVED_FROM", "FOLLOWED", "SELECTED"]
    assert "dc_reference" in a["dataClasses"] and "dc_reference" not in a["tenantDataClasses"]


# --- The ratification gate ---------------------------------------------------------------------


def test_ratification_needs_a_steward_and_an_allowed_scope(env):
    d, a = env["driver"], _procedure(env, TOOLS_A)
    with pytest.raises(knowledge.RatificationRefused, match="not authorized"):
        knowledge.ratify(d, DB, a, by="u_ops_casey", scope="tenant:t_northwind",
                         reason="ok", now=T[1])  # fmt: skip
    with pytest.raises(knowledge.RatificationRefused, match="dc_holdings data leave it"):
        knowledge.ratify(d, DB, a, by="u_an_sam", scope="shared", reason="ok", now=T[1])
    with pytest.raises(knowledge.RatificationRefused, match="reason"):
        knowledge.ratify(d, DB, a, by="u_an_sam", scope="tenant:t_northwind", reason=" ")
    out = knowledge.ratify(d, DB, a, by="u_an_sam", scope="tenant:t_northwind",
                           reason="How Northwind reviews run", now=T[1])  # fmt: skip
    assert out["scope"] == "tenant:t_northwind" and out["verdict"] == "tenant_only"
    with pytest.raises(knowledge.RatificationRefused, match="already ratified"):
        knowledge.ratify(d, DB, a, by="u_pm_priya", scope="tenant:t_northwind",
                         reason="again", now=T[1])  # fmt: skip
    path = _q(env, """
        MATCH p = (ki:KnowledgeItem {uid: $k})-[:PROMOTED_FROM]->(:Candidate)
                  <-[:RATIFIES]-(:Ratification)-[:BY]->(u:User)
        MATCH (ki)-[:SCOPED_TO]->(:Scope)-[:COVERS]->(t:Tenant)
        RETURN u.name AS by, t.name AS tenant, [r IN relationships(p) | type(r)] AS hops""",
              k=out["knowledge"])  # fmt: skip
    assert path == [{"by": "u_an_sam", "tenant": "t_northwind",
                     "hops": ["PROMOTED_FROM", "RATIFIES", "BY"]}]  # fmt: skip


def test_aggregated_only_terms_need_an_attestation_to_share(env):
    d, b = env["driver"], _procedure(env, TOOLS_B)
    with pytest.raises(knowledge.RatificationRefused, match="aggregated"):
        knowledge.ratify(d, DB, b, by="u_an_sam", scope="shared", reason="ok", now=T[2])
    out = knowledge.ratify(d, DB, b, by="u_an_sam", scope="shared", reason="Aggregate pattern",
                           attest_aggregated=True, now=T[2])  # fmt: skip
    assert out["scope"] == "shared"


def test_multi_tenant_knowledge_can_stay_private_to_the_agent(env):
    d, c = env["driver"], _procedure(env, TOOLS_C)
    with pytest.raises(knowledge.RatificationRefused, match="leave it"):
        knowledge.ratify(d, DB, c, by="u_an_sam", scope="tenant:t_northwind", reason="x",
                         now=T[3])  # fmt: skip
    with pytest.raises(knowledge.RatificationRefused, match="cannot see"):
        knowledge.ratify(d, DB, c, by="u_an_sam", scope="user:u_pm_jordan", reason="x",
                         now=T[3])  # fmt: skip
    out = knowledge.ratify(d, DB, c, by="u_an_sam", scope=f"agent:{AGENT}",
                           reason="The agent's own habit", now=T[3])  # fmt: skip
    assert out["scope"] == f"agent:{AGENT}"


# --- Plans include knowledge whose scope covers them ---------------------------------------


def _plan(env, user: str | None, at: datetime) -> dict:
    d = env["driver"]
    req = planner.PlanRequest("holdings of my portfolios", AGENT, user)
    return planner.plan(d, DB, req, decide=planner.local_decider(d, DB, at), at=at)


def test_plans_include_only_knowledge_scoped_to_cover_them(env):
    scopes = {
        who: sorted(k["scope"] for k in _plan(env, who, T[4])["knowledge"])
        for who in ("u_pm_jordan", "u_pm_priya", "u_pm_mateo")
    }
    assert scopes["u_pm_jordan"] == sorted([f"agent:{AGENT}", "shared", "tenant:t_northwind"])
    assert scopes["u_pm_priya"] == sorted([f"agent:{AGENT}", "shared"])  # not Northwind's
    assert scopes["u_pm_mateo"] == sorted([f"agent:{AGENT}", "shared"])
    jordan = _plan(env, "u_pm_jordan", T[4])
    included = _q(env, "MATCH (:ContextPlan {uid: $p})-[:INCLUDED]->(k:KnowledgeItem) "
                       "RETURN count(k) AS n", p=jordan["planId"])  # fmt: skip
    assert included == [{"n": 3}]


def test_demotion_stops_inclusion_and_is_as_of(env):
    d = env["driver"]
    a = next(k for k in knowledge.items(d, DB) if k["scope"] == "tenant:t_northwind")
    knowledge.deprecate(d, DB, a["uid"], by="u_an_sam", reason="Procedure changed", now=T[5])
    earlier = _plan(env, "u_pm_jordan", T[4] + timedelta(minutes=30))
    before = {k["uid"] for k in earlier["knowledge"]}
    after = {k["uid"] for k in _plan(env, "u_pm_jordan", T[6])["knowledge"]}
    assert a["uid"] in before and a["uid"] not in after
    with pytest.raises(knowledge.RatificationRefused, match="not live"):
        knowledge.deprecate(d, DB, a["uid"], by="u_an_sam", reason="again", now=T[6])


# --- Agent Skills -------------------------------------------------------------------------------


def test_procedures_export_as_agent_skills_with_provenance(env):
    d, out = env["driver"], env["skills"]
    written, snap = skills.export(d, DB, out, at=T[6])
    apply(d, skills.SkillsPublisher(snap), snap, database=DB, now=T[6])
    names = sorted(p.name for p in written)
    # The demoted Northwind procedure is gone; the shared and agent-private ones remain.
    assert names == ["portfolio-review-for-agent-a-portfolio-analyst",
                     "portfolio-review-for-shared"]  # fmt: skip
    loaded = {s.name: s for s in agent_skills.load(out)}
    shared = loaded["portfolio-review-for-shared"]
    assert shared.tools == TOOLS_B and shared.meta("scope") == "shared"
    assert shared.meta("knowledge").startswith("memory:knowledge/")
    published = _q(env, "MATCH (k:KnowledgeItem)-[p:PUBLISHED_AS]->(s:Skill) "
                        "WHERE p.validTo IS NULL RETURN s.name AS name ORDER BY name")  # fmt: skip
    assert [r["name"] for r in published] == names
    # An agent picks the narrowest skill that covers its run.
    pick = agent_skills.choose(list(loaded.values()), workflow="portfolio-review", agent=AGENT,
                               tenants=["t_harbor"])  # fmt: skip
    assert pick.name == "portfolio-review-for-agent-a-portfolio-analyst"


# --- End to end: a real traced run becomes an episode in the main graph --------------------


def test_a_traced_run_reaches_the_graph_as_an_episode(tmp_path):
    from agent.runner import run
    from graph.driver import NEO4J_DATABASE

    out = run(AGENT, "portfolio-review", "holdings and exposure", on_behalf_of="u_pm_jordan",
              skills_dir=Path(tmp_path))  # fmt: skip
    assert out.plan and out.trace_id
    deadline, found = time.monotonic() + 30, []
    d = make_driver()
    try:
        while time.monotonic() < deadline and not found:
            apply(d, OtelConnector(), OtelConnector().extract(), database=NEO4J_DATABASE)
            with d.session(database=NEO4J_DATABASE) as s:
                found = s.run("""MATCH (e:Episode {traceId: $t})-[:FOLLOWED]->(p:ContextPlan)
                                 RETURN p.uid AS plan, e.toolCalls AS calls""",
                              t=out.trace_id).data()  # fmt: skip
            if not found:
                time.sleep(2)
    finally:
        d.close()
    assert found and found[0]["plan"] == out.plan["planId"]
    assert found[0]["calls"][0] == "plan_context:ok"
    verdict = client.call_mcp(client.token("u_cmp_dana", "user"), "check_memory_shareability",
                              {"candidate": "memory:candidate/does-not-exist"})  # fmt: skip
    assert verdict == {"candidate": "memory:candidate/does-not-exist", "found": False}
