"""Analytics and tools API: precomputed analytics as callable MCP tools.

  POST /mcp        MCP (streamable HTTP): one tool per entry in ``analytics.tools``
  GET  /tools      the registry as JSON
  GET  /health

Every tool takes a ``plan_id``. It runs the plan's selected source for its concept as
the caller (bearer token on the MCP request), so the source enforces access. What
each tool reads, produces and requires is declared in its MCP ``_meta``.
"""

from __future__ import annotations

import os

import anyio
import httpx
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from authz import tokens
from graph.driver import NEO4J_DATABASE
from graph.driver import driver as make_driver

from . import executor
from .tools import TOOLS, ToolDef

TRINO_INFO_URL = os.environ.get("TRINO_INFO_URL", "http://localhost:8088/v1/info")
POLARIS_HEALTH_URL = os.environ.get("POLARIS_HEALTH_URL", "http://localhost:8182/q/health/ready")

server = MCPServer(
    name="seam-analytics",
    title="Seam analytics tools",
    version="0.1.0",
    instructions="Analytics over the estate. Plan first, then pass plan_id.",
)
_driver = make_driver()


def _caller(ctx: Context) -> tuple[str, list[str], str | None, str]:
    auth = (ctx.headers or {}).get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ToolError("a bearer token is required")
    token = auth.split(" ", 1)[1]
    try:
        agent, via, user = tokens.acting_chain(token)
    except Exception as exc:
        raise ToolError(f"invalid token: {exc}") from exc
    return agent, via, user, token


def _handler(tool: ToolDef):
    async def handle(plan_id: str, ctx: Context) -> dict:
        agent, via, user, token = _caller(ctx)

        def work() -> dict:
            try:
                return executor.run(tool, plan_id, agent=agent, user=user, token=token,
                                    via=via, driver=_driver, database=NEO4J_DATABASE)  # fmt: skip
            except executor.ToolRefused as exc:
                raise ToolError(f"refused: {exc}") from exc

        return await anyio.to_thread.run_sync(work)

    handle.__name__ = tool.name
    return handle


for _tool in TOOLS:
    server.tool(name=_tool.name, description=_tool.description, meta=_tool.meta())(_handler(_tool))


@server.custom_route("/tools", methods=["GET"])
async def tools(_: Request) -> JSONResponse:
    return JSONResponse([{"name": t.name, "description": t.description} | t.meta() for t in TOOLS])


@server.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    checks: dict[str, str] = {}
    for name, url in (("trino", TRINO_INFO_URL), ("polaris", POLARIS_HEALTH_URL)):
        try:
            r = httpx.get(url, timeout=3)
            checks[name] = "ok" if r.is_success else f"http {r.status_code}"
        except httpx.HTTPError as exc:
            checks[name] = f"error: {exc.__class__.__name__}"
    status = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    return JSONResponse({"status": status, "checks": checks})


def main() -> None:
    app = server.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )  # fmt: skip
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("ANALYTICS_PORT", "8000")))


if __name__ == "__main__":
    main()
