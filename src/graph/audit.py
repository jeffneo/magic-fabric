"""Access-path audit (CLAUDE.md traversal 3): every way an agent could reach data of a
class, as the paths themselves.

Routes, for the agent and every agent it may delegate to (MAY_DELEGATE_TO, up to 3):
  tool:reads     agent -EXECUTES-> workflow -> steps -USES-> tool -READS-> concept
  tool:produces  ... tool -PRODUCES-> metric -DERIVED_FROM*-> concept
  planning       agent -ACTS_AS-> principal -> process -GRANTED-> scope -COVERS-> domain
                 <-IN_DOMAIN- concept
then concept -BOUND_TO (certified)-> asset (-> alias / virtualized source) -CLASSIFIED_AS->
the data class. Also: the shares that send data of that class to tenants, with terms.

Reachability is structure, not permission. With ``decide`` the report also asks the
engines (through the AuthZEN decision flow) whether each reached asset would be
permitted, so a reachable-but-denied path stands out. The graph itself decides nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from neo4j import Driver

from connectors.a2a import agent_uid
from planner.entitlement import path_steps

from . import queries


def _rows(driver: Driver, database: str, name: str, **params) -> list:
    with driver.session(database=database) as s:
        return list(s.run(queries.load(name), **params))


def _walk(head, walk, use, reach) -> list:
    steps = path_steps(head)
    nxt = path_steps(walk)
    for i in range(1, len(nxt), 2):
        steps += [nxt[i], nxt[i + 1]]
    return steps + path_steps(use)[1:] + path_steps(reach)[1:]


def audit(
    driver: Driver,
    database: str,
    agent: str,
    data_class: str,
    *,
    at: datetime | None = None,
    decide: Callable[[str, str], dict] | None = None,
) -> dict:
    at = at or datetime.now(UTC)
    heads: list[tuple[str, str, str, list]] = []  # (actor, concept, route, path to concept)
    for r in _rows(driver, database, "audit_tool_routes", agent=agent_uid(agent), at=at):
        heads.append((r["actor"], r["concept"], r["route"],
                      _walk(r["head"], r["walk"], r["use"], r["reach"])))  # fmt: skip
    for r in _rows(driver, database, "audit_planning_routes", agent=agent_uid(agent), at=at):
        heads.append((r["actor"], r["concept"], r["route"], path_steps(r["head"])))

    tails: dict[str, list] = {}
    paths, seen = [], set()
    for actor, concept, route, head in sorted(heads, key=lambda h: len(h[3])):
        if concept not in tails:
            tails[concept] = _rows(driver, database, "audit_concept_to_class",
                                   concept=concept, dataClass=data_class, at=at)  # fmt: skip
        for t in tails[concept]:
            key = (actor, route, concept, t["classifiedAsset"])
            if key in seen:
                continue  # keep the shortest path per actor, route, concept and asset
            seen.add(key)
            paths.append({"actor": actor, "route": route, "concept": concept,
                          "boundAsset": t["boundAsset"], "classifiedAsset": t["classifiedAsset"],
                          "delegated": actor != agent,
                          "path": head + path_steps(t["tail"])[1:]})  # fmt: skip

    reached = sorted({(p["actor"], p["boundAsset"]) for p in paths})
    decisions = {}
    if decide:
        for actor, asset in reached:
            ev = decide(actor, asset)
            decisions[f"{actor}|{asset}"] = {"permitted": ev["decision"],
                                             "reason": ev["context"]["reason"]}  # fmt: skip
        for p in paths:
            p["decision"] = decisions[f"{p['actor']}|{p['boundAsset']}"]

    shares = []
    for r in _rows(driver, database, "audit_shares", dataClass=data_class):
        shares.append({"share": r["share"], "tenant": r["tenant"], "exposes": r["exposes"],
                       "aggregateOnly": r["aggregateOnly"], "anonymizedOnly": r["anonymizedOnly"],
                       "path": r["to"][::-1][:1] + ["<TO"] + r["head"][:1] + ["EXPOSES"]
                               + path_steps(r["p"])})  # fmt: skip
    return {
        "agent": agent, "dataClass": data_class, "at": at.isoformat(),
        "reachable": bool(paths),
        "assets": sorted({p["boundAsset"] for p in paths}),
        "routes": sorted({p["route"] for p in paths}),
        "viaDelegation": sorted({p["actor"] for p in paths if p["delegated"]}),
        "paths": paths, "decisions": decisions, "shares": shares,
    }  # fmt: skip
