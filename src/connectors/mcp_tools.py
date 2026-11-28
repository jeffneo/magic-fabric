"""MCP tool registries -> Tool mirror nodes with READS / PRODUCES / REQUIRES.

Each MCP server's `tools/list` is the home system for its tools. What a tool reads,
produces and requires is declared in the tool's `_meta`:

  io.seam-graph/reads     [concept uid ...]  -> (:Tool)-[:READS]->(:Concept)
  io.seam-graph/produces  [metric uid ...]   -> (:Tool)-[:PRODUCES]->(:Metric)
  io.seam-graph/requires  [scope uid ...]    -> (:Tool)-[:REQUIRES]->(:Scope)

Tools without these keys (the planner's own tools) are mirrored as identities only.
Concepts and metrics belong to the Ossie connector, scopes to OpenFGA's; sync after both.
"""

from __future__ import annotations

import os

import anyio
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .base import Snapshot

HOME = "mcp"
META_READS, META_PRODUCES, META_REQUIRES = (
    "io.seam-graph/reads", "io.seam-graph/produces", "io.seam-graph/requires")  # fmt: skip
SERVERS = os.environ.get(
    "MCP_SERVERS", "seam-graph=http://localhost:8004/mcp,seam-analytics=http://localhost:8000/mcp"
)


def tool_uid(server: str, tool: str) -> str:
    return f"{HOME}:{server}/{tool}"


def registries_to_snapshot(registries: dict[str, tuple[str, list[dict]]]) -> Snapshot:
    """``registries``: server name -> (url, [tool dicts with name/description/meta])."""
    snap = Snapshot()
    for server, (url, tools) in sorted(registries.items()):
        for t in tools:
            uid = tool_uid(server, t["name"])
            meta = t.get("meta") or {}
            snap.node("Tool", uid, HOME, f"{url}#{t['name']}", {
                "name": t["name"], "server": server, "url": url,
                "description": t.get("description") or "",
            })  # fmt: skip
            for c in meta.get(META_READS, []):
                snap.cross("READS", "Tool", uid, "Concept", c)
            for m in meta.get(META_PRODUCES, []):
                snap.cross("PRODUCES", "Tool", uid, "Metric", m)
            for s in meta.get(META_REQUIRES, []):
                snap.cross("REQUIRES", "Tool", uid, "Scope", s)
    return snap


async def _list(url: str) -> list[dict]:
    async with (
        httpx2.AsyncClient(timeout=30) as http,
        streamable_http_client(url, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        tools = (await session.list_tools()).tools
    return [{"name": t.name, "description": t.description, "meta": t.meta} for t in tools]


class McpToolsConnector:
    name = "mcp"
    home_system = HOME
    owned_labels = ("Tool",)
    owned_crossings = ("READS", "PRODUCES", "REQUIRES")

    def extract(self) -> Snapshot:
        registries = {}
        for entry in SERVERS.split(","):
            server, url = entry.split("=", 1)
            registries[server] = (url, anyio.run(_list, url))
        return registries_to_snapshot(registries)
