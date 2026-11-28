"""Execute a plan's selected source for a tool. The source enforces; we only filter.

The plan says which asset serves the tool's concept and which mandates are in scope.
  - Views and Iceberg tables are read through Trino with the caller's own token, so
    Trino's OPA plugin decides for the caller.
  - Postgres (ops) tables are read as app_tool with seam.principal / seam.actor set
    from the caller's token, so row-level security decides.
The mandate filter from the plan is applied on top: a pre-filter, never the control.
"""

from __future__ import annotations

import json
import os

import psycopg
from neo4j import Driver

from graph import queries
from seamenv import postgres_dsn
from seed import trino

from .tools import ToolDef


# Read at call time, so importing this module needs no credentials.
def _ops_dsn() -> str:
    return os.environ.get("APP_TOOL_DSN") or postgres_dsn("app_tool")


ROW_LIMIT = 100


class ToolRefused(Exception):
    pass


def _plan(driver: Driver, database: str, plan_id: str) -> dict:
    with driver.session(database=database) as s:
        rec = s.run(queries.load("plan_read"), planId=plan_id).single()
    if not rec:
        raise ToolRefused(f"no plan {plan_id}")
    return json.loads(rec["body"])


def _fields(driver: Driver, database: str, asset: str) -> set[str]:
    with driver.session(database=database) as s:
        rows = s.run("""MATCH (a:Asset {qualifiedName: $n})-[h:HAS_FIELD]->(f)
                        WHERE h.validTo IS NULL AND a.platform = 'trino'
                        RETURN f.name AS name""", n=asset)  # fmt: skip
        return {r["name"] for r in rows}


def run(tool: ToolDef, plan_id: str, *, agent: str, user: str | None, token: str,
        driver: Driver, database: str, via: list[str] | None = None) -> dict:  # fmt: skip
    plan = _plan(driver, database, plan_id)
    if (plan["agent"], plan["onBehalfOf"], plan.get("via", [])) != (agent, user, via or []):
        raise ToolRefused("the plan belongs to another principal")
    target = tool.reads[0]
    chosen = next((s for s in plan["selected"] if s["concept"] == target), None)
    if not chosen:
        raise ToolRefused(f"the plan selected no source for {target}")
    asset, mandates = chosen["asset"], plan["filters"]["mandate_id"]
    if not mandates:
        return {"tool": tool.name, "asset": asset, "rows": [], "note": "empty scope"}
    cols = _fields(driver, database, asset)

    if asset.startswith("ops."):
        table = asset.removeprefix("ops.")
        where, params = "", []
        if "mandate_id" in cols:
            where, params = " WHERE mandate_id = ANY(%s)", [mandates]
        elif "portfolio_id" in cols:
            where = (" WHERE portfolio_id IN (SELECT portfolio_id FROM reference.portfolio"
                     " WHERE mandate_id = ANY(%s))")  # fmt: skip
            params = [mandates]
        sql = f"SELECT * FROM {table}{where} LIMIT {ROW_LIMIT}"
        with psycopg.connect(_ops_dsn()) as conn, conn.cursor() as cur:
            # RLS intersects the principal and the actor. In an A2A chain without a
            # user, the agent that started the chain is the principal.
            root = user or (via[-1] if via else agent)
            cur.execute("SELECT set_config('seam.principal', %s, true)", (root,))
            if root != agent:
                cur.execute("SELECT set_config('seam.actor', %s, true)", (agent,))
            cur.execute(sql, params)
            names = [d.name for d in cur.description]
            rows = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
        enforced_by = "postgres row-level security"
    else:
        quoted = ", ".join(f"'{m}'" for m in mandates)  # ids come from the graph, not callers
        where = ""
        if "mandate_id" in cols:
            where = f" WHERE mandate_id IN ({quoted})"
        elif "portfolio_id" in cols:
            where = (" WHERE portfolio_id IN (SELECT portfolio_id FROM"
                     " virtual.investment.portfolio_overview"
                     f" WHERE mandate_id IN ({quoted}))")  # fmt: skip
        sql = f"SELECT * FROM {asset}{where} LIMIT {ROW_LIMIT}"
        try:
            result = trino.run(sql, token)
        except trino.TrinoError as exc:
            raise ToolRefused(str(exc).splitlines()[0]) from exc
        rows = [{"values": r} for r in result]
        enforced_by = "trino (opa plugin, caller's identity)"
    return {"tool": tool.name, "planId": plan_id, "concept": target, "asset": asset,
            "route": chosen["route"], "mandates": mandates, "enforcedBy": enforced_by,
            "query": sql, "rowCount": len(rows), "rows": rows}  # fmt: skip
