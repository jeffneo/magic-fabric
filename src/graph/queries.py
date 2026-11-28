"""All Cypher lives here or in ``cypher/*.cypher`` (loaded by name with ``load``).

Statements that need a label or relationship type take it from the whitelist in
``graph.model``; every value is a query parameter.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from .model import (
    ALL_LABELS,
    ALL_MIRROR_LABELS,
    CROSSING_TYPES,
    SUBTYPE_OF,
    check_crossing,
    check_label,
)

CYPHER_DIR = Path(__file__).resolve().parents[2] / "cypher"

GOVERNANCE_REQUIRED = ("cid", "status", "method", "assertedBy", "validFrom")
MIRROR_REQUIRED = ("homeSystem", "externalId", "version", "syncedAt")


@cache
def load(name: str) -> str:
    """A named query from cypher/<name>.cypher."""
    return (CYPHER_DIR / f"{name}.cypher").read_text()


# --- Schema ------------------------------------------------------------------------


def schema_statements() -> list[str]:
    """Constraints and indexes: the first step toward shape validation on ingest."""
    out: list[str] = []
    for label in ALL_LABELS:
        out.append(
            f"CREATE CONSTRAINT {label.lower()}_uid IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.uid IS UNIQUE"
        )
        out.append(
            f"CREATE CONSTRAINT {label.lower()}_uid_type IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.uid IS :: STRING"
        )
    for label in ALL_MIRROR_LABELS:
        out.append(
            f"CREATE INDEX {label.lower()}_home IF NOT EXISTS "
            f"FOR (n:{label}) ON (n.homeSystem, n.externalId)"
        )
        if label in SUBTYPE_OF:
            continue  # subtype nodes are always also their primary label
        for prop in MIRROR_REQUIRED:
            out.append(
                f"CREATE CONSTRAINT {label.lower()}_{prop.lower()}_exists IF NOT EXISTS "
                f"FOR (n:{label}) REQUIRE n.{prop} IS NOT NULL"
            )
    for rel in CROSSING_TYPES:
        # cid identifies one version of one crossing: "<TYPE>:<uuid>".
        out.append(
            f"CREATE CONSTRAINT {rel.lower()}_cid IF NOT EXISTS "
            f"FOR ()-[r:{rel}]-() REQUIRE r.cid IS UNIQUE"
        )
        for prop in GOVERNANCE_REQUIRED:
            out.append(
                f"CREATE CONSTRAINT {rel.lower()}_{prop.lower()}_exists IF NOT EXISTS "
                f"FOR ()-[r:{rel}]-() REQUIRE r.{prop} IS NOT NULL"
            )
    return out


# --- Connector sync ------------------------------------------------------------------


def upsert_nodes(label: str) -> str:
    label = check_label(label)
    return f"""
UNWIND $nodes AS n
MERGE (m:{label} {{uid: n.uid}})
ON CREATE SET m.createdAt = $now
WITH m, n, coalesce(m.version, '') <> n.version AS changed, m.createdAt AS createdAt
CALL (m, n, changed, createdAt) {{
  WITH m, n, changed, createdAt WHERE changed
  SET m = n.props,
      m.uid = n.uid, m.homeSystem = n.homeSystem, m.externalId = n.externalId,
      m.version = n.version, m.createdAt = createdAt
}}
SET m.syncedAt = $now, m.syncedBy = $connector, m.retiredAt = null
SET m:$(n.extraLabels)
RETURN count(m) AS seen, sum(CASE WHEN changed THEN 1 ELSE 0 END) AS changed
"""


def retire_nodes(label: str) -> str:
    label = check_label(label)
    return f"""
MATCH (m:{label})
WHERE m.syncedBy = $connector AND m.retiredAt IS NULL AND NOT m.uid IN $uids
  AND ($scope IS NULL OR any(p IN $scope WHERE m.uid STARTS WITH p))
