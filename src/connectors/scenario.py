"""Declarations in scenario YAML -> physical estate and distribution.

Two things no other home system holds, so the scenario declares them:

  physical estate : (:Source)-[:LOCATED_IN]->(:Jurisdiction), for each platform
                    DataHub knows about
  distribution    : (:Share)-[:EXPOSES]->(:Asset|Metric), (:Share)-[:TO]->(:Tenant),
                    (:Tenant)-[:CONTRACT_ALLOWS {aggregateOnly, anonymizedOnly}]->(:DataClass)

Sources, assets, metrics, tenants and data classes belong to other connectors; this
one only references them by their deterministic identities.
"""

from __future__ import annotations

from pathlib import Path

from seed.scenario import DEFAULT_SCENARIO_DIR, load_scenario

from . import datahub, opa, openfga, ossie
from .base import Snapshot

HOME = "scenario"


def scenario_to_snapshot(sc: dict) -> Snapshot:
    snap = Snapshot()
    for j in sc.get("jurisdictions", []):
        snap.node("Jurisdiction", f"{HOME}:jurisdiction/{j['id']}", HOME,
                  f"jurisdiction/{j['id']}", {"code": j["id"], "name": j["name"]})  # fmt: skip
    for s in sc.get("sources", []):
        where = f"{HOME}:jurisdiction/{s['jurisdiction']}"
        snap.cross("LOCATED_IN", "Source", datahub.source_uid(s["platform"]), "Jurisdiction",
                   where, {"sourceName": s["name"]})  # fmt: skip

    for sh in sc.get("shares", []):
        uid = f"{HOME}:share/{sh['id']}"
        snap.node("Share", uid, HOME, f"share/{sh['id']}", {"name": sh["id"]})
        snap.cross("TO", "Share", uid, "Principal", openfga.object_uid(f"tenant:{sh['to']}"))
        for name in sh.get("exposes", []):
            snap.cross("EXPOSES", "Share", uid, "Asset", ossie.asset_uid_for_source(name),
                       {"assetName": name})  # fmt: skip
        for ref in sh.get("exposes_metrics", []):
            model, metric = ref.split("/", 1)
            snap.cross("EXPOSES", "Share", uid, "Metric", ossie.metric_uid(model, metric),
                       {"metricName": ref})  # fmt: skip
    for c in sc.get("contracts", []):
        snap.cross(
            "CONTRACT_ALLOWS",
            "Principal",
            openfga.object_uid(f"tenant:{c['tenant']}"),
            "DataClass",
            opa.dataclass_uid(c["data_class"]),
            {"aggregateOnly": c["aggregate_only"], "anonymizedOnly": c["anonymized_only"]},
        )
    return snap


class ScenarioConnector:
    name = "scenario"
    home_system = HOME
    owned_labels = ("Jurisdiction", "Share")
    owned_crossings = ("LOCATED_IN", "TO", "EXPOSES", "CONTRACT_ALLOWS")

    def __init__(self, scenario_dir: Path = DEFAULT_SCENARIO_DIR):
        self.scenario_dir = scenario_dir

    def extract(self) -> Snapshot:
        return scenario_to_snapshot(load_scenario(self.scenario_dir))
