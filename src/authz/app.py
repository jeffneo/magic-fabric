"""AuthZEN Authorization API 1.0-shaped decision adapter.

The adapter asks the graph for resource attributes and context, then asks OpenFGA
(relationships) and OPA (attributes) for the decision. The graph supplies context; it
never decides. See ``authz.decision`` for the flow.

  POST /access/v1/evaluation    one decision
  POST /access/v1/evaluations   a batch (AuthZEN 1.0 evaluations, with defaults)

A bearer token, if sent, must belong to the request's subject: the agent's own token
when autonomous, or the RFC 8693 delegated token (sub = user, act = agent) when acting
on behalf of a user.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.concurrency import run_in_threadpool

from graph.driver import NEO4J_DATABASE
from graph.driver import driver as make_driver

from . import decision, tokens

OPENFGA_URL = os.environ.get("OPENFGA_URL", "http://localhost:8080")
OPA_URL = os.environ.get("OPA_URL", "http://localhost:8181")
PDP_BASE = os.environ.get("AUTHZEN_BASE_URL", "http://localhost:8001")

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["driver"] = make_driver()
    yield
    state["driver"].close()


app = FastAPI(title="seam-graph AuthZEN adapter", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    checks: dict[str, str] = {}
    for name, url in (("openfga", f"{OPENFGA_URL}/healthz"), ("opa", f"{OPA_URL}/health")):
        try:
            r = httpx.get(url, timeout=3)
            checks[name] = "ok" if r.is_success else f"http {r.status_code}"
        except httpx.HTTPError as exc:
            checks[name] = f"error: {exc.__class__.__name__}"
    try:
        state["driver"].verify_connectivity()
        checks["graph"] = "ok"
    except Exception as exc:  # noqa: BLE001 - report, don't crash the health check
        checks["graph"] = f"error: {exc.__class__.__name__}"
    status = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    return {"status": status, "checks": checks}


@app.get("/.well-known/authzen-configuration")
def configuration() -> dict:
    return {
        "policy_decision_point": PDP_BASE,
        "access_evaluation_endpoint": f"{PDP_BASE}/access/v1/evaluation",
        "access_evaluations_endpoint": f"{PDP_BASE}/access/v1/evaluations",
    }


def _authorize_caller(subject: dict, authorization: str | None) -> None:
    if not authorization:
        return
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "expected a bearer token")
    try:
        decision.check_token(subject, tokens.claims(authorization.split(" ", 1)[1]))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except Exception as exc:  # invalid or expired token
        raise HTTPException(401, f"invalid token: {exc}") from exc


def _token_subject(body: dict, authorization: str | None) -> dict:
    """Extension for gateways: subject {"type": "token"} means "the bearer of this
    request". The subject is read from the verified token's delegation chain."""
    if (body.get("subject") or {}).get("type") != "token":
        return body
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "subject type 'token' needs a bearer token")
    try:
        claims = tokens.claims(authorization.split(" ", 1)[1])
    except Exception as exc:
        raise HTTPException(401, f"invalid token: {exc}") from exc
    return body | {"subject": decision.subject_from_token(claims)}


@app.post("/access/v1/evaluation")
async def evaluation(body: dict, authorization: str | None = Header(default=None)) -> dict:
    body = _token_subject(body, authorization)
    _authorize_caller(body.get("subject") or {}, authorization)
    try:
        ev = await run_in_threadpool(decision.evaluate, body, driver=state["driver"],
                                     database=NEO4J_DATABASE)  # fmt: skip
    except decision.BadRequest as exc:
        raise HTTPException(400, str(exc)) from exc
    return ev.as_dict()


@app.post("/access/v1/evaluations")
async def evaluations(body: dict, authorization: str | None = Header(default=None)) -> dict:
    subjects = [e.get("subject") for e in body.get("evaluations") or [] if e.get("subject")]
    for subject in [body.get("subject"), *subjects]:
        if subject:
            _authorize_caller(subject, authorization)
    try:
        evs = await run_in_threadpool(decision.evaluate_many, body, driver=state["driver"],
                                      database=NEO4J_DATABASE)  # fmt: skip
    except decision.BadRequest as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"evaluations": [e.as_dict() for e in evs]}
