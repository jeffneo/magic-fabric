"""Sync connectors (home system -> mirror nodes) and the Ossie converter.

uv run python -m connectors sync [--only opa,openfga,datahub,ossie,scenario]
uv run python -m connectors export-ossie --out DIR     # graph -> Ossie YAML
uv run python -m connectors glossary [--out FILE]      # Ossie -> DataHub glossary
uv run python -m connectors watch-datahub [--seconds N]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from graph.driver import NEO4J_DATABASE, driver
from graph.sync import apply, apply_schema

from . import datahub_events, ossie
from .a2a import A2AConnector
from .datahub import DataHubConnector
from .mcp_tools import McpToolsConnector
from .opa import OpaConnector
from .openfga import OpenFgaConnector
from .ossie import OssieConnector
from .otel import OtelConnector
from .scenario import ScenarioConnector
from .workflows import WorkflowsConnector

REPO_ROOT = Path(__file__).resolve().parents[2]
GLOSSARY_FILE = REPO_ROOT / "compose" / "datahub" / "glossary" / "seam-glossary.yml"

# Order matters: later connectors reference identities earlier ones create.
#   datahub  -> data classes (opa)
#   ossie    -> assets (datahub)
#   openfga  -> domains (ossie)
#   a2a      -> agent principals (openfga)
#   mcp      -> concepts, metrics (ossie), scopes (openfga)
#   workflows -> tools (mcp), agents (a2a)
#   otel     -> plans (the planner's records), tools (mcp)
#   scenario -> sources (datahub), metrics (ossie), tenants (openfga), data classes (opa)
CONNECTORS = {
    "opa": OpaConnector,
    "datahub": DataHubConnector,
    "ossie": OssieConnector,
    "openfga": OpenFgaConnector,
    "a2a": A2AConnector,
    "mcp": McpToolsConnector,
    "workflows": WorkflowsConnector,
    "otel": OtelConnector,
    "scenario": ScenarioConnector,
}


def sync(only: list[str], database: str) -> int:
    unresolved = 0
    with driver() as d:
        apply_schema(d, database=database)
        for name in only:
            connector = CONNECTORS[name]()
            report = apply(d, connector, connector.extract(), database=database)
            print(report)
            for rel, frm, to in report.unresolved:
                print(f"    unresolved {rel}: {frm} -> {to}")
            unresolved += len(report.unresolved)
    return unresolved


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--database", default=NEO4J_DATABASE)
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sync")
    s.add_argument("--only", default=",".join(CONNECTORS))
    e = sub.add_parser("export-ossie")
    e.add_argument("--out", type=Path, required=True)
    g = sub.add_parser("glossary")
    g.add_argument("--out", type=Path, default=GLOSSARY_FILE)
    w = sub.add_parser("watch-datahub")
    w.add_argument("--seconds", type=float)
    w.add_argument("--from-beginning", action="store_true")
    args = ap.parse_args()

    if args.command == "sync":
        names = [n.strip() for n in args.only.split(",") if n.strip()]
        bad = set(names) - set(CONNECTORS)
        if bad:
            ap.error(f"unknown connectors: {sorted(bad)}")
        sync([n for n in CONNECTORS if n in names], args.database)
    elif args.command == "export-ossie":
        with driver() as d:
            models = ossie.export_models(ossie.read_graph_view(d, args.database))
        for p in ossie.write_models(models, args.out):
            print(f"wrote {p}")
    elif args.command == "glossary":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(yaml.safe_dump(ossie.glossary(ossie.load_models()), sort_keys=False))
        print(f"wrote {args.out}")
    elif args.command == "watch-datahub":
        with driver() as d:
            n = datahub_events.watch(datahub_events.mirror_batch(d, args.database),
                                     seconds=args.seconds,
                                     from_beginning=args.from_beginning)  # fmt: skip
        print(f"handled {n} dataset change(s)")


if __name__ == "__main__":
    main()