SET m.retiredAt = $now
RETURN count(m) AS retired
"""


def count_retirable(label: str) -> str:
    label = check_label(label)
    return f"""
MATCH (m:{label})
WHERE m.syncedBy = $connector AND m.retiredAt IS NULL
  AND ($scope IS NULL OR any(p IN $scope WHERE m.uid STARTS WITH p))
RETURN count(m) AS live, sum(CASE WHEN m.uid IN $uids THEN 0 ELSE 1 END) AS retirable
"""


def missing_endpoints(from_label: str, to_label: str) -> str:
    fl, tl = check_label(from_label), check_label(to_label)
    return f"""
UNWIND $rows AS r
OPTIONAL MATCH (a:{fl} {{uid: r.from}})
OPTIONAL MATCH (b:{tl} {{uid: r.to}})
WITH r, a, b WHERE a IS NULL OR b IS NULL
RETURN r.from AS from, r.to AS to, a IS NULL AS missingFrom, b IS NULL AS missingTo
"""


def upsert_crossings(rel_type: str, from_label: str, to_label: str) -> str:
    """Open a crossing if none is open, or end the open one and open a new version.

    Only crossings asserted by this connector are touched. A person's certification or
    deprecation (a later version with the same content) survives re-syncs; when the
    source does change, the new version supersedes it and starts again as a candidate.
    Crossings the source states as fact are certified by the system of record.
    """
    rt, fl, tl = check_crossing(rel_type), check_label(from_label), check_label(to_label)
    return f"""
UNWIND $rows AS r
MATCH (a:{fl} {{uid: r.from}})
MATCH (b:{tl} {{uid: r.to}})
OPTIONAL MATCH (a)-[cur:{rt}]->(b)
  WHERE cur.crossingKey = r.key AND cur.assertedBy = $assertedBy AND cur.validTo IS NULL
WITH a, b, r, cur
CALL (cur, r) {{
  WITH cur, r WHERE cur IS NOT NULL AND cur.version <> r.version
  SET cur.validTo = $now
}}
WITH a, b, r, cur WHERE cur IS NULL OR cur.version <> r.version
CREATE (a)-[x:{rt}]->(b)
SET x = r.props,
    x.cid = '{rt}:' + randomUUID(), x.supersedes = cur.cid,
    x.crossingKey = r.key, x.version = r.version,
    x.status = r.status, x.method = r.method,
    x.certifiedBy = coalesce(r.certifiedBy,
                             CASE WHEN r.status = 'certified' THEN 'system:' + $assertedBy END),
    x.certifiedAt = CASE WHEN r.status = 'certified' THEN $now END,
    x.assertedBy = $assertedBy, x.validFrom = $now
RETURN count(x) AS opened
"""


def end_stale_crossings(rel_type: str) -> str:
    rt = check_crossing(rel_type)
    return f"""
MATCH (a)-[x:{rt}]->(b)
WHERE x.assertedBy = $assertedBy AND x.validTo IS NULL
  AND NOT (a.uid + '|' + b.uid + '|' + x.crossingKey) IN $ids
  AND ($scope IS NULL OR any(p IN $scope WHERE a.uid STARTS WITH p OR b.uid STARTS WITH p))
SET x.validTo = $now
RETURN count(x) AS ended
"""


def propose_crossing(rel_type: str) -> str:
    """A person's assertion: a new candidate, unless they already have the same one open."""
    rt = check_crossing(rel_type)
    return f"""
MATCH (a {{uid: $fromUid}}), (b {{uid: $toUid}})
WHERE NOT EXISTS {{
  MATCH (a)-[x:{rt}]->(b)
  WHERE x.assertedBy = $by AND x.crossingKey = $key AND x.validTo IS NULL
}}
CREATE (a)-[r:{rt}]->(b)
SET r = $props,
    r.cid = $cid, r.crossingKey = $key, r.version = $version,
    r.status = 'candidate', r.method = $method, r.assertedBy = $by,
    r.validFrom = $now
RETURN r.cid AS cid
"""
