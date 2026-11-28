"""Apache Ossie semantic models <-> Domain / Concept / Metric / Dimension mirror nodes.

The Ossie YAML files are the home system. Inward (``extract``), each model becomes a
Domain, each dataset a Concept, each dimension field a Dimension and each metric a
Metric, with the crossings between them; each dataset source (and each alternate
listed in the ``seam_graph`` extension) becomes a candidate BOUND_TO to the catalog
asset that serves it. Outward (``export_models``), the same structure is rebuilt from
the graph, so graph changes (a new metric, a certified binding) export back to valid
Ossie YAML.

Nodes stay thin: what the graph reasons over (names, structure, expressions, bindings)
is modelled; the rest of each Ossie object rides along in an opaque ``definition``
property so the round trip is lossless.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import yaml

from .base import Snapshot

HOME = "ossie"
VENDOR = "seam_graph"
SPEC_VERSION = "0.3.0.dev0"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = REPO_ROOT / "scenarios" / "investment_ops" / "semantic"
SCHEMA_FILE = REPO_ROOT / "scenarios" / "schemas" / "ossie" / "ossie-schema.json"
ASSERTED_BY = "connector:ossie"


# --- Identities ----------------------------------------------------------------------


def domain_uid(model: str) -> str:
    return f"{HOME}:{model}"


def concept_uid(model: str, dataset: str) -> str:
    return f"{HOME}:{model}/{dataset}"


def dimension_uid(model: str, dataset: str, field: str) -> str:
    return f"{HOME}:{model}/{dataset}#{field}"


def metric_uid(model: str, metric: str, dataset: str | None = None) -> str:
    return f"{HOME}:{model}/{dataset}.{metric}" if dataset else f"{HOME}:{model}/{metric}"


def asset_uid_for_source(source: str) -> str:
    """Ossie sources are Trino names (catalog.schema.table); DataHub keys them so."""
    return f"datahub:urn:li:dataset:(urn:li:dataPlatform:trino,{source},DEV)"


# --- Binding defaults by tier -----------------------------------------------------------

# How each tier is served, as a candidate for people to certify (CLAUDE.md idea 9).
TIERS: list[tuple[str, dict]] = [
    ("virtual.", {"route": "virtual_view", "mode": "virtual", "authority": "governed_view",
                  "freshness": "live", "latencyClass": "interactive",
                  "rationale": "Logical view in the virtualization layer: federated at "
                               "query time and authorized per caller by OPA."}),
    ("ops.", {"route": "direct", "mode": "virtual", "authority": "system_of_record",
              "freshness": "realtime", "latencyClass": "low",
              "rationale": "Hot store, read live; row-level security enforced at the "
                           "source."}),
    ("lakehouse.warehouse.", {"route": "direct", "mode": "materialized",
                              "authority": "derived", "freshness": "daily",
                              "latencyClass": "interactive",
                              "rationale": "Precomputed analytics materialized in the "
                                           "Iceberg warehouse."}),
    ("lakehouse.archive.", {"route": "direct", "mode": "materialized",
                            "authority": "archive", "freshness": "historical",
                            "latencyClass": "batch",
                            "rationale": "Cold history behind the ops boundary, in the "
                                         "Iceberg archive."}),
]  # fmt: skip


def binding_profile(source: str) -> dict:
    for prefix, profile in TIERS:
        if source.startswith(prefix):
            return dict(profile)
    return {"route": "direct", "mode": "virtual", "authority": "unknown",
            "freshness": "unknown", "latencyClass": "unknown",
            "rationale": "No tier rule matched this source."}  # fmt: skip


# --- Expression references ---------------------------------------------------------------

_STRING = re.compile(r"'(?:[^']|'')*'")
_AGG = re.compile(r"\bAGG\s*\(\s*([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*\)", re.I)
_QUALIFIED = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\b")


def metric_references(sql: str, datasets: set[str]) -> tuple[set[str], set[tuple[str, str]]]:
    """Datasets and dataset metrics a model-scoped metric expression refers to.

    Returns (datasets referenced through dataset.field, (dataset, metric) pairs
    referenced through AGG(dataset.metric)).
    """
    text = _STRING.sub("''", sql)
    metrics = {(d, m) for d, m in _AGG.findall(text) if d in datasets}
    without_agg = _AGG.sub("", text)
    fields = {d for d, _ in _QUALIFIED.findall(without_agg) if d in datasets}
    return fields, metrics


# --- Extensions ----------------------------------------------------------------------


def _split_extensions(obj: dict) -> tuple[dict, list]:
    """(our seam_graph data, the other vendors' extensions, kept verbatim)."""
    ours, others = {}, []
    for ext in obj.get("nonportable_extensions", []) or []:
        if ext.get("vendor_name") == VENDOR:
            ours = ext.get("data", {})
        else:
            others.append(ext)
    return ours, others


def _without(obj: dict, *keys: str) -> dict:
    return {k: v for k, v in obj.items() if k not in keys}


def _dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True)


