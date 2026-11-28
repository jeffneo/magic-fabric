"""The stub agents' A2A presence (A2A 1.0, JSON-RPC binding).

  GET  /agents                                     the agents hosted here
  GET  /{agent_id}/.well-known/agent-card.json     an agent's A2A card
  POST /{agent_id}/a2a                             SendMessage, GetTask (JSON-RPC)
  GET  /queues/human-review/.well-known/agent-card.json
  POST /queues/human-review/a2a                    SendMessage, GetTask, ListTasks

Taking delegated work: the receiving agent exchanges the caller's token for its own
(RFC 8693; the act chain grows, so the planner sees every agent in the chain and
intersects their ceilings), then runs its workflow. The planner refuses a hop the
agents' cards do not allow (MAY_DELEGATE_TO). Nothing here decides access.

The human review queue is an A2A endpoint whose tasks wait for a person
(TASK_STATE_INPUT_REQUIRED). It is not an agent principal and has no governance
extension, so the graph does not mirror it as an Agent.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.concurrency import run_in_threadpool

from authz import tokens
from seed.scenario import load_scenario

from . import client
from .cards import PUBLIC_BASE, card

app = FastAPI(title="seam-graph stub agents")
_AGENTS = {a["id"]: a for a in load_scenario()["agents"]}
# Which workflow an agent runs for each skill on its card.
_WORKFLOW_FOR_SKILL = {"portfolio_insight": "portfolio-review",
                       "settlement_monitoring": "settlement-triage"}  # fmt: skip
QUEUE = "human-review"
_tasks: dict[str, dict] = {}
_queue: list[str] = []


def queue_card(base: str = PUBLIC_BASE) -> dict:
    return {
        "name": "Human review queue",
        "description": "Work handed to a person for review. Tasks wait for their decision.",
        "version": "0.1.0",
        "provider": {"organization": "Seam graph prototype", "url": base},
        "supportedInterfaces": [{"url": f"{base}/queues/{QUEUE}/a2a",
                                 "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["application/json"],
        "skills": [{"id": "review", "name": "Human review",
                    "description": "A person reviews a plan or result before it is used.",
                    "tags": ["review", "human-in-the-loop"]}],
    }  # fmt: skip


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "agents": sorted(_AGENTS), "queues": [QUEUE]}


@app.get("/agents")
def agents() -> list[dict]:
    return [{"id": a, "card": f"{PUBLIC_BASE}/{a}/.well-known/agent-card.json"}
            for a in sorted(_AGENTS)]  # fmt: skip


@app.get("/{agent_id}/.well-known/agent-card.json")
def agent_card(agent_id: str) -> dict:
    if agent_id not in _AGENTS:
        raise HTTPException(404, f"no agent {agent_id}")
    return card(_AGENTS[agent_id])


@app.get(f"/queues/{QUEUE}/.well-known/agent-card.json")
def human_queue_card() -> dict:
    return queue_card()


def _rpc_error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _task(state: str, text: str, data: dict | None = None, context: str | None = None) -> dict:
    task = {
        "id": f"task-{uuid.uuid4()}", "contextId": context or f"ctx-{uuid.uuid4()}",
        "status": {"state": state, "timestamp": datetime.now(UTC).isoformat(),
                   "message": {"role": "ROLE_AGENT", "messageId": f"msg-{uuid.uuid4()}",
                               "parts": [{"text": text}]}},
        "artifacts": ([{"artifactId": f"art-{uuid.uuid4()}", "name": "result",
                        "parts": [{"data": data}]}] if data else []),
    }  # fmt: skip
    _tasks[task["id"]] = task
    return task


def _caller(authorization: str | None) -> tuple[str, dict]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise PermissionError("a bearer token is required")
    token = authorization.split(" ", 1)[1]
    return token, tokens.claims(token)


def _parts(params: dict) -> tuple[str, dict]:
    parts = (params.get("message") or {}).get("parts", [])
    text = next((p["text"] for p in parts if "text" in p), "")
    data = next((p["data"] for p in parts if "data" in p), {})
    return text, data


def _delegated_run(agent_id: str, caller_token: str, text: str, data: dict) -> dict:
    """The receiving agent takes the work on: exchange tokens, then run its workflow."""
    from .runner import run  # imported here: the runner pulls in OpenTelemetry

    own = client.token(agent_id, "agent")
    bearer = client.exchange(caller_token, own)
    skill = data.get("skill") or _AGENTS[agent_id]["skills"][0]["id"]
    workflow = _WORKFLOW_FOR_SKILL[skill]
    agents, user = tokens.chain_of(tokens.claims(bearer))
    out = run(agent_id, workflow, text, on_behalf_of=user, bearer=bearer,
              decision_context=data.get("decisionContext"),
              trace_enabled=data.get("telemetry", True),
              attributes={"seam.delegated_from_trace": data.get("traceId", ""),
                          "seam.a2a.chain": ",".join(reversed(agents))})  # fmt: skip
    result = {"agent": agent_id, "workflow": workflow, "chain": list(reversed(agents)),
              "onBehalfOf": user, "traceId": out.trace_id,
              "planId": (out.plan or {}).get("planId"), "calls": out.calls}  # fmt: skip
    if out.plan:
        result["scope"] = {k: out.plan["scope"][k] for k in ("mandates", "tenants", "domains")}
        result["concepts"] = [(c["name"], c["status"]) for c in out.plan["concepts"]]
    if out.error:
        return _task("TASK_STATE_FAILED", out.error, result)
    return _task("TASK_STATE_COMPLETED", f"{agent_id} ran {workflow}", result)


@app.post("/{agent_id}/a2a")
async def agent_rpc(agent_id: str, body: dict,
                    authorization: str | None = Header(default=None)) -> dict:  # fmt: skip
    rid, method, params = body.get("id"), body.get("method"), body.get("params") or {}
    if agent_id not in _AGENTS:
        return _rpc_error(rid, -32001, f"no agent {agent_id}")
    try:
        caller_token, _ = _caller(authorization)
    except Exception as exc:
        return _rpc_error(rid, -32005, f"unauthenticated: {exc}")
    if method == "SendMessage":
        text, data = _parts(params)
        task = await run_in_threadpool(_delegated_run, agent_id, caller_token, text, data)
        return {"jsonrpc": "2.0", "id": rid, "result": {"task": task}}
    if method == "GetTask":
        task = _tasks.get(params.get("id", ""))
        if not task:
            return _rpc_error(rid, -32001, "task not found")
        return {"jsonrpc": "2.0", "id": rid, "result": task}
    return _rpc_error(rid, -32601, f"method {method} not supported")


@app.post(f"/queues/{QUEUE}/a2a")
async def queue_rpc(body: dict, authorization: str | None = Header(default=None)) -> dict:
    rid, method, params = body.get("id"), body.get("method"), body.get("params") or {}
    try:
        _, claims = _caller(authorization)
    except Exception as exc:
        return _rpc_error(rid, -32005, f"unauthenticated: {exc}")
    if method == "SendMessage":
        text, data = _parts(params)
        agents, user = tokens.chain_of(claims)
        record = {"request": text, "handedOffBy": agents, "onBehalfOf": user, **data}
        task = _task("TASK_STATE_INPUT_REQUIRED", "Waiting for a person to review.", record)
        _queue.append(task["id"])
        return {"jsonrpc": "2.0", "id": rid, "result": {"task": task}}
    if method == "GetTask":
        task = _tasks.get(params.get("id", ""))
        return ({"jsonrpc": "2.0", "id": rid, "result": task} if task
                else _rpc_error(rid, -32001, "task not found"))  # fmt: skip
    if method == "ListTasks":
        return {"jsonrpc": "2.0", "id": rid,
                "result": {"tasks": [_tasks[t] for t in _queue]}}  # fmt: skip
    return _rpc_error(rid, -32601, f"method {method} not supported")
