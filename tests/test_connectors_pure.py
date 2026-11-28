"""Connector extracts and the Ossie converter, without Neo4j or the stack."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from connectors import ossie
from connectors.base import Crossing, MirrorNode
from connectors.datahub import datasets_to_snapshot
from connectors.opa import parse_annotations, policies_to_snapshot
from connectors.openfga import model_and_tuples_to_snapshot
from connectors.scenario import scenario_to_snapshot
from seed.openfga import scenario_tuples
from seed.scenario import load_scenario


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, default=str)


# --- Ossie ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def models():
    return ossie.load_models()


def test_source_models_are_valid_ossie(models):
    assert {m["name"] for m in models} == {
        "portfolio_management", "trading_operations", "compliance"}  # fmt: skip
    for m in models:
        assert ossie.validate(m) == [], m["name"]


def test_round_trip_through_a_snapshot_is_lossless(models):
    exported = ossie.export_models(ossie.snapshot_view(ossie.models_to_snapshot(models)))
    assert [_canon(m) for m in exported] == [_canon(m) for m in models]
    for m in exported:
        assert ossie.validate(m) == []


def test_snapshot_shape(models):
    snap = ossie.models_to_snapshot(models)
    labels = Counter(n.label for n in snap.nodes)
    assert labels["Domain"] == 3
    assert labels["Concept"] == sum(len(m["datasets"]) for m in models)
    bound = [c for c in snap.crossings if c.type == "BOUND_TO"]
    assert all(c.status == "candidate" and c.method == "inferred" for c in bound)
    routes = {c.props["source"]: c.props["route"] for c in bound}
    assert routes["virtual.investment.positions"] == "virtual_view"
    assert routes["ops.deals.deal_pipeline"] == "direct"
    assert {c.props["mode"] for c in bound} <= {"virtual", "cached", "materialized"}


def test_metric_references():
    datasets = {"settlement", "position"}
    fields, metrics = ossie.metric_references(
        "AGG(settlement.failed_settlements) / AGG(settlement.settlement_count)", datasets
    )
    assert fields == set()
    assert metrics == {("settlement", "failed_settlements"), ("settlement", "settlement_count")}
    fields, metrics = ossie.metric_references(
        "SUM(CASE WHEN position.asset_class = 'eq.uity' THEN position.mv END)", datasets
    )
    assert fields == {"position"} and metrics == set()


def test_model_metric_derives_from_dataset_metric(models):
    snap = ossie.models_to_snapshot(models)
    derived = {(c.from_uid, c.to_uid) for c in snap.crossings if c.type == "DERIVED_FROM"}
    assert ("ossie:portfolio_management/invested_value",
            "ossie:portfolio_management/position.market_value") in derived  # fmt: skip


def test_glossary_has_a_term_per_concept_and_metric(models):
    g = ossie.glossary(models)
    terms = {t["name"] for node in g["nodes"] for t in node["terms"]}
    assert {"position", "position.market_value", "settlement_fail_ratio"} <= terms


# --- OPA --------------------------------------------------------------------------------

REGO = """# METADATA
# title: Demo
package demo.pkg

# METADATA
# title: Wall
# custom:
#   governs: [dc_mnpi]
deny_wall if {
\tinput.x
}