# --- Inward: YAML -> Snapshot ----------------------------------------------------


def load_models(directory: Path = DEFAULT_DIR) -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted(directory.glob("*.ossie.yaml"))]


def models_to_snapshot(models: list[dict]) -> Snapshot:
    snap = Snapshot()
    for mi, model in enumerate(models):
        m = model["name"]
        _, model_ext = _split_extensions(model)
        snap.node("Domain", domain_uid(m), HOME, m, {
            "name": m, "description": model.get("description", ""), "ordinal": mi,
            "definition": _dumps(_without(model, "name", "description", "datasets",
                                          "relationships", "metrics",
                                          "nonportable_extensions")
                                 | ({"nonportable_extensions": model_ext}
                                    if model_ext else {})),
        })  # fmt: skip
        dataset_names = {d["name"] for d in model["datasets"]}

        for di, ds in enumerate(model["datasets"]):
            d = ds["name"]
            ours, others = _split_extensions(ds)
            fields = ds.get("fields", []) or []
            plain = {f["name"]: f for f in fields if "dimension" not in f}
            definition = _without(ds, "name", "description", "source", "fields", "metrics",
                                  "nonportable_extensions") | {
                "fieldOrder": [f["name"] for f in fields],
                "plainFields": plain,
            }  # fmt: skip
            if "fields" in ds:
                definition["hasFields"] = True
            if others:
                definition["nonportable_extensions"] = others
            if {k: v for k, v in ours.items() if k != "alternate_sources"}:
                definition["seamGraph"] = {k: v for k, v in ours.items()
                                           if k != "alternate_sources"}  # fmt: skip
            snap.node("Concept", concept_uid(m, d), HOME, f"{m}/{d}", {
                "name": d, "description": ds.get("description", ""), "ordinal": di,
                "definition": _dumps(definition),
            })  # fmt: skip
            snap.cross("IN_DOMAIN", "Concept", concept_uid(m, d), "Domain", domain_uid(m))

            for fi, f in enumerate(fields):
                if "dimension" not in f:
                    continue
                snap.node("Dimension", dimension_uid(m, d, f["name"]), HOME,
                          f"{m}/{d}#{f['name']}", {
                              "name": f["name"], "description": f.get("description", ""),
                              "isTime": bool((f.get("dimension") or {}).get("is_time")),
                              "datatype": f.get("datatype", ""), "ordinal": fi,
                              "definition": _dumps(f),
                          })  # fmt: skip
                snap.cross("HAS_DIMENSION", "Concept", concept_uid(m, d), "Dimension",
                           dimension_uid(m, d, f["name"]))  # fmt: skip

            for xi, met in enumerate(ds.get("metrics", []) or []):
                uid = metric_uid(m, met["name"], d)
                snap.node("Metric", uid, HOME, f"{m}/{d}.{met['name']}", {
                    "name": met["name"], "description": met.get("description", ""),
                    "expression": met["expression"].get("sql", ""), "scope": "dataset",
                    "ordinal": xi, "definition": _dumps(met),
                })  # fmt: skip
                snap.cross("DEFINED_ON", "Metric", uid, "Concept", concept_uid(m, d))
                snap.cross("DERIVED_FROM", "Metric", uid, "Concept", concept_uid(m, d))

            sources = [ds["source"]] + list(ours.get("alternate_sources", []))
            for si, source in enumerate(sources):
                snap.cross(
                    "BOUND_TO", "Concept", concept_uid(m, d), "Asset",
                    asset_uid_for_source(source),
                    {"source": source, "role": "primary" if si == 0 else "alternate",
                     "ordinal": si} | binding_profile(source),
                    status="candidate", method="inferred",
                )  # fmt: skip

        for ri, rel in enumerate(model.get("relationships", []) or []):
            snap.cross(
                "RELATES_TO", "Concept", concept_uid(m, rel["from"]), "Concept",
                concept_uid(m, rel["to"]),
                {"name": rel["name"], "fromColumns": rel["from_columns"],
                 "toColumns": rel["to_columns"], "ordinal": ri,
                 "definition": _dumps(_without(rel, "name", "from", "to", "from_columns",
                                               "to_columns"))},
                key=rel["name"],
            )  # fmt: skip

        for xi, met in enumerate(model.get("metrics", []) or []):
            uid = metric_uid(m, met["name"])
            snap.node("Metric", uid, HOME, f"{m}/{met['name']}", {
                "name": met["name"], "description": met.get("description", ""),
                "expression": met["expression"].get("sql", ""), "scope": "model",
                "ordinal": xi, "definition": _dumps(met),
            })  # fmt: skip
            snap.cross("IN_DOMAIN", "Metric", uid, "Domain", domain_uid(m))
            datasets_used, metrics_used = metric_references(
                met["expression"].get("sql", ""), dataset_names
            )
            for d in sorted(datasets_used):
                snap.cross("DERIVED_FROM", "Metric", uid, "Concept", concept_uid(m, d))
            for d, dm in sorted(metrics_used):
                snap.cross("DERIVED_FROM", "Metric", uid, "Metric", metric_uid(m, dm, d))
    return snap


