"""Run a workflow as a stub agent, traced, optionally following ratified skills.

The workflow is a Serverless Workflow 1.0 document; its call tasks name MCP tools.
The runner plans first (the planner's `plan_context` tool), then calls each analytics
tool with the plan's id. With skills on, a ratified procedure for this workflow (an
Agent Skill whose scope covers the run) replaces the workflow's own tool order.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml
from opentelemetry.trace import SpanKind, Status, StatusCode

from connectors.workflows import DEFAULT_DIR as WORKFLOW_DIR

from . import client, skills, telemetry

ANALYTICS_MCP = os.environ.get("ANALYTICS_MCP_URL", "http://localhost:8000/mcp")
ANALYTICS_REGISTRY = os.environ.get("ANALYTICS_REGISTRY_URL", "http://localhost:8000/tools")
READS = "io.seam-graph/reads"
PLANNER_MCP = client.MCP_URL


@dataclass
class Run:
    agent: str
    workflow: str
    on_behalf_of: str | None
    intent: str
    conversation: str
    trace_id: str = ""
    plan: dict | None = None
    skill: str | None = None
    calls: list[dict] = field(default_factory=list)
    lineage: list[str] = field(default_factory=list)  # OpenLineage run ids emitted
    error: str | None = None


def call_tasks(workflow: str, directory: Path = WORKFLOW_DIR) -> list[tuple[str, str, str]]:
    """[(task, MCP server, tool)] for the workflow's call tasks, in order."""
    doc = yaml.safe_load((directory / f"{workflow}.sw.yaml").read_text())
    functions = (doc.get("use") or {}).get("functions", {})
    out = []
    for item in doc["do"]:
        ((name, body),) = item.items()
        if "call" in body:
            meta = (functions.get(body["call"]) or {}).get("metadata", {})
            out.append((name, meta["mcpServer"], meta["mcpTool"]))
    return out


def concepts_read(tools: list[str]) -> list[str]:
    """What the tools declare they read, from the analytics MCP registry."""
    registry = {t["name"]: t for t in httpx.get(ANALYTICS_REGISTRY, timeout=10).json()}
    return sorted({c for t in tools for c in registry.get(t, {}).get(READS, [])})


def run(agent: str, workflow: str, intent: str, *, on_behalf_of: str | None = None,
        use_skills: bool = False, trace_enabled: bool = True,
        skills_dir: Path | None = None, bearer: str | None = None,
        planner_route: str = "mcp", planner_url: str | None = None,
        decision_context: dict | None = None, lineage=None,
        attributes: dict | None = None, planner_tool: str | None = None) -> Run:  # fmt: skip
    """Run a workflow. Switches the demo turns: ``planner_route`` (mcp | http) and
    ``planner_url`` (direct or through a gateway), ``bearer`` (a token minted by RFC 8693
    or the agent on-behalf-of draft, or by an A2A hand-off), ``decision_context`` (which
    engines decide), ``lineage`` (an OpenLineage emitter, or None), ``planner_tool``
    (the planning tool's name as a gateway exposes it, e.g. Agent Router's prefix)."""
    tr = telemetry.tracer(trace_enabled)
    bearer = bearer or client.acting_token(agent, on_behalf_of)
    state = Run(agent, workflow, on_behalf_of, intent, f"conv-{uuid.uuid4()}")
    tasks = call_tasks(workflow)
    with tr.start_as_current_span(f"invoke_workflow {agent}", kind=SpanKind.INTERNAL, attributes={
        "gen_ai.operation.name": "invoke_workflow", "gen_ai.agent.name": agent,
        "gen_ai.agent.id": f"agent:{agent}", "gen_ai.conversation.id": state.conversation,
        "seam.workflow": workflow, "seam.intent": intent,
        "seam.on_behalf_of": on_behalf_of or "", "seam.mode":
            "delegated" if on_behalf_of else "autonomous", **(attributes or {}),
    }) as root:  # fmt: skip
        state.trace_id = format(root.get_span_context().trace_id, "032x")
        plan_task, *tool_tasks = tasks
        needed = concepts_read([t[2] for t in tool_tasks])
        if planner_route == "http":
            state.plan = _plan_http(tr, state, bearer, intent, needed, decision_context,
                                    planner_url)  # fmt: skip
        else:
            args = {"intent": intent, "concepts": needed}
            if decision_context:
                args["decision_context"] = decision_context
            state.plan = _call(tr, state, planner_tool or plan_task[2], plan_task[1],
                               planner_url or PLANNER_MCP, bearer, args)  # fmt: skip
        if state.plan is None:
            root.set_status(Status(StatusCode.ERROR, "planning failed"))
            telemetry.flush()
            return state
        plan_id = state.plan["planId"]
        root.set_attribute(telemetry.PLAN_ATTRIBUTE, plan_id)

        if use_skills:
            skill = skills.choose(skills.load(skills_dir), workflow=workflow, agent=agent,
                                  tenants=state.plan["filters"]["tenant_id"])  # fmt: skip
            if skill:
                state.skill = skill.name
                root.set_attribute("seam.skill", skill.name)
                tool_tasks = [(t, "seam-analytics", t) for t in skill.tools]
        for _task, server, tool in tool_tasks:
            result = _call(tr, state, tool, server, ANALYTICS_MCP, bearer, {"plan_id": plan_id})
            if lineage and result and result.get("asset"):
                state.lineage.append(lineage(state, tool, result))
        if any(c["status"] == "error" for c in state.calls):
            root.set_status(Status(StatusCode.ERROR, "a tool call failed"))
    telemetry.flush()
    return state


