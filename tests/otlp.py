"""Build OTLP/JSON trace lines shaped like the collector's file exporter output."""

from __future__ import annotations

import json
import secrets


def _attr(k: str, v) -> dict:
    return {"key": k, "value": {"stringValue": str(v)}}


def trace_line(*, agent: str, plan_id: str | None, tools: list[str], ok: list[bool] | None = None,
               on_behalf_of: str | None = None, workflow: str = "portfolio-review",
               start_ns: int = 1_764_000_000_000_000_000) -> tuple[str, str]:  # fmt: skip
    """(trace id, one JSON line): an invoke_workflow root and a tools/call span per tool."""
    trace_id, root_id = secrets.token_hex(16), secrets.token_hex(8)
    ok = ok or [True] * len(tools)
    root_attrs = [_attr("gen_ai.operation.name", "invoke_workflow"),
                  _attr("gen_ai.agent.name", agent), _attr("seam.workflow", workflow),
                  _attr("seam.intent", "test run"),
                  _attr("seam.mode", "delegated" if on_behalf_of else "autonomous")]  # fmt: skip
    if on_behalf_of:
        root_attrs.append(_attr("seam.on_behalf_of", on_behalf_of))
    if plan_id:
        root_attrs.append(_attr("context_plan.id", plan_id))
    spans = [{"traceId": trace_id, "spanId": root_id, "name": f"invoke_workflow {agent}",
              "startTimeUnixNano": str(start_ns), "endTimeUnixNano": str(start_ns + 10**9),
              "attributes": root_attrs,
              "status": {} if all(ok) else {"code": 2}}]  # fmt: skip
    for i, (tool, good) in enumerate(zip(["plan_context", *tools], [True, *ok], strict=True)):
        server = "seam-graph" if tool == "plan_context" else "seam-analytics"
        spans.append({
            "traceId": trace_id, "spanId": secrets.token_hex(8), "parentSpanId": root_id,
            "name": f"tools/call {tool}", "startTimeUnixNano": str(start_ns + (i + 1) * 10**7),
            "endTimeUnixNano": str(start_ns + (i + 2) * 10**7),
            "attributes": [_attr("gen_ai.operation.name", "execute_tool"),
                           _attr("gen_ai.tool.name", tool), _attr("mcp.method.name", "tools/call"),
                           _attr("seam.mcp.server", server)]
                          + ([_attr("context_plan.id", plan_id)] if plan_id else []),
            "status": {} if good else {"code": 2},
        })  # fmt: skip
    doc = {"resourceSpans": [{"resource": {"attributes": [_attr("service.name", "seam-agents")]},
                              "scopeSpans": [{"spans": spans}]}]}  # fmt: skip
    return trace_id, json.dumps(doc)
