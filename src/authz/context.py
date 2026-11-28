"""What the AuthZEN adapter asks the graph: attributes and context, never decisions."""

from __future__ import annotations

from datetime import datetime

from neo4j import Driver

from graph import queries
from planner.entitlement import path_steps


def subject(driver: Driver, database: str, uid: str, at: datetime) -> dict:
    with driver.session(database=database) as s:
        rec = s.run(queries.load("subject_attributes"), principal=uid, at=at).single()
    if not rec:
        return {"uid": uid, "known": False, "personas": [], "businessLines": []}
    return rec.data() | {"known": True}


def asset(driver: Driver, database: str, name: str, at: datetime) -> dict:
    with driver.session(database=database) as s:
        rows = list(s.run(queries.load("resource_asset"), name=name, at=at))
    classes: dict[str, list] = {}
    for r in rows:
        if r["dataClass"]:
            classes.setdefault(r["dataClass"], []).append(path_steps(r["path"]))
    return {"name": name, "known": bool(rows), "assets": sorted({r["uid"] for r in rows}),
            "dataClasses": sorted(classes), "classPaths": classes}  # fmt: skip


def concept(driver: Driver, database: str, name: str, at: datetime) -> dict:
    with driver.session(database=database) as s:
        rec = s.run(queries.load("resource_concept"), name=name, at=at).single()
    if not rec:
        return {"name": name, "known": False, "bindings": [], "dataClasses": []}
    out = rec.data() | {"known": True}
    classes: set[str] = set()
    paths: dict[str, list] = {}
    for b in out["bindings"]:
        a = asset(driver, database, b["asset"], at)
        classes |= set(a["dataClasses"])
        for dc, ps in a["classPaths"].items():
            paths.setdefault(dc, []).extend(ps)
    return out | {"dataClasses": sorted(classes), "classPaths": paths}


def tool(driver: Driver, database: str, name: str, server: str, at: datetime) -> dict:
    """A tool's required domains (from its MCP registry `_meta`, mirrored as REQUIRES)."""
    uid = f"mcp:{server}/{name}"
    with driver.session(database=database) as s:
        rec = s.run(queries.load("resource_tool"), uid=uid, at=at).single()
    if not rec:
        return {"name": name, "known": False, "dataClasses": []}
    return {"name": name, "uid": uid, "known": True, "domains": rec["domains"],
            "dataClasses": []}  # fmt: skip
