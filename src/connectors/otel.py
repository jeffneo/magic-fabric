"""OpenTelemetry trace files -> Episode mirror nodes (episodic memory).

The collector writes OTLP/JSON lines (ExportTraceServiceRequest) to data/traces. Each
trace whose root span is an agent or workflow invocation (GenAI conventions:
gen_ai.operation.name = invoke_workflow | invoke_agent) and carries `context_plan.id`
becomes an Episode:

  (:Episode {traceId, agent, onBehalfOf, intent, workflow, status, toolCalls, ...})
  (:Episode)-[:FOLLOWED]->(:ContextPlan)    via the context_plan.id span attribute
  (:Episode)-[:USED {calls, errors}]->(:Tool)   observed, from the tools/call spans

Episodes are history: this connector never retires them, even when old trace files
are rotated away. Results of tool calls are not recorded (models, not instances).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from . import mcp_tools
from .base import Snapshot

HOME = "otel"
REPO_ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = Path(os.environ.get("TRACE_DIR", REPO_ROOT / "data" / "traces"))
ROOT_OPERATIONS = {"invoke_workflow", "invoke_agent"}
PLAN_ATTRIBUTE = "context_plan.id"


def episode_uid(trace_id: str) -> str:
    return f"{HOME}:trace/{trace_id}"


def _value(v: dict):
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:
        return int(v["intValue"])
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values", [])]
    return None


def _attrs(span: dict) -> dict:
    return {a["key"]: _value(a.get("value", {})) for a in span.get("attributes", [])}


def _iso(nanos: str | int) -> str:
    return datetime.fromtimestamp(int(nanos) / 1e9, UTC).isoformat()


def spans_from_lines(lines: list[str]) -> list[dict]:
    """Spans from OTLP/JSON lines. A line that does not decode is one the collector is
    still writing: it is skipped now and read whole on the next sync."""
    spans = []
    for line in lines:
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except json.JSONDecodeError:
            continue
        for rs in doc.get("resourceSpans", []):
            for ss in rs.get("scopeSpans", []):
                spans.extend(ss.get("spans", []))
    return spans


def spans_to_snapshot(spans: list[dict]) -> Snapshot:
    snap = Snapshot()
    by_trace: dict[str, list[dict]] = defaultdict(list)
    for s in spans:
        by_trace[s["traceId"]].append(s)
    for trace_id, group in sorted(by_trace.items()):
        roots = [s for s in group if not s.get("parentSpanId")
                 and _attrs(s).get("gen_ai.operation.name") in ROOT_OPERATIONS]  # fmt: skip
        if not roots:
            continue
        root = roots[0]
        ra = _attrs(root)
        plan_id = ra.get(PLAN_ATTRIBUTE)
        if not plan_id:
            continue  # a run that never got a plan is not an episode of governed work
        calls = [s for s in group if _attrs(s).get("gen_ai.operation.name") == "execute_tool"]
        calls.sort(key=lambda s: int(s["startTimeUnixNano"]))
        tool_calls, used = [], defaultdict(lambda: {"calls": 0, "errors": 0, "server": ""})
        for c in calls:
            a = _attrs(c)
            ok = (c.get("status") or {}).get("code", 0) != 2
            tool_calls.append(f"{a['gen_ai.tool.name']}:{'ok' if ok else 'error'}")
            u = used[(a.get("seam.mcp.server", ""), a["gen_ai.tool.name"])]
            u["calls"] += 1
            u["errors"] += 0 if ok else 1
        status = "error" if (root.get("status") or {}).get("code", 0) == 2 else "ok"
        started, ended = int(root["startTimeUnixNano"]), int(root["endTimeUnixNano"])
        uid = episode_uid(trace_id)
        snap.node("Episode", uid, HOME, trace_id, {
            "traceId": trace_id, "agent": ra.get("gen_ai.agent.name", ""),
            "onBehalfOf": ra.get("seam.on_behalf_of") or None, "mode": ra.get("seam.mode", ""),
            "intent": ra.get("seam.intent", ""), "workflow": ra.get("seam.workflow", ""),
            "conversation": ra.get("gen_ai.conversation.id", ""), "planId": plan_id,
            "skill": ra.get("seam.skill") or None, "status": status,
            "startedAt": _iso(started), "endedAt": _iso(ended),
            "durationMs": round((ended - started) / 1e6, 1), "toolCalls": tool_calls,
        })  # fmt: skip
        snap.cross("FOLLOWED", "Episode", uid, "ContextPlan", plan_id, method="observed")
        for (server, tool), u in sorted(used.items()):
            if server:
                counts = {"calls": u["calls"], "errors": u["errors"]}
                snap.cross("USED", "Episode", uid, "Tool", mcp_tools.tool_uid(server, tool),
                           counts, method="observed")  # fmt: skip
    return snap


class OtelConnector:
    name = "otel"
    home_system = HOME
    owned_labels: tuple[str, ...] = ()  # episodes are history: never retired
    owned_crossings: tuple[str, ...] = ()

    def __init__(self, directory: Path = TRACE_DIR):
        self.directory = directory

    def extract(self) -> Snapshot:
        lines: list[str] = []
        for p in sorted(self.directory.glob("*.jsonl*")):
            lines += p.read_text().splitlines()
        return spans_to_snapshot(spans_from_lines(lines))
