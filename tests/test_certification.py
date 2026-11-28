"""Certification workflow and time-bounded queries, in a throwaway database.

The tests run in order and share one timeline: sync at T0, decisions at T1..T6.
Needs the core stack (Neo4j, OpenFGA, OPA) and DataHub with the estate ingested.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml
from neo4j.exceptions import ServiceUnavailable

from authz import openfga as fga
from connectors import ossie
from connectors.datahub import DataHubConnector
from connectors.opa import OpaConnector
from connectors.openfga import OpenFgaConnector
from connectors.ossie import OssieConnector
from connectors.scenario import ScenarioConnector
from graph import certification as cert
from graph import history
from graph.driver import driver as make_driver
from graph.sync import apply, apply_schema
from seed import openfga as fga_seed
from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

pytestmark = pytest.mark.stack

DB = "certtest"
T0 = datetime(2026, 11, 21, 9, 0, tzinfo=UTC)
T = {i: T0 + timedelta(hours=i) for i in range(1, 10)}
POSITION = "ossie:portfolio_management/position"


def _asset(source: str) -> str:
    return ossie.asset_uid_for_source(source)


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
    yield d
    with d.session(database="system") as s:
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    d.close()


@pytest.fixture(scope="module")
def semantic_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("semantic")
    for p in ossie.DEFAULT_DIR.glob("*.ossie.yaml"):
        shutil.copy(p, d / p.name)
    return d


@pytest.fixture(scope="module")
def synced(driver, semantic_dir):
    for c in (OpaConnector(), DataHubConnector(), OssieConnector(semantic_dir),
              OpenFgaConnector(), ScenarioConnector()):  # fmt: skip
        apply(driver, c, c.extract(), database=DB, now=T0)
    return True


def _binding(driver, concept: str, source: str) -> dict:
    """The open BOUND_TO from a concept to the asset for ``source``."""
    with driver.session(database=DB) as s:
        rec = s.run("""MATCH (c {uid: $c})-[r:BOUND_TO]->(a {uid: $a}) WHERE r.validTo IS NULL
                       RETURN r.cid AS cid, r.status AS status, r.assertedBy AS assertedBy""",
                    c=concept, a=_asset(source)).single()  # fmt: skip
    return rec.data()


def _count_rels(driver) -> int:
    with driver.session(database=DB) as s:
        return s.run("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"]


# --- The review queue ------------------------------------------------------------------


def test_review_queue_holds_the_inferred_bindings_by_domain(driver, synced):
    queue = cert.pending(driver, DB)
    assert {r["type"] for r in queue} == {"BOUND_TO"}
    assert {r["domain"] for r in queue} == {
        "portfolio_management", "trading_operations", "compliance"}  # fmt: skip
    assert len(queue) == sum(1 for c in OssieConnector().extract().crossings
                             if c.type == "BOUND_TO")  # fmt: skip
    # Everything a home system states as fact is certified by that system of record.
    with driver.session(database=DB) as s:
        others = s.run("""MATCH ()-[r]->() WHERE r.status = 'certified'
                          RETURN collect(DISTINCT r.certifiedBy) AS by""").single()["by"]
    assert all(b.startswith("system:connector:") for b in others)


# --- Certify ---------------------------------------------------------------------------


def test_a_non_steward_is_refused_and_nothing_changes(driver, synced):
    b = _binding(driver, POSITION, "virtual.investment.positions")
    before = _count_rels(driver)
    with pytest.raises(cert.NotAuthorized) as refused:
        cert.certify(driver, DB, b["cid"], by="u_pm_jordan", reason="looks fine", now=T[1])
    assert refused.value.decision.allowed is False
    assert refused.value.decision.object == "domain:portfolio_management"
    assert _count_rels(driver) == before
    assert _binding(driver, POSITION, "virtual.investment.positions")["status"] == "candidate"


def test_a_steward_certifies_and_history_answers_for_any_moment(driver, synced):
    b = _binding(driver, POSITION, "virtual.investment.positions")
    out = cert.certify(driver, DB, b["cid"], by="u_an_sam",
                       reason="Governed view matching the definition", now=T[1])  # fmt: skip
    assert out.status == "certified" and out.supersedes == b["cid"]
    assert out.decision.ref == "openfga:user:u_an_sam#steward@domain:portfolio_management=allow"

    chain = history.versions(driver, DB, out.cid)
    assert [(v["status"], v["validTo"] is None) for v in chain] == [
        ("candidate", False), ("certified", True)]  # fmt: skip
    assert chain[1]["supersedes"] == chain[0]["cid"]
    assert chain[1]["certifiedBy"] == "user:u_an_sam"

    def status_at(t):
        rows = history.as_of(driver, DB, POSITION, t, "BOUND_TO")
        return next(r["status"] for r in rows if r["toUid"].endswith("investment.positions,DEV)"))

    assert status_at(T0 + timedelta(minutes=30)) == "candidate"
    assert status_at(T[1] + timedelta(minutes=1)) == "certified"
    assert history.certified_bindings(driver, DB, T0 + timedelta(minutes=30), "position") == []
    certified = history.certified_bindings(driver, DB, T[1] + timedelta(minutes=1), "position")
    assert [(r["asset"], r["route"]) for r in certified] == [
        ("virtual.investment.positions", "virtual_view")]  # fmt: skip


def test_certified_path_runs_from_concept_to_the_virtual_view(driver, synced):
    with driver.session(database=DB) as s:
        rec = s.run("""
            MATCH p = (c:Concept {uid: $c})-[b:BOUND_TO {status: 'certified'}]->(v:VirtualView)
            WHERE b.validFrom <= $at AND (b.validTo IS NULL OR b.validTo > $at)
            RETURN p""", c=POSITION, at=T[1] + timedelta(minutes=1)).single()  # fmt: skip
    path = rec["p"]
    assert [type(r).__name__ for r in path.relationships] == ["BOUND_TO"]
    assert path.end_node["qualifiedName"] == "virtual.investment.positions"


def test_resync_leaves_a_certification_alone(driver, synced, semantic_dir):
    before = _count_rels(driver)
    c = OssieConnector(semantic_dir)
    report = apply(driver, c, c.extract(), database=DB, now=T[2])
    assert (report.crossings_opened, report.crossings_ended) == (0, 0)
    assert _count_rels(driver) == before
    assert _binding(driver, POSITION, "virtual.investment.positions")["status"] == "certified"


def test_a_source_change_supersedes_the_certification(driver, synced, semantic_dir):
    trade = "ossie:trading_operations/trade"
    b = _binding(driver, trade, "ops.trading.trade")
    cert.certify(driver, DB, b["cid"], by="u_ops_casey", reason="System of record", now=T[3])

    # The model changes the binding: the two alternate sources swap places.
    path = semantic_dir / "trading_operations.ossie.yaml"
    model = yaml.safe_load(path.read_text())
    ds = next(d for d in model["datasets"] if d["name"] == "trade")
    ext = ds["nonportable_extensions"][0]["data"]
    ext["alternate_sources"] = list(reversed(ext["alternate_sources"]))
    path.write_text(yaml.safe_dump(model, sort_keys=False))
    c = OssieConnector(semantic_dir)
    apply(driver, c, c.extract(), database=DB, now=T[4])

    now = _binding(driver, trade, "ops.trading.trade")
    assert now["status"] == "candidate"  # people must look again
    chain = history.versions(driver, DB, now["cid"])
    assert [v["status"] for v in chain] == ["candidate", "certified", "candidate"]
    assert chain[2]["supersedes"] == chain[1]["cid"]
    events = history.changes(driver, DB, T[4], T[4] + timedelta(seconds=1))
    assert any(e["event"] == "changed" and e["fromUid"] == trade for e in events)


# --- Deprecate -------------------------------------------------------------------------


def test_deprecation_sticks_and_cannot_be_certified(driver, synced, semantic_dir):
    b = _binding(driver, "ossie:compliance/compliance_check", "lakehouse.archive.compliance_checks")
    out = cert.deprecate(driver, DB, b["cid"], by="u_cmp_dana",
                         reason="Archive is not a live source for checks", now=T[5])  # fmt: skip
    assert out.status == "deprecated"
    c = OssieConnector(semantic_dir)
    apply(driver, c, c.extract(), database=DB, now=T[6])
    current = _binding(driver, "ossie:compliance/compliance_check",
                       "lakehouse.archive.compliance_checks")  # fmt: skip
    assert current["status"] == "deprecated"
    with pytest.raises(cert.CertificationError, match="cannot move deprecated"):
        cert.certify(driver, DB, current["cid"], by="u_cmp_dana", reason="changed my mind",
                     now=T[6])  # fmt: skip
    assert history.certified_bindings(driver, DB, T[6], "compliance_check") == []


# --- Propose ---------------------------------------------------------------------------


def test_a_person_proposes_and_another_certifies(driver, synced, semantic_dir):
    target = _asset("lakehouse.warehouse.nav_daily")
    out = cert.propose(driver, DB, rel_type="BOUND_TO",
                       from_uid="ossie:portfolio_management/portfolio", to_uid=target,
                       by="u_an_sam", props={"route": "direct", "mode": "materialized",
                                             "rationale": "Daily NAV history"},
                       now=T[7])  # fmt: skip
    assert out.status == "candidate" and out.domain == "portfolio_management"
    with pytest.raises(cert.CertificationError, match="separation of duties"):
        cert.certify(driver, DB, out.cid, by="u_an_sam", reason="mine", now=T[7])
    with pytest.raises(cert.CertificationError, match="already have an open crossing"):
        cert.propose(driver, DB, rel_type="BOUND_TO",
                     from_uid="ossie:portfolio_management/portfolio", to_uid=target,
                     by="u_an_sam", now=T[7])  # fmt: skip
    done = cert.certify(driver, DB, out.cid, by="u_pm_priya", reason="Agreed", now=T[8])
    assert done.status == "certified"

    # A person's crossing is not the connector's: a re-sync never ends it.
    c = OssieConnector(semantic_dir)
    apply(driver, c, c.extract(), database=DB, now=T[9])
    names = {r["asset"] for r in history.certified_bindings(driver, DB, T[9], "portfolio")}
    assert "lakehouse.warehouse.nav_daily" in names


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"rel_type": "KNOWS"}, "unknown crossing type"),
    ({"by": "nobody"}, "unknown user"),
    ({"to_uid": "datahub:nope"}, "no node"),
    ({"props": {"status": "certified"}}, "reserved properties"),
])  # fmt: skip
def test_bad_proposals_are_refused(driver, synced, kwargs, message):
    base = {"rel_type": "BOUND_TO", "from_uid": "ossie:portfolio_management/portfolio",
            "to_uid": _asset("lakehouse.warehouse.portfolio_risk"), "by": "u_an_sam"}  # fmt: skip
    with pytest.raises((cert.CertificationError, ValueError), match=message):
        cert.propose(driver, DB, **(base | kwargs))


def test_a_reason_is_required_and_past_versions_are_read_only(driver, synced):
    b = _binding(driver, "ossie:trading_operations/custodian", "ops.reference.custodian")
    with pytest.raises(cert.CertificationError, match="reason"):
        cert.certify(driver, DB, b["cid"], by="u_ops_casey", reason=" ", now=T[9])
    current = _binding(driver, POSITION, "virtual.investment.positions")
    old = history.versions(driver, DB, current["cid"])[0]
    with pytest.raises(cert.CertificationError, match="past version"):
        cert.deprecate(driver, DB, old["cid"], by="u_an_sam", reason="x", now=T[9])


# --- The change log ----------------------------------------------------------------------


def test_change_log_tells_the_whole_story(driver, synced):
    events = history.changes(driver, DB, T[1], T[9])
    seen = {(e["event"], e["by"]) for e in events}
    assert ("certified", "user:u_an_sam") in seen
    assert ("certified", "user:u_ops_casey") in seen
    assert ("deprecated", "user:u_cmp_dana") in seen
    assert ("opened", "user:u_an_sam") in seen  # the proposal
    assert ("certified", "user:u_pm_priya") in seen
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
