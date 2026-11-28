"""MCP server exposing the planner (official MCP Python SDK, streamable HTTP).

Tools:
  plan_context(intent, jurisdiction?)  -> a persisted context plan
  explain_plan(plan_id)                -> why the plan says what it says, and drift since

The caller authenticates with a bearer token on the MCP HTTP request (an agent's own
token, or an RFC 8693 delegated token). The SDK passes headers through but does not
vouch for them, so the token is verified here, exactly as the HTTP planner does.
  impact_of_change(asset, field?)      -> what a change to an asset or column reaches
  audit_access_paths(agent, data_class)-> every path by which an agent reaches a class
                                          (estate stewards only: OpenFGA decides)
  check_memory_shareability(candidate) -> can knowledge from it leave its tenant, and how
"""

from __future__ import annotations

import os

import anyio
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from authz import openfga as fga
from authz import tokens
from graph.audit import audit as audit_paths
from graph.driver import NEO4J_DATABASE
from graph.driver import driver as make_driver
from graph.impact import impact as impact_traversal
from memory import shareability
from planner import plan as planner

server = MCPServer(
    name="seam-graph",
    title="Seam graph planner",
    instructions="Plan the context an agent may use for an intent, and explain past plans.",
    version="0.1.0",
)
_driver = make_driver()


def _caller(ctx: Context) -> tuple[str, list[str], str | None, str]:
    """Who is asking. Failures are ToolErrors, so the caller sees the reason."""
    headers = ctx.headers or {}
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        raise ToolError("a bearer token is required on the MCP request")
    token = auth.split(" ", 1)[1]
    try:
        agent, via, user = tokens.acting_chain(token)
    except PermissionError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        raise ToolError(f"invalid token: {exc}") from exc
    return agent, via, user, token


def _run(fn):
    try:
        return fn()
    except planner.PlanRefused as exc:
        raise ToolError(f"refused: {exc}") from exc


PLAN_DESCRIPTION = (
    "Plan the scoped context for an intent: concepts, ranked sources, policy decisions "
    "and filters. The plan is recorded for audit."
)


@server.tool(description=PLAN_DESCRIPTION)
async def plan_context(intent: str, ctx: Context, jurisdiction: str | None = None,
                       concepts: list[str] | None = None,
                       decision_context: dict | None = None) -> dict:  # fmt: skip
    agent, via, user, token = _caller(ctx)
    req = planner.PlanRequest(intent, agent, user, jurisdiction, tuple(concepts or ()),
                              tuple(via), tuple((decision_context or {}).items()))  # fmt: skip
    decide = planner.http_decider(token)
    return await anyio.to_thread.run_sync(
        _run, lambda: planner.plan(_driver, NEO4J_DATABASE, req, decide=decide)
    )


@server.tool(description="Explain a recorded plan: scope paths, why each concept and source "
                         "was chosen or left out, and what has changed since.")  # fmt: skip
async def explain_plan(plan_id: str, ctx: Context) -> dict:
    _caller(ctx)
    return await anyio.to_thread.run_sync(
        _run, lambda: planner.explain(_driver, NEO4J_DATABASE, plan_id)
    )


def _authenticated(ctx: Context) -> dict:
    auth = (ctx.headers or {}).get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ToolError("a bearer token is required on the MCP request")
    try:
        return tokens.claims(auth.split(" ", 1)[1])
    except Exception as exc:
        raise ToolError(f"invalid token: {exc}") from exc


@server.tool(description="Impact of changing an asset (or one of its columns): bound concepts, "
                         "derived metrics, tools, workflow steps, agents and tenants, with the "
                         "path to each.")  # fmt: skip
async def impact_of_change(asset: str, ctx: Context, field: str | None = None) -> dict:
    _authenticated(ctx)
    return await anyio.to_thread.run_sync(
        lambda: impact_traversal(_driver, NEO4J_DATABASE, asset, field=field)
    )


@server.tool(description="Every path by which an agent (and agents it may delegate to) could "
                         "reach data of a class, plus shares sending it to tenants. Estate "
                         "stewards only.")  # fmt: skip
async def audit_access_paths(agent: str, data_class: str, ctx: Context) -> dict:
    claims = _authenticated(ctx)
    user = claims["sub"] if not claims.get("act") else None
    if not user or claims.get("principal_type") != "user":
        raise ToolError("access-path audit is for people, not agents")
    decision = await anyio.to_thread.run_sync(
        lambda: fga.check(f"user:{user}", "steward", "domain:estate")
    )
    if not decision.allowed:
        raise ToolError(f"not authorized: {decision.ref}")
    out = await anyio.to_thread.run_sync(
        lambda: audit_paths(_driver, NEO4J_DATABASE, agent, data_class)
    )
    return out | {"authorizedBy": decision.ref}


@server.tool(description="Whether a knowledge candidate can be shared beyond one tenant: the "
                         "tenants and data classes its evidence touched, their contract "
                         "terms, and the verdict, with the evidence paths.")  # fmt: skip
async def check_memory_shareability(candidate: str, ctx: Context) -> dict:
    _authenticated(ctx)
    return await anyio.to_thread.run_sync(
        lambda: shareability.check(_driver, NEO4J_DATABASE, candidate)
    )


def main() -> None:
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Reached through compose service names and the agent gateways, not a browser.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "8004")))


if __name__ == "__main__":
    main()
