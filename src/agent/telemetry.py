"""OpenTelemetry for the stub agents, following the GenAI and MCP semantic conventions.

  root      `invoke_workflow {agent}`  INTERNAL  gen_ai.operation.name=invoke_workflow
            (the application defines the control flow: a Serverless Workflow)
  per call  `tools/call {tool}`        CLIENT    mcp.method.name=tools/call,
            gen_ai.operation.name=execute_tool, gen_ai.tool.name, gen_ai.tool.call.id
Every span also carries `context_plan.id`, which links the trace to the recorded plan.
Spans go over OTLP/HTTP to the collector, which writes JSON files for ingestion.
"""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

OTLP_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
PLAN_ATTRIBUTE = "context_plan.id"
_provider: TracerProvider | None = None


def tracer(enabled: bool = True) -> trace.Tracer:
    global _provider
    if not enabled:
        return trace.NoOpTracer()
    if _provider is None:
        _provider = TracerProvider(resource=Resource.create({
            "service.name": "seam-agents", "service.namespace": "seam-graph"}))  # fmt: skip
        _provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{OTLP_ENDPOINT}/v1/traces"))
        )
    return _provider.get_tracer("seam_graph.agent")


def flush() -> None:
    if _provider is not None:
        _provider.force_flush()
