"""The planner's HTTP interface.

  POST /plan                   principal token + intent -> persisted ContextPlan
  GET  /plans/{plan_id}/explain   why the plan says what it says, and drift since

The bearer token decides who is asking: an agent's own token (autonomous) or an RFC
8693 delegated token (on behalf of a user). The planner presents the same token to the
AuthZEN adapter for every decision, so nothing is decided on a shared identity.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from authz import tokens
from graph.driver import NEO4J_DATABASE
from graph.driver import driver as make_driver

from . import plan as planner

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["driver"] = make_driver()
    yield
    state["driver"].close()


app = FastAPI(title="seam-graph context planner", lifespan=lifespan)


class PlanBody(BaseModel):
    intent: str
    jurisdiction: str | None = None
    concepts: list[str] = []
    decision_context: dict = {}  # forwarded to AuthZEN, e.g. {"engines": ["opa"]}


def principals_from(authorization: str | None) -> tuple[str, list[str], str | None, str]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "a bearer token is required")
    token = authorization.split(" ", 1)[1]
    try:
        agent, via, user = tokens.acting_chain(token)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(401, f"invalid token: {exc}") from exc
    return agent, via, user, token


@app.get("/health")
def health() -> dict:
    state["driver"].verify_connectivity()
    return {"status": "ok"}


@app.post("/plan")
async def make_plan(body: PlanBody, authorization: str | None = Header(default=None)) -> dict:
    agent, via, user, token = principals_from(authorization)
    req = planner.PlanRequest(body.intent, agent, user, body.jurisdiction, tuple(body.concepts),
                              tuple(via), tuple(body.decision_context.items()))  # fmt: skip
    try:
        return await run_in_threadpool(planner.plan, state["driver"], NEO4J_DATABASE, req,
                                       decide=planner.http_decider(token))  # fmt: skip
    except planner.PlanRefused as exc:
        raise HTTPException(403, str(exc)) from exc


@app.get("/plans/{plan_id}/explain")
async def explain(plan_id: str, authorization: str | None = Header(default=None)) -> dict:
    principals_from(authorization)
    try:
        return await run_in_threadpool(planner.explain, state["driver"], NEO4J_DATABASE, plan_id)
    except planner.PlanRefused as exc:
        raise HTTPException(404, str(exc)) from exc
