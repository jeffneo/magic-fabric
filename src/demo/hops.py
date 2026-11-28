"""Each swappable hop behind a small interface. Adding an implementation means adding an
entry here; nothing in the planner changes.

  Gateway         where the agent reaches the planner's MCP tools (and A2A peers)
  TokenIssuer     how the agent gets a token for its principal
  Hop table       which standard carried each hop of a run
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

from agent import client

from .options import AGENT, Options


@dataclass(frozen=True)
class Gateway:
    name: str
    planner_mcp_url: str
    planner_tool: str  # the planning tool's name as this gateway exposes it
    a2a_base: str  # where A2A peers are reached
    carries_a2a: bool
    standard: str
    health_url: str | None = None

    def check(self) -> None:
        if not self.health_url:
            return
        try:
            httpx.get(self.health_url, timeout=3)
        except httpx.HTTPError as exc:
            profile = self.name
            raise RuntimeError(f"{self.name} is not running: docker compose --profile "
                               f"{profile} up -d {profile}") from exc  # fmt: skip


AGENTS_URL = os.environ.get("AGENTS_URL", "http://localhost:9100")
GATEWAYS = {
    "none": Gateway("none", client.MCP_URL, "plan_context", AGENTS_URL, False,
                    "none: the agent calls the MCP server and A2A peers directly"),
    "agentgateway": Gateway(
        "agentgateway", os.environ.get("AGENTGATEWAY_MCP", "http://localhost:4000/mcp"),
        "plan_context", os.environ.get("AGENTGATEWAY_A2A", "http://localhost:4001"), True,
        "agentgateway: MCP and A2A proxy; asks the AuthZEN endpoint before each tool call",
        os.environ.get("AGENTGATEWAY_MCP", "http://localhost:4000/mcp")),
    "agent-router": Gateway(
        "agent-router", os.environ.get("AGENT_ROUTER_MCP", "http://localhost:1975/mcp"),
        "seam-graph__plan_context", AGENTS_URL, False,
        "Agent Router (Envoy AI Gateway): MCPRoute proxy that forwards the caller's own "
        "token; no A2A, no tool-level AuthZEN call",
        os.environ.get("AGENT_ROUTER_MCP", "http://localhost:1975/mcp")),
}  # fmt: skip


@dataclass(frozen=True)
class Token:
    bearer: str
    standard: str


def issue(opts: Options, agent: str = AGENT) -> Token:
    """The agent's token for this principal: its own (autonomous) or a delegated one."""
    if not opts.delegated:
        return Token(client.token(agent, "agent"),
                     "JWT, the agent's own credential (no delegation)")  # fmt: skip
    if opts.token == "obo":
        return Token(client.obo_token(agent, opts.user),
                     "IETF OAuth agent on-behalf-of draft (experimental): authorization "
                     "code with requested_actor + actor_token")  # fmt: skip
    return Token(client.acting_token(agent, opts.user),
                 "OAuth 2.0 Token Exchange (RFC 8693), act claim names the agent")  # fmt: skip


def hop_table(opts: Options, token: Token, result: dict) -> list[dict]:
    """[{hop, choice, standard}] for one run."""
    gw = GATEWAYS[opts.gateway]
    rows = []

    def row(hop: str, choice: str, standard: str) -> None:
        rows.append({"hop": hop, "choice": choice, "standard": standard})

    who = f"delegated to {opts.principal} ({opts.user})" if opts.delegated else "autonomous"
    row(
        "Principal",
        who,
        "OpenFGA relationships, intersected in the graph: host ∩ tenant ∩ "
        "process ∩ " + ("user ∩ " if opts.delegated else "") + "domain",
    )
    row("Delegation token", opts.token if opts.delegated else "agent token", token.standard)
    if opts.route == "mcp":
        row("Agent → planner", "mcp", f"MCP tools/call {gw.planner_tool} (streamable HTTP)")
    else:
        row("Agent → planner", "http", "HTTP POST /plan with the bearer token")
    if opts.route == "http" and opts.gateway != "none":
        gw_std = f"{gw.name}: not on the planner path (the HTTP route goes direct)"
    else:
        gw_std = gw.standard
    row("Gateway", opts.gateway, gw_std)
    engines = " + ".join({"openfga": "OpenFGA", "opa": "OPA (Rego)"}[e] for e in opts.engine_list)
    row(
        "Decision behind AuthZEN",
        opts.engines,
        f"AuthZEN Authorization API 1.0 → {engines}"
        + (" (both must permit)" if opts.engines == "both" else ""),
    )
    row(
        "Agent → tools",
        "mcp",
        "MCP (analytics server); enforcement at the source: "
        "Postgres row-level security, Trino OPA plugin with the caller's token",
    )
    if opts.a2a == "none":
        row("Agent → agent", "none", "—")
    else:
        target = "a_settlement_ops" if opts.a2a == "delegate" else "human review queue"
        via = (
            f"through {gw.name}"
            if gw.carries_a2a
            else "direct" + (f" ({gw.name} does not proxy A2A)" if opts.gateway != "none" else "")
        )
        extra = (
            ", token exchanged again (RFC 8693 act chain grows)"
            if opts.a2a == "delegate"
            else ", task waits in TASK_STATE_INPUT_REQUIRED"
        )
        row("Agent → agent", opts.a2a, f"A2A 1.0 SendMessage → {target}, {via}{extra}")
    row(
        "Telemetry",
        "on" if opts.telemetry else "off",
        "OpenTelemetry GenAI spans → collector → Episode" if opts.telemetry else "—",
    )
    row(
        "Lineage",
        "on" if opts.lineage else "off",
        "OpenLineage run events → DataHub" if opts.lineage else "—",
    )
    row(
        "Procedures",
        "on" if opts.skills else "off",
        ("Agent Skills (SKILL.md): " + (result.get("skill") or "no skill covered this run"))
        if opts.skills
        else "—",
    )
    row(
        "Semantic exchange",
        "on" if opts.exchange else "off",
        "Apache Ossie YAML (core 0.3.0.dev0)" if opts.exchange else "—",
    )
    return rows
