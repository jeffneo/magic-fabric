"""Milestone 4: the entitlement intersection and the AuthZEN decision flow.

The canonical test case: an autonomous agent whose ceiling is one business line, and
the same agent acting on behalf of a portfolio manager restricted to one mandate. The
same request must give different, correct scopes, each with a traceable decision path.

Graph-side tests run in a throwaway database; the HTTP tests hit the running adapter
(which reads the main graph, so run `uv run python -m connectors sync` first).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from authz import decision
from authz import openfga as fga
from connectors.datahub import DataHubConnector
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.scenario import ScenarioConnector
from graph import certification as cert
from graph.driver import driver as make_driver
from graph.sync import apply, apply_schema
from planner.entitlement import effective_scope
from seed import openfga as fga_seed
from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

pytestmark = pytest.mark.stack

DB = "authztest"
T0 = datetime(2026, 11, 22, 9, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
AGENT = "a_portfolio_analyst"
PUBLIC = ["m_aurora_euro_credit", "m_harbor_core_fi", "m_kestrel_balanced", "m_nw_global_equity"]
AUTONOMOUS = {"type": "agent", "id": AGENT}
FOR_JORDAN = AUTONOMOUS | {"properties": {"on_behalf_of": {"type": "user", "id": "u_pm_jordan"}}}
FOR_ALEX = AUTONOMOUS | {"properties": {"on_behalf_of": {"type": "user", "id": "u_pm_alex"}}}


@pytest.fixture(scope="module")
def driver():
    d = make_driver()
    try:
        d.verify_connectivity()
        httpx.get("http://localhost:8085/health", timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("Neo4j or DataHub is not running")
    fga_seed.seed(load_scenario(), DEFAULT_SCENARIO_DIR / "openfga" / "model.json")
    fga.reset_cache()
    with d.session(database="system") as s:
        s.run(f"CREATE OR REPLACE DATABASE {DB} WAIT").consume()
    apply_schema(d, database=DB)
    for c in (OpaConnector(), DataHubConnector(), OssieConnector(), OpenFgaConnector(),
              ScenarioConnector()):  # fmt: skip
        apply(d, c, c.extract(), database=DB, now=T0)
    yield d
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


def _ask(driver, subject, rtype, rid, **ctx) -> decision.Evaluation:
    req = {"subject": subject, "action": {"name": "read"},
           "resource": {"type": rtype, "id": rid}, "context": ctx}  # fmt: skip
    return decision.evaluate(req, driver=driver, database=DB, at=T0 + timedelta(minutes=5))


# --- The canonical test case: the pre-filter ----------------------------------------------


def test_autonomous_agent_gets_its_ceiling(driver):
    s = effective_scope(driver, DB, agent=AGENT, at=T0 + timedelta(minutes=5))
    assert s.mode == "autonomous"
    assert s.mandates == PUBLIC
    assert s.business_lines == ["bl_public"]
    assert s.tenants == ["t_aurora", "t_harbor", "t_kestrel", "t_northwind"]
    assert s.domains == ["portfolio_management"] and s.hosts == ["h_seam_platform"]
    for m in PUBLIC:  # the path is the explanation
        assert s.paths["mandate"][m] == [[
            f"openfga:agent:{AGENT}", "HAS_CEILING", "openfga:scope/business_line:bl_public",
            "COVERS", "openfga:business_line:bl_public", "<IN_BUSINESS_LINE",
            f"openfga:mandate:{m}",
        ]]  # fmt: skip
    assert s.paths["domain"]["portfolio_management"] == [[
        f"openfga:agent:{AGENT}", "MEMBER_OF", "openfga:process:pr_portfolio_management",
        "GRANTED", "openfga:scope/domain:portfolio_management", "COVERS",
        "ossie:portfolio_management",
    ]]  # fmt: skip


def test_same_agent_on_behalf_of_the_pm_is_narrowed_to_one_mandate(driver):
    s = effective_scope(driver, DB, agent=AGENT, user="u_pm_jordan", at=T0 + timedelta(minutes=5))
    assert s.mode == "delegated"
    assert s.mandates == ["m_nw_global_equity"] and s.tenants == ["t_northwind"]
    # Both principals' paths justify the one mandate left.
    assert s.paths["mandate"]["m_nw_global_equity"] == [
        [f"openfga:agent:{AGENT}", "HAS_CEILING", "openfga:scope/business_line:bl_public",
         "COVERS", "openfga:business_line:bl_public", "<IN_BUSINESS_LINE",
         "openfga:mandate:m_nw_global_equity"],
        ["openfga:user:u_pm_jordan", "GRANTED", "openfga:scope/mandate:m_nw_global_equity",
         "COVERS", "openfga:mandate:m_nw_global_equity"],
    ]  # fmt: skip
    # Every mandate the intersection removed says whose scope lacked it.
    removed = {e["element"]: e["missingFor"] for e in s.excluded if e["term"] == "mandate"}
    assert removed == {m: ["openfga:user:u_pm_jordan"] for m in PUBLIC if m != "m_nw_global_equity"}


def test_delegation_never_widens_past_the_agent_ceiling(driver):
    s = effective_scope(driver, DB, agent=AGENT, user="u_pm_alex", at=T0 + timedelta(minutes=5))
    assert s.mandates == []  # Alex's mandates are private-side; the agent's ceiling is public
    held_by_alex = {e["element"] for e in s.excluded if e["heldBy"] == "openfga:user:u_pm_alex"}
    assert held_by_alex == {"m_aurora_senior_loans", "m_nw_direct_lending"}


def test_scope_is_as_of_and_counts_only_certified_crossings(driver):
    # The estate steward deprecates Jordan's mandate grant at T1.
    with driver.session(database=DB) as s:
        cid = s.run("""MATCH (:Principal {name: 'u_pm_jordan'})-[g:GRANTED]->()
                       WHERE g.validTo IS NULL RETURN g.cid AS cid""").single()["cid"]
    cert.deprecate(driver, DB, cid, by="u_cmp_dana", reason="Mandate reassigned", now=T1)
    before = effective_scope(
        driver, DB, agent=AGENT, user="u_pm_jordan", at=T1 - timedelta(minutes=1)
    )
    after = effective_scope(
        driver, DB, agent=AGENT, user="u_pm_jordan", at=T1 + timedelta(minutes=1)
    )
    assert before.mandates == ["m_nw_global_equity"]
    assert after.mandates == []


# --- The canonical test case: decisions -----------------------------------------------------


@pytest.mark.parametrize("mandate", PUBLIC)
def test_mandate_decisions_differ_by_mode(driver, mandate):
    alone = _ask(driver, AUTONOMOUS, "mandate", mandate)
    for_jordan = _ask(driver, FOR_JORDAN, "mandate", mandate)
    assert alone.decision is True
    assert for_jordan.decision is (mandate == "m_nw_global_equity")
    # The trace names the engine, the policy and each principal's answer.
    trace = {(t["principal"], t["engine"]): t for t in for_jordan.context["trace"]}
    assert trace[(f"agent:{AGENT}", "openfga")]["allowed"] is True
    assert trace[("user:u_pm_jordan", "openfga")]["policy"] == "openfga:mandate#viewer"
    assert trace[("user:u_pm_jordan", "openfga")]["allowed"] is (mandate == "m_nw_global_equity")
    assert trace[("user:u_pm_jordan", "opa")]["applicable"] is False


def test_private_mandates_are_out_of_reach_even_for_their_pm_via_the_agent(driver):
    ev = _ask(driver, FOR_ALEX, "mandate", "m_nw_direct_lending")
    assert ev.decision is False
    assert ev.context["reason"] == f"openfga denied agent:{AGENT}"
    assert _ask(driver, {"type": "user", "id": "u_pm_alex"}, "mandate",
                "m_nw_direct_lending").decision is True  # fmt: skip


# --- Data classes through OPA, with context from the graph --------------------------------


@pytest.mark.parametrize(("subject", "allowed"), [
    (AUTONOMOUS, False),
    ({"type": "user", "id": "u_pm_jordan"}, False),
    ({"type": "user", "id": "u_an_noor"}, True),   # private-side analyst
    ({"type": "user", "id": "u_cmp_dana"}, True),  # compliance, above the wall
])  # fmt: skip
def test_the_wall_on_mnpi(driver, subject, allowed):
    ev = _ask(driver, subject, "asset", "ops.deals.deal_pipeline")
    assert ev.decision is allowed
    assert ev.context["graph"]["resource"]["dataClasses"] == ["dc_mnpi"]
    opa_entry = next(t for t in ev.context["trace"] if t["engine"] == "opa")
    assert opa_entry["fired"] == ([] if allowed else ["opa:seam.dataclass/deny_mnpi_cross_wall"])


def test_client_pii_needs_operations_or_compliance(driver):
    assert _ask(driver, {"type": "user", "id": "u_ops_casey"}, "asset",
                "ops.reference.client_contact").decision is True  # fmt: skip
    ev = _ask(driver, AUTONOMOUS, "asset", "ops.reference.client_contact")
    assert ev.decision is False and "deny_pii_without_need" in ev.context["reason"]


def test_a_view_inherits_classes_from_what_it_virtualizes(driver):
    ev = _ask(driver, AUTONOMOUS, "asset", "virtual.investment.positions")
    res = ev.context["graph"]["resource"]
    assert "dc_holdings" in res["dataClasses"]
    inherited = [p for p in res["classPaths"]["dc_holdings"] if "<VIRTUALIZED_BY" in p]
    assert inherited, "expected a path through the view's physical sources"


def test_concepts_need_domain_work_and_pass_their_bindings_classes(driver):
    assert _ask(driver, AUTONOMOUS, "concept", "position").decision is True
    trade = _ask(driver, AUTONOMOUS, "concept", "trade")
    assert trade.decision is False
    fga_entry = next(t for t in trade.context["trace"] if t["engine"] == "openfga")
    assert fga_entry["policy"] == "openfga:domain#worker"


# --- Engine choice -------------------------------------------------------------------------


def test_engine_choice_changes_who_decides_not_the_answer_where_both_apply(driver):
    both = _ask(driver, AUTONOMOUS, "asset", "ops.deals.deal_pipeline")
    opa_only = _ask(driver, AUTONOMOUS, "asset", "ops.deals.deal_pipeline", engines=["opa"])
    assert both.decision == opa_only.decision is False
    fga_only = _ask(driver, AUTONOMOUS, "asset", "ops.deals.deal_pipeline", engines=["openfga"])
    assert fga_only.decision is False
    assert fga_only.context["reason"] == "no applicable policy in the selected engines"


def test_bad_requests(driver):
    with pytest.raises(decision.BadRequest):
        _ask(driver, {"type": "user", "id": "u_pm_jordan",
                      "properties": {"on_behalf_of": {"type": "user", "id": "u_an_sam"}}},
             "mandate", "m_nw_global_equity")  # fmt: skip
    with pytest.raises(decision.BadRequest):
        _ask(driver, AUTONOMOUS, "portfolio", "p_nw_ge_growth")
    with pytest.raises(decision.BadRequest):
        _ask(driver, AUTONOMOUS, "mandate", "m_nw_global_equity", engines=["cedar"])


# --- Over HTTP, with tokens ------------------------------------------------------------------

PDP = "http://localhost:8001"
IDP = "http://localhost:8002"


def _token(sub: str, kind: str) -> str:
    return httpx.post(f"{IDP}/token", json={"sub": sub, "principal_type": kind}).json()[
        "access_token"
    ]


def _delegated(user: str) -> str:
    return httpx.post(f"{IDP}/token/exchange", data={
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": _token(user, "user"), "actor_token": _token(AGENT, "agent"),
    }).json()["access_token"]  # fmt: skip


def _post(path: str, body: dict, token: str) -> httpx.Response:
    return httpx.post(f"{PDP}{path}", json=body, timeout=30,
                      headers={"Authorization": f"Bearer {token}"})  # fmt: skip


def test_http_delegated_token_and_batch():
    items = [{"resource": {"type": "mandate", "id": m}} for m in PUBLIC]
    body = {"subject": FOR_JORDAN, "action": {"name": "read"}, "evaluations": items}
    r = _post("/access/v1/evaluations", body, _delegated("u_pm_jordan"))
    assert r.status_code == 200
    assert [e["decision"] for e in r.json()["evaluations"]] == [
        m == "m_nw_global_equity" for m in PUBLIC]  # fmt: skip
    body["options"] = {"evaluations_semantic": "deny_on_first_deny"}
    r = _post("/access/v1/evaluations", body, _delegated("u_pm_jordan"))
    assert [e["decision"] for e in r.json()["evaluations"]] == [False]  # stops at the first


def test_http_a_token_cannot_speak_for_someone_else():
    body = {"subject": FOR_JORDAN, "action": {"name": "read"},
            "resource": {"type": "mandate", "id": "m_nw_global_equity"}}  # fmt: skip
    assert _post("/access/v1/evaluation", body, _token(AGENT, "agent")).status_code == 403
    assert _post("/access/v1/evaluation", body, "not-a-jwt").status_code == 401
    ok = _post("/access/v1/evaluation", body, _delegated("u_pm_jordan"))
    assert ok.status_code == 200 and ok.json()["decision"] is True
