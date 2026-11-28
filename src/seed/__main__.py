"""Seed the synthetic estate: ``uv run python -m seed [--only ops,iceberg,virtual,openfga,opa]``.

- ops     : Postgres, current state + RLS entitlements (DDL and COPY as the superuser)
- iceberg : Iceberg `warehouse` and `archive` namespaces (DDL through Trino as the
            seed service principal, data appended with pyiceberg through Polaris)
- virtual : Trino logical views over ops and Iceberg
- openfga : the relationship model and tuples (store "seam-graph")
- opa     : OPA's organisational data (each business line's side of the wall)

Idempotent: every run drops and recreates what it owns.
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import timedelta
from pathlib import Path

from seamenv import postgres_dsn

from . import iceberg, opa, openfga, postgres, trino
from .generate import generate
from .scenario import DEFAULT_SCENARIO_DIR, load_scenario

TARGETS = ("ops", "iceberg", "virtual", "openfga", "opa")
SEED_PRINCIPAL = "svc_seed"

# Retention is a property of the namespace, recorded in the catalog.
NAMESPACE_PROPERTIES = {
    "warehouse": {"tier": "warehouse", "retention-days": "730",
                  "comment": "Analytical history and precomputed analytics"},
    "archive": {"tier": "archive", "retention-days": "3650",
                "comment": "Cold history before the ops window"},
}  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scenario", type=Path, default=DEFAULT_SCENARIO_DIR)
    ap.add_argument("--only", default=",".join(TARGETS), help=f"comma list of {TARGETS}")
    args = ap.parse_args()
    targets = [t.strip() for t in args.only.split(",") if t.strip()]
    unknown = set(targets) - set(TARGETS)
    if unknown:
        ap.error(f"unknown targets: {sorted(unknown)}")

    ops_dsn = os.environ.get("SEED_OPS_DSN") or postgres_dsn("admin")
    sql_dir = args.scenario / "sql"

    t0 = time.perf_counter()
    scenario = load_scenario(args.scenario)
    estate = generate(scenario)
    boundary = scenario["as_of"] - timedelta(days=scenario["windows"]["ops_trade_days"])
    print(f"generated scenario '{scenario['name']}' as of {scenario['as_of']} "
          f"(hot/cold boundary {boundary}) in {time.perf_counter() - t0:.1f}s")  # fmt: skip

    def report(target: str, counts: dict[str, int]) -> None:
        print(f"\n{target}")
        for name, n in counts.items():
            print(f"  {name:<44} {n:>8,}")

    token = trino.issue_token(SEED_PRINCIPAL) if {"iceberg", "virtual"} & set(targets) else ""

    if "ops" in targets:
        report("ops (postgres)", postgres.load_database(ops_dsn, sql_dir / "ops.sql", estate.ops))

    if "iceberg" in targets:
        trino.apply_file(sql_dir / "iceberg.sql", token)
        cat = iceberg.catalog()
        counts = iceberg.append(cat, "warehouse", estate.warehouse)
        counts |= iceberg.append(cat, "archive", estate.archive)
        for ns, props in NAMESPACE_PROPERTIES.items():
            iceberg.set_namespace_properties(cat, ns, props)
        report("iceberg (polaris)", counts)

    if "virtual" in targets:
        n = trino.apply_file(sql_dir / "trino_views.sql", token,
                             {"hot_cold_boundary": boundary.isoformat()})  # fmt: skip
        views = trino.run("SHOW TABLES FROM virtual.investment", token)
        report("virtual (trino)", {
            f"virtual.investment.{v}": trino.run(
                f"SELECT count(*) FROM virtual.investment.{v}", token)[0][0]
            for (v,) in views
        })  # fmt: skip
        print(f"  applied {n} statements")

    if "openfga" in targets:
        report("openfga", openfga.seed(scenario, args.scenario / "openfga" / "model.json"))

    if "opa" in targets:
        report("opa", opa.write(scenario))

    print(f"\ndone in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