# --- Outward: graph structure -> YAML ----------------------------------------------


@dataclass
class GraphView:
    """The slice of the graph export needs: Ossie nodes and currently valid crossings."""

    nodes: dict[str, dict]  # uid -> {"label": ..., **props}
    rels: list[dict]  # {"type", "from", "to", **props}; BOUND_TO also has assetName


def snapshot_view(snap: Snapshot) -> GraphView:
    """The view a freshly synced graph would give (for tests without Neo4j)."""
    nodes = {n.uid: {"label": n.label, **n.props} for n in snap.nodes}
    rels = [{"type": c.type, "from": c.from_uid, "to": c.to_uid, "status": c.status,
             **c.props} for c in snap.crossings]  # fmt: skip
    return GraphView(nodes, rels)


def _binding_rank(rel: dict) -> tuple:
    status_rank = {"certified": 0, "candidate": 1}.get(rel.get("status"), 2)
    role_rank = 0 if rel.get("role") == "primary" else 1
    return (status_rank, role_rank, rel.get("ordinal", 99))


def export_models(view: GraphView) -> list[dict]:
    by_type: dict[str, list[dict]] = {}
    for r in view.rels:
        by_type.setdefault(r["type"], []).append(r)

    def rels(rel_type: str, *, to: str | None = None, frm: str | None = None) -> list[dict]:
        return [r for r in by_type.get(rel_type, [])
                if (to is None or r["to"] == to) and (frm is None or r["from"] == frm)]  # fmt: skip

    def node(uid: str) -> dict:
        return view.nodes[uid]

    domains = sorted((u for u, n in view.nodes.items() if n["label"] == "Domain"),
                     key=lambda u: node(u).get("ordinal", 0))  # fmt: skip
    out = []
    for du in domains:
        dn = node(du)
        model = {"version": SPEC_VERSION, "name": dn["name"]}
        if dn.get("description"):
            model["description"] = dn["description"]
        extra = json.loads(dn.get("definition") or "{}")
        extra.pop("version", None)
        model_ext = extra.pop("nonportable_extensions", None)
        model |= extra

        concept_uids = sorted(
            (r["from"] for r in rels("IN_DOMAIN", to=du) if node(r["from"])["label"] == "Concept"),
            key=lambda u: node(u).get("ordinal", 0),
        )
        datasets = []
        for cu in concept_uids:
            cn = node(cu)
            cdef = json.loads(cn.get("definition") or "{}")
            bindings = sorted(rels("BOUND_TO", frm=cu), key=_binding_rank)
            names = [b.get("source") or b.get("assetName") for b in bindings]
            ds = {"name": cn["name"]}
            if cn.get("description"):
                ds["description"] = cn["description"]
            ds["source"] = names[0] if names else cdef.get("source", "")
            for key in ("primary_key", "unique_keys", "ai_context"):
                if key in cdef:
                    ds[key] = cdef[key]

            dims = {node(r["to"])["name"]: json.loads(node(r["to"])["definition"])
                    for r in rels("HAS_DIMENSION", frm=cu)}  # fmt: skip
            plain = cdef.get("plainFields", {})
            order = list(cdef.get("fieldOrder", []))
            order += sorted(n for n in dims if n not in order)  # dimensions added in the graph
            fields = [dims.get(n) or plain.get(n) for n in order]
            fields = [f for f in fields if f]
            if fields or cdef.get("hasFields"):
                ds["fields"] = fields

            metric_uids = sorted((r["from"] for r in rels("DEFINED_ON", to=cu)),
                                 key=lambda u: node(u).get("ordinal", 0))  # fmt: skip
            if metric_uids:
                ds["metrics"] = [_metric_out(node(u)) for u in metric_uids]

            seam = dict(cdef.get("seamGraph", {}))
            if len(names) > 1:
                seam["alternate_sources"] = names[1:]
            exts = list(cdef.get("nonportable_extensions", []))
            if seam:
                exts.append({"vendor_name": VENDOR, "data": seam})
            if exts:
                ds["nonportable_extensions"] = exts
            datasets.append(ds)
        model["datasets"] = datasets

        by_uid = {cu: node(cu)["name"] for cu in concept_uids}
        relationships = sorted(
            (r for r in by_type.get("RELATES_TO", []) if r["from"] in by_uid),
            key=lambda r: r.get("ordinal", 0),
        )
        if relationships:
            model["relationships"] = [
                {"name": r["name"], "from": by_uid[r["from"]], "to": by_uid[r["to"]],
                 "from_columns": list(r["fromColumns"]), "to_columns": list(r["toColumns"])}
                | json.loads(r.get("definition") or "{}")
                for r in relationships
            ]  # fmt: skip

        model_metrics = sorted(
            (r["from"] for r in rels("IN_DOMAIN", to=du) if node(r["from"])["label"] == "Metric"),
            key=lambda u: node(u).get("ordinal", 0),
        )
        if model_metrics:
            model["metrics"] = [_metric_out(node(u)) for u in model_metrics]
        if model_ext:
            model["nonportable_extensions"] = model_ext
        out.append(model)
    return out