# METADATA
# title: Decision
# custom:
#   governs: [dc_mnpi, dc_reference]
default allow := false
"""


def test_opa_annotations_become_policyrefs_and_governs():
    package, pmeta, rules = parse_annotations(REGO)
    assert package == "demo.pkg" and pmeta["title"] == "Demo"
    assert [r for r, _ in rules] == ["deny_wall", "allow"]
    snap = policies_to_snapshot([{"id": "x.rego", "raw": REGO}],
                                [{"id": "dc_mnpi"}, {"id": "dc_reference"}])  # fmt: skip
    governs = {(c.from_uid, c.to_uid) for c in snap.crossings}
    assert ("opa:demo.pkg/deny_wall", "opa:dataclass/dc_mnpi") in governs
    assert len(governs) == 3


def test_opa_rejects_an_unknown_data_class():
    with pytest.raises(ValueError, match="unknown data class"):
        policies_to_snapshot([{"id": "x.rego", "raw": REGO}], [{"id": "dc_mnpi"}])


# --- OpenFGA -------------------------------------------------------------------------------


def test_openfga_tuples_mirror_as_scopes_ceilings_and_membership():
    sc = load_scenario()
    model = json.loads((ossie.REPO_ROOT / "scenarios/investment_ops/openfga/model.json")
                       .read_text())  # fmt: skip
    snap = model_and_tuples_to_snapshot(model, scenario_tuples(sc), "m1")
    rels = {(c.type, c.from_uid, c.to_uid) for c in snap.crossings}
    assert (
        "GRANTED",
        "openfga:user:u_pm_jordan",
        "openfga:scope/mandate:m_nw_global_equity",
    ) in rels
    assert ("HAS_CEILING", "openfga:agent:a_portfolio_analyst",
            "openfga:scope/business_line:bl_public") in rels  # fmt: skip
    assert ("MEMBER_OF", "openfga:tenant:t_aurora", "openfga:host:h_seam_platform") in rels
    # Agents never get a whole private-line scope in this scenario.
    assert not any(t == "HAS_CEILING" and to.endswith("bl_private") for t, _, to in rels)
    refs = {n.uid for n in snap.nodes if n.label == "PolicyRef"}
    assert "openfga:mandate#viewer" in refs


# --- DataHub --------------------------------------------------------------------------------

VIEW = "urn:li:dataset:(urn:li:dataPlatform:trino,virtual.investment.positions,DEV)"
TRINO_T = "urn:li:dataset:(urn:li:dataPlatform:trino,ops.trading.position,DEV)"
PG_T = "urn:li:dataset:(urn:li:dataPlatform:postgres,ops.trading.position,DEV)"


def _ds(urn, subtypes=("Table",), tags=(), siblings=(), up=(), fields=("a",)):
    return {
        "urn": urn, "name": urn.split(",")[1].split(".")[-1],
        "subTypes": {"typeNames": list(subtypes)},
        "status": {"removed": False}, "properties": {},
        "schemaMetadata": {"fields": [{"fieldPath": f, "nativeDataType": "VARCHAR",
                                       "type": "STRING"} for f in fields]},
        "globalTags": {"tags": [{"tag": {"urn": f"urn:li:tag:{t}", "name": t}} for t in tags]},
        "siblings": {"siblings": [{"urn": s} for s in siblings]},
        "up": {"relationships": [{"entity": {"urn": u, "type": "DATASET"}} for u in up]},
        "down": {"relationships": []},
    }  # fmt: skip


def test_datahub_mirror_types_lineage_siblings_and_classes():
    snap = datasets_to_snapshot([
        _ds(VIEW, subtypes=("View",), tags=("dc_holdings", "other"), up=(TRINO_T, PG_T)),
        _ds(TRINO_T, siblings=(PG_T,)),
        _ds(PG_T, tags=("dc_holdings",), siblings=(TRINO_T,)),
    ])  # fmt: skip
    by_uid = {n.uid: n for n in snap.nodes}
    assert by_uid[f"datahub:{VIEW}"].extra_labels == ("VirtualView",)
    assert by_uid[f"datahub:{PG_T}"].extra_labels == ("Dataset",)
    rels = Counter(c.type for c in snap.crossings)
    assert rels["VIRTUALIZED_BY"] == 2 and rels["SAME_AS"] == 1  # one direction per pair
    assert rels["CLASSIFIED_AS"] == 2  # only dc_* tags
    same = next(c for c in snap.crossings if c.type == "SAME_AS")
    assert same.from_uid == f"datahub:{TRINO_T}" and same.to_uid == f"datahub:{PG_T}"


# --- Scenario and the framework ------------------------------------------------------------


def test_scenario_declares_estate_and_distribution():
    snap = scenario_to_snapshot(load_scenario())
    rels = {(c.type, c.from_uid, c.to_uid): c.props for c in snap.crossings}
    terms = rels[("CONTRACT_ALLOWS", "openfga:tenant:t_aurora", "opa:dataclass/dc_holdings")]
    assert terms == {"aggregateOnly": True, "anonymizedOnly": True}
    assert ("LOCATED_IN", "datahub:source/iceberg", "scenario:jurisdiction/LU") in rels


def test_framework_rejects_unknown_vocabulary():
    with pytest.raises(ValueError):
        MirrorNode("NotALabel", "x:1", "x", "1")
    with pytest.raises(ValueError):
        MirrorNode("VirtualView", "x:1", "x", "1")  # subtypes ride on Asset
    with pytest.raises(ValueError):
        Crossing("KNOWS", "Concept", "a", "Concept", "b")


def test_versions_are_content_hashes():
    a = MirrorNode("Concept", "x:1", "x", "1", {"name": "n"})
    b = MirrorNode("Concept", "x:1", "x", "1", {"name": "n"})
    c = MirrorNode("Concept", "x:1", "x", "1", {"name": "m"})
    assert a.version == b.version != c.version
