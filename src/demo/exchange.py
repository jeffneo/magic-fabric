"""Semantic exchange: export the graph's semantic model to Apache Ossie YAML, re-import
it, and diff.

  1. export     graph -> Ossie YAML files (validated against the vendored schema)
  2. re-import  YAML -> snapshot -> the graph view a fresh sync would give -> export again
  3. diff       round trip (must be empty), and the export against the source YAML in
                scenarios/ (what governance in the graph has added: certified bindings,
                new metrics)

Re-import is the Ossie connector's own pure path, so nothing is written to the graph.
"""

from __future__ import annotations

import difflib
import tempfile
from pathlib import Path

import yaml

from connectors import ossie


def _canonical(models: list[dict]) -> dict[str, str]:
    return {m["name"]: yaml.safe_dump(m, sort_keys=True, width=100) for m in models}


def diff(before: list[dict], after: list[dict], a: str = "before", b: str = "after") -> str:
    left, right = _canonical(before), _canonical(after)
    out = []
    for name in sorted(set(left) | set(right)):
        out += difflib.unified_diff(
            left.get(name, "").splitlines(keepends=True),
            right.get(name, "").splitlines(keepends=True),
            fromfile=f"{a}/{name}.ossie.yaml", tofile=f"{b}/{name}.ossie.yaml")  # fmt: skip
    return "".join(out)


def run(out_dir: Path | None = None, *, driver=None, database: str | None = None) -> dict:
    from graph.driver import NEO4J_DATABASE
    from graph.driver import driver as make_driver

    own = driver is None
    d = driver or make_driver()
    try:
        exported = ossie.export_models(ossie.read_graph_view(d, database or NEO4J_DATABASE))
    finally:
        if own:
            d.close()
    target = out_dir or Path(tempfile.mkdtemp(prefix="ossie-export-"))
    files = ossie.write_models(exported, target)  # raises if any file is not valid Ossie
    reimported = ossie.export_models(
        ossie.snapshot_view(ossie.models_to_snapshot(ossie.load_models(target)))
    )
    round_trip = diff(exported, reimported, "export", "reimport")
    against_source = diff(ossie.load_models(ossie.DEFAULT_DIR), exported, "scenario", "graph")
    return {
        "dir": str(target), "files": [p.name for p in files],
        "specVersion": ossie.SPEC_VERSION, "valid": True,
        "models": len(exported),
        "datasets": sum(len(m.get("datasets", [])) for m in exported),
        "metrics": sum(len(m.get("metrics", [])) for m in exported)
                   + sum(len(ds.get("metrics", []) or []) for m in exported
                         for ds in m.get("datasets", [])),
        "roundTripIdentical": not round_trip, "roundTripDiff": round_trip,
        "sourceDiff": against_source,
    }  # fmt: skip