def _plan_http(tr, state: Run, bearer: str, intent: str, concepts: list[str],
               decision_context: dict | None, url: str | None) -> dict | None:  # fmt: skip
    """Plan over plain HTTP (POST /plan): the same span, minus the MCP attributes."""
    with tr.start_as_current_span("POST /plan", kind=SpanKind.CLIENT, attributes={
        "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "plan_context",
        "gen_ai.tool.call.id": f"call-{uuid.uuid4()}", "gen_ai.agent.name": state.agent,
        "seam.mcp.server": "seam-graph", "http.request.method": "POST"}) as span:  # fmt: skip
        try:
            plan = client.plan_http(bearer, intent, concepts=concepts,
                                    decision_context=decision_context, url=url)  # fmt: skip
        except RuntimeError as exc:
            span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
            state.calls.append({"tool": "plan_context", "status": "error", "error": str(exc)})
            state.error = str(exc)
            return None
        span.set_attribute(telemetry.PLAN_ATTRIBUTE, plan["planId"])
        state.calls.append({"tool": "plan_context", "status": "ok", "rows": None})
        return plan


def _call(tr, state: Run, exposed: str, server: str, url: str, bearer: str,
          args: dict) -> dict | None:  # fmt: skip
    """Call an MCP tool. ``exposed`` is its name at ``url`` (a gateway may prefix it,
    e.g. "seam-graph__plan_context"); spans and records keep the server's own name."""
    tool = exposed.rsplit("__", 1)[-1]
    call_id = f"call-{uuid.uuid4()}"
    attrs = {"mcp.method.name": "tools/call", "gen_ai.operation.name": "execute_tool",
             "gen_ai.tool.name": tool, "gen_ai.tool.call.id": call_id,
             "gen_ai.tool.type": "extension", "gen_ai.agent.name": state.agent,
             "gen_ai.conversation.id": state.conversation, "seam.mcp.server": server}  # fmt: skip
    if state.plan:
        attrs[telemetry.PLAN_ATTRIBUTE] = state.plan["planId"]
    with tr.start_as_current_span(f"tools/call {tool}", kind=SpanKind.CLIENT,
                                  attributes=attrs) as span:  # fmt: skip
        try:
            result = client.call_mcp(bearer, exposed, args, url)
        except RuntimeError as exc:
            span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
            span.set_attribute("error.type", "tool_error")
            state.calls.append({"tool": tool, "status": "error", "error": str(exc)[:200]})
            if tool == "plan_context":
                state.error = str(exc)
            return None
        if tool == "plan_context":
            span.set_attribute(telemetry.PLAN_ATTRIBUTE, result["planId"])
        rows = result.get("rowCount") if isinstance(result, dict) else None
        state.calls.append({"tool": tool, "status": "ok", "rows": rows})
        return result
