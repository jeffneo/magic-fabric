"""Impact of change (CLAUDE.md traversal 2): the path is the answer.

  asset or field change -> assets it reaches (aliases, views that virtualize it)
    -> bound concepts (the fields that use the column, for a field change)
    -> transitively derived metrics -> tools that read or produce them
    -> workflow steps -> workflows -> agents -> tenants in those agents' scope
    + shares that expose an affected asset or metric, and the tenants receiving them
    + certified knowledge about the affected concepts

Every element carries the graph path from the change to it.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from neo4j import Driver

from planner.entitlement import effective_scope, path_steps

from . import queries

_IDENT = re.compile(r"[A-Za-z_]\w*")


def _rows(driver: Driver, database: str, name: str, **params) -> list:
    with driver.session(database=database) as s:
        return list(s.run(queries.load(name), **params))


def _idents(sql: str) -> set[str]:
    return set(_IDENT.findall(re.sub(r"'(?:[^']|'')*'", "''", sql or "")))


def _fields_using(driver: Driver, database: str, concept: str, definition: str,
                  column: str) -> list[str]:  # fmt: skip
    """The concept's fields whose expression reads ``column`` of its source."""
    d = json.loads(definition or "{}")
    fields = list(d.get("plainFields", {}).values())
    fields += [json.loads(r["definition"]) for r in _rows(driver, database, "impact_dimensions",
                                                          concept=concept)]  # fmt: skip
    return sorted(f["name"] for f in fields
                  if column in _idents((f.get("expression") or {}).get("sql", "")))  # fmt: skip


