"""Time-bounded queries: what was true at a moment, and how it changed.

Every crossing version has validFrom / validTo, so any question can be asked "as of"
a time: the plan's own timestamp answers "what was true when the agent ran?".
"""

from __future__ import annotations

from datetime import datetime

from neo4j import Driver

from . import queries


def _rows(driver: Driver, database: str, name: str, **params) -> list[dict]:
    with driver.session(database=database) as s:
        return [r.data() for r in s.run(queries.load(name), **params)]


def as_of(driver: Driver, database: str, uid: str, at: datetime,
          rel_type: str | None = None) -> list[dict]:  # fmt: skip
    """Crossings touching ``uid`` that were valid at ``at``, with their status then."""
    return _rows(driver, database, "crossings_as_of", uid=uid, at=at, type=rel_type)


def versions(driver: Driver, database: str, cid: str) -> list[dict]:
    """Every version of the crossing ``cid`` belongs to, oldest first."""
    return _rows(driver, database, "crossing_versions", cid=cid)


def changes(driver: Driver, database: str, start: datetime, end: datetime) -> list[dict]:
    """Opened, certified, deprecated, changed and ended crossings in [start, end)."""
    return _rows(driver, database, "crossing_changes", **{"from": start, "to": end})


def certified_bindings(driver: Driver, database: str, at: datetime,
                       concept: str | None = None) -> list[dict]:  # fmt: skip
    """BOUND_TO crossings a plan may use at ``at``: certified and valid then."""
    return _rows(driver, database, "certified_bindings", at=at, concept=concept)
