"""Apply a connector's Snapshot to the graph, idempotently and time-bounded."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from neo4j import Driver

from connectors.base import Connector, Snapshot

from . import queries


@dataclass
class SyncReport:
    connector: str
    nodes_seen: int = 0
    nodes_changed: int = 0
    nodes_retired: int = 0
    crossings_opened: int = 0
    crossings_ended: int = 0
    unresolved: list[tuple[str, str, str]] = field(default_factory=list)  # (type, from, to)
    guarded: str = ""  # why retiring and ending were skipped, if they were

    def __str__(self) -> str:
        s = (f"{self.connector:<10} nodes {self.nodes_seen} (changed {self.nodes_changed}, "
             f"retired {self.nodes_retired}); crossings opened {self.crossings_opened}, "
             f"ended {self.crossings_ended}")  # fmt: skip
        if self.unresolved:
            s += f"; {len(self.unresolved)} unresolved endpoint(s)"
        if self.guarded:
            s += f"; GUARDED: {self.guarded}"
        return s


def apply(
    driver: Driver,
    connector: Connector,
    snapshot: Snapshot,
    *,
    database: str,
    now: datetime | None = None,
    scope: list[str] | None = None,
    max_retire_fraction: float = 0.25,
) -> SyncReport:
    """Apply a snapshot. With ``scope`` (uid prefixes), only nodes and crossings under
    those prefixes are retired or ended: a partial re-sync leaves the rest alone.

    Guard: if a sync would retire more than ``max_retire_fraction`` of the connector's
    live nodes (say a home system answered from a half-built index), nothing is retired
    or ended and the report says why. Upserts still apply."""
    now = now or datetime.now(UTC)
    asserted_by = f"connector:{connector.name}"
    report = SyncReport(connector.name)

    nodes_by_label: dict[str, dict[str, dict]] = defaultdict(dict)
    for n in snapshot.nodes:
        nodes_by_label[n.label][n.uid] = {
            "uid": n.uid, "homeSystem": n.home_system, "externalId": n.external_id,
            "version": n.version, "props": n.props, "extraLabels": list(n.extra_labels),
        }  # fmt: skip

    crossings: dict[tuple[str, str, str], dict[str, dict]] = defaultdict(dict)
    for c in snapshot.crossings:
        crossings[(c.type, c.from_label, c.to_label)][c.identity] = {
            "from": c.from_uid, "to": c.to_uid, "key": c.key, "props": c.props,
            "version": c.version, "status": c.status, "method": c.method,
            "certifiedBy": c.certified_by,
        }  # fmt: skip

    with driver.session(database=database) as s:
        for label, rows in nodes_by_label.items():
            rec = s.run(queries.upsert_nodes(label), nodes=list(rows.values()), now=now,
                        connector=connector.name).single()  # fmt: skip
            report.nodes_seen += rec["seen"]
            report.nodes_changed += rec["changed"]
        live = retirable = 0
        for label in connector.owned_labels:
            uids = list(nodes_by_label.get(label, {}))
            rec = s.run(queries.count_retirable(label), uids=uids, scope=scope,
                        connector=connector.name).single()  # fmt: skip
            live += rec["live"]
            retirable += rec["retirable"]
        if retirable > 5 and retirable > max_retire_fraction * live:
            report.guarded = (f"would retire {retirable} of {live} live nodes; "
                              "skipped retiring and ending")  # fmt: skip
        for label in connector.owned_labels if not report.guarded else ():
            uids = list(nodes_by_label.get(label, {}))
            rec = s.run(queries.retire_nodes(label), uids=uids, now=now, scope=scope,
                        connector=connector.name).single()  # fmt: skip
            report.nodes_retired += rec["retired"]

        for (rel, fl, tl), rows in crossings.items():
            values = list(rows.values())
            for m in s.run(queries.missing_endpoints(fl, tl), rows=values):
                report.unresolved.append((rel, m["from"], m["to"]))
            rec = s.run(queries.upsert_crossings(rel, fl, tl), rows=values, now=now,
                        assertedBy=asserted_by).single()  # fmt: skip
            report.crossings_opened += rec["opened"]

        ids_by_type: dict[str, list[str]] = defaultdict(list)
        for (rel, _, _), rows in crossings.items():
            ids_by_type[rel].extend(rows)
        for rel in connector.owned_crossings if not report.guarded else ():
            rec = s.run(queries.end_stale_crossings(rel), ids=ids_by_type.get(rel, []),
                        now=now, scope=scope, assertedBy=asserted_by).single()  # fmt: skip
            report.crossings_ended += rec["ended"]
    return report


def apply_schema(driver: Driver, *, database: str) -> int:
    statements = queries.schema_statements()
    with driver.session(database=database) as s:
        for stmt in statements:
            s.run(stmt).consume()
    return len(statements)