def impact(driver: Driver, database: str, asset: str, *, field: str | None = None,
           at: datetime | None = None) -> dict:  # fmt: skip
    at = at or datetime.now(UTC)
    assets = {r["uid"]: r for r in reversed(_rows(driver, database, "impact_assets",
                                                  asset=asset, at=at))}  # fmt: skip
    if not assets:
        return {"asset": asset, "field": field, "at": at.isoformat(), "found": False}
    asset_paths = {u: path_steps(r["p"]) for u, r in assets.items()}

    concepts: dict[str, dict] = {}
    for r in _rows(driver, database, "impact_concepts", assets=list(assets), at=at):
        used = None
        if field:
            used = _fields_using(driver, database, r["concept"], r["definition"], field)
            if not used:
                continue  # bound, but no field reads the changed column
        path = asset_paths[r["asset"]] + _reverse(path_steps(r["p"]))[1:]
        c = concepts.setdefault(r["concept"], {
            "concept": r["concept"], "name": r["name"], "bindingStatus": r["status"],
            "paths": [],
        })  # fmt: skip
        c["paths"].append(path)
        if used is not None:
            c["fields"] = used

    metrics: dict[str, dict] = {}
    for cu, c in concepts.items():
        dataset = c["name"]
        rows = _rows(driver, database, "impact_metrics", concept=cu, at=at)
        expressions = {x["metric"]: x["expression"] or "" for x in rows}
        for r in rows:
            chain = r["chain"]  # metric ... concept
            if field:  # keep a metric only if the hop next to the concept uses a changed field
                first = chain[-2]
                expr = expressions.get(first, "")
                ids = _idents(expr)
                qualified = {f"{dataset}.{f}" for f in c["fields"]}
                if not (set(c["fields"]) & ids or any(q in (expr or "") for q in qualified)
                        or first in metrics):  # fmt: skip
                    continue
            path = c["paths"][0] + _reverse(path_steps(r["p"]))[1:]
            metrics.setdefault(r["metric"], {
                "metric": r["metric"], "name": r["name"], "expression": r["expression"],
                "path": path,
            })  # fmt: skip

    tools: dict[str, dict] = {}
    for r in _rows(driver, database, "impact_tools", concepts=list(concepts),
                   metrics=list(metrics), at=at):  # fmt: skip
        base = (concepts[r["target"]]["paths"][0] if r["target"] in concepts
                else metrics[r["target"]]["path"])  # fmt: skip
        tools.setdefault(r["tool"], {"tool": r["tool"], "name": r["name"], "via": r["via"],
                                     "path": base + [f"<{r['via']}", r["tool"]]})  # fmt: skip

    steps, workflows, agents = {}, {}, {}
    for r in _rows(driver, database, "impact_workflows", tools=list(tools)):
        head = r["head"]  # agent EXECUTES workflow STARTS_AT step ... step
        walk = _interleave_next(head)
        path = tools[r["tool"]]["path"] + ["<USES"] + _reverse(walk)
        steps.setdefault(r["step"], {"step": r["step"], "name": r["stepName"],
                                     "workflow": r["workflowName"], "path": path})  # fmt: skip
        workflows.setdefault(r["workflow"], {"workflow": r["workflow"],
                                             "name": r["workflowName"], "path": path})  # fmt: skip
        agents.setdefault(r["agentId"], {"agent": r["agent"], "agentId": r["agentId"],
                                         "path": path})  # fmt: skip

    tenants: dict[str, dict] = {}
    for agent_id, a in agents.items():
        scope = effective_scope(driver, database, agent=agent_id, at=at)
        for m, paths in scope.paths["mandate"].items():
            tenant = _mandate_tenant(driver, database, m)
            # agent -ACTS_AS-> its principal -> ceiling ... mandate -OF_TENANT-> tenant
            path = (a["path"] + ["ACTS_AS"] + paths[0]
                    + ["OF_TENANT", f"openfga:tenant:{tenant}"])  # fmt: skip
            tenants.setdefault(tenant, {"tenant": tenant, "via": "agent", "agent": agent_id,
                                        "mandate": m, "path": path})  # fmt: skip

    shares = []
    for r in _rows(driver, database, "impact_shares", assets=list(assets),
                   metrics=list(metrics)):  # fmt: skip
        base = asset_paths.get(r["exposes"]) or metrics[r["exposes"]]["path"]
        path = base + ["<EXPOSES"] + path_steps(r["p"])[:1] + r["to"][1:]
        shares.append({"share": r["share"], "tenant": r["tenant"], "exposes": r["exposes"],
                       "path": path})  # fmt: skip
        tenants.setdefault(r["tenant"], {"tenant": r["tenant"], "via": "share",
                                         "share": r["share"], "path": path})  # fmt: skip

    knowledge = [r.data() for r in _rows(driver, database, "impact_knowledge",
                                         concepts=list(concepts))]  # fmt: skip
    return {
        "asset": asset, "field": field, "at": at.isoformat(), "found": True,
        "assets": [{"uid": u, "path": p} for u, p in asset_paths.items()],
        "concepts": list(concepts.values()), "metrics": list(metrics.values()),
        "tools": list(tools.values()), "steps": list(steps.values()),
        "workflows": list(workflows.values()), "agents": list(agents.values()),
        "tenants": sorted(tenants.values(), key=lambda t: t["tenant"]),
        "shares": shares, "knowledge": knowledge,
    }  # fmt: skip


def _reverse(steps: list) -> list:
    """A path read the other way: relationship names flip their '<' marker."""
    out = list(reversed(steps))
    return [(x[1:] if x.startswith("<") else f"<{x}") if i % 2 else x for i, x in enumerate(out)]


def _interleave_next(head: list) -> list:
    """[agent, EXECUTES, workflow, STARTS_AT, s0, s1, s2] -> with NEXT between steps."""
    fixed, nodes = head[:4], head[4:]
    out = fixed + nodes[:1]
    for n in nodes[1:]:
        out += ["NEXT", n]
    return out


def _mandate_tenant(driver: Driver, database: str, mandate: str) -> str | None:
    with driver.session(database=database) as s:
        rec = s.run(
            "MATCH (:Mandate {name: $m})-[r:OF_TENANT]->(t) WHERE r.validTo IS NULL "
            "RETURN t.name AS t", m=mandate).single()  # fmt: skip
    return rec["t"] if rec else None