def _metric_out(n: dict) -> dict:
    """A metric from its node; a metric created in the graph has only name/expression."""
    met = json.loads(n.get("definition") or "{}")
    met["name"] = n["name"]
    met.setdefault("expression", {})["sql"] = n.get("expression") or met["expression"].get("sql")
    if n.get("description"):
        met["description"] = n["description"]
    order = ["name", "description", "expression", "datatype", "ai_context",
             "nonportable_extensions"]  # fmt: skip
    return {k: met[k] for k in order if k in met} | {k: v for k, v in met.items()
                                                       if k not in order}  # fmt: skip


def validate(model: dict) -> list[str]:
    schema = json.loads(SCHEMA_FILE.read_text())
    v = jsonschema.Draft202012Validator(schema)
    return [f"{'/'.join(map(str, e.path))}: {e.message}" for e in v.iter_errors(model)]


def write_models(models: list[dict], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for model in models:
        errors = validate(model)
        if errors:
            raise ValueError(f"exported model {model['name']} is not valid Ossie: {errors[:3]}")
        p = out_dir / f"{model['name']}.ossie.yaml"
        p.write_text(yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100))
        paths.append(p)
    return paths


# --- Connector ----------------------------------------------------------------------


class OssieConnector:
    name = "ossie"
    home_system = HOME
    owned_labels = ("Domain", "Concept", "Dimension", "Metric")
    owned_crossings = ("IN_DOMAIN", "HAS_DIMENSION", "DEFINED_ON", "DERIVED_FROM",
                       "RELATES_TO", "BOUND_TO")  # fmt: skip

    def __init__(self, directory: Path = DEFAULT_DIR):
        self.directory = directory

    def extract(self) -> Snapshot:
        return models_to_snapshot(load_models(self.directory))


def read_graph_view(driver, database: str) -> GraphView:
    """The Ossie slice of the live graph, for export."""
    from graph import queries

    with driver.session(database=database) as s:
        nodes = {r["uid"]: {"label": r["label"], **r["props"]}
                 for r in s.run(queries.load("ossie_export_nodes"))}  # fmt: skip
        rels = []
        for r in s.run(queries.load("ossie_export_rels")):
            row = {"type": r["type"], "from": r["from"], "to": r["to"], **r["props"]}
            if r["assetName"]:
                row["assetName"] = r["assetName"]
            if row["to"] in nodes or row["type"] == "BOUND_TO":
                rels.append(row)
    return GraphView(nodes, rels)


# --- Catalog import: Ossie -> DataHub business glossary ----------------------------------


def glossary(models: list[dict]) -> dict:
    """A DataHub business-glossary document: a node per domain, a term per concept and
    metric. DataHub's `datahub-business-glossary` source ingests it."""
    nodes = []
    for model in models:
        m = model["name"]
        terms = []
        for ds in model["datasets"]:
            terms.append({
                "name": ds["name"], "description": ds.get("description") or ds["name"],
                "term_source": "INTERNAL", "source_ref": "Apache Ossie",
                "custom_properties": {"kind": "concept", "ossie_uid": concept_uid(m, ds["name"]),
                                      "source": ds["source"]},
            })  # fmt: skip
            for met in ds.get("metrics", []) or []:
                terms.append(_metric_term(m, met, ds["name"]))
        for met in model.get("metrics", []) or []:
            terms.append(_metric_term(m, met))
        nodes.append({"name": m, "description": model.get("description") or m, "terms": terms})
    return {"version": "1", "source": "SeamGraph", "owners": {"users": ["datahub"]},
            "nodes": nodes}  # fmt: skip


def _metric_term(model: str, met: dict, dataset: str | None = None) -> dict:
    name = f"{dataset}.{met['name']}" if dataset else met["name"]
    uid = metric_uid(model, met["name"], dataset)
    return {
        "name": name, "description": met.get("description") or name,
        "term_source": "INTERNAL", "source_ref": "Apache Ossie",
        "custom_properties": {"kind": "metric", "ossie_uid": uid,
                              "expression": met["expression"].get("sql", "")},
    }  # fmt: skip
