"""OpenLineage emitter: the agents' data reads, as lineage events DataHub ingests.

Each tool call that read an asset becomes one OpenLineage run (START, then COMPLETE) for
a job ``<workflow>.<agent>.<tool>`` with the asset as its input dataset. DataHub makes the
first segment the DataFlow, so each workflow is one flow and each agent's tool a job. Dataset names
follow OpenLineage naming: ``trino://trino:8443`` + ``catalog.schema.table`` for Trino
(the virtual views and the lakehouse), ``postgres://postgres:5432`` + ``db.schema.table``
for ops. DataHub maps those to the same dataset URNs its own ingestion created.

A custom run facet carries the plan id and trace id, so a lineage run in DataHub leads
back to the ContextPlan in the graph and the trace that became an Episode.

The emitter sits behind ``Emitter.__call__(state, tool, result) -> runId``: the runner
does not know or care whether lineage is on (pass None to turn it off).
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import httpx

URL = os.environ.get("OPENLINEAGE_URL", "http://localhost:8085/openapi/openlineage/api/v1/lineage")
PRODUCER = "https://github.com/seam-graph/prototype/agents"
SCHEMA = "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent"
FACET = "https://openlineage.io/spec/facets/1-0-0/{}.json#/$defs/{}"
JOB_NAMESPACE = "seam-graph-agents"
TRINO = "trino://trino:8443"
POSTGRES = "postgres://postgres:5432"


def dataset(asset: str) -> dict:
    """An asset name from a plan as an OpenLineage dataset (namespace + name)."""
    return {"namespace": POSTGRES if asset.startswith("ops.") else TRINO, "name": asset}


def events(agent: str, workflow: str, tool: str, asset: str, *, plan_id: str,
           trace_id: str, on_behalf_of: str | None = None,
           run_id: str | None = None, now: datetime | None = None) -> list[dict]:  # fmt: skip
    """START and COMPLETE events for one read. Pure, so it is testable without DataHub."""
    run_id = run_id or str(uuid.uuid4())
    now = now or datetime.now(UTC)
    job = {
        "namespace": JOB_NAMESPACE, "name": f"{workflow}.{agent}.{tool}",
        "facets": {"jobType": {
            "_producer": PRODUCER, "_schemaURL": FACET.format("JobTypeJobFacet", "JobTypeJobFacet"),
            "processingType": "BATCH", "integration": "SEAM_GRAPH", "jobType": "AGENT_TOOL"}},
    }  # fmt: skip
    run = {
        "runId": run_id,
        "facets": {
            "processing_engine": {
                "_producer": PRODUCER,
                "_schemaURL": FACET.format("ProcessingEngineRunFacet", "ProcessingEngineRunFacet"),
                "name": JOB_NAMESPACE, "version": "0.1.0"},
            "seam_graph": {
                "_producer": PRODUCER, "_schemaURL": f"{PRODUCER}/facets/seam_graph.json",
                "planId": plan_id, "traceId": trace_id, "agent": agent,
                "onBehalfOf": on_behalf_of or ""},
        },
    }  # fmt: skip
    base = {"producer": PRODUCER, "schemaURL": SCHEMA, "job": job, "run": run,
            "inputs": [dataset(asset)], "outputs": []}  # fmt: skip
    return [{**base, "eventType": "START", "eventTime": now.isoformat()},
            {**base, "eventType": "COMPLETE", "eventTime": now.isoformat()}]  # fmt: skip


def dataset_urn(asset: str, env: str = "DEV") -> str:
    """The DataHub URN DataHub mints for this asset's OpenLineage dataset."""
    platform = "postgres" if asset.startswith("ops.") else "trino"
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform},{asset},{env})"


def job_urn(agent: str, workflow: str, tool: str) -> str:
    flow = f"urn:li:dataFlow:({JOB_NAMESPACE},{workflow},dev)"
    return f"urn:li:dataJob:({flow},{workflow}.{agent}.{tool})"


class Emitter:
    """Posts each read to DataHub's OpenLineage endpoint; returns the run id."""

    def __init__(self, url: str = URL, token: str | None = None):
        self.url = url
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.emitted: list[dict] = []

    def __call__(self, state, tool: str, result: dict) -> str:
        evs = events(state.agent, state.workflow, tool, result["asset"],
                     plan_id=result.get("planId") or (state.plan or {}).get("planId", ""),
                     trace_id=state.trace_id, on_behalf_of=state.on_behalf_of)  # fmt: skip
        for ev in evs:
            httpx.post(self.url, json=ev, headers=self.headers, timeout=30).raise_for_status()
        run_id = evs[0]["run"]["runId"]
        self.emitted.append({"runId": run_id, "tool": tool, "asset": result["asset"],
                             "job": job_urn(state.agent, state.workflow, tool),
                             "dataset": dataset_urn(result["asset"])})  # fmt: skip
        return run_id
