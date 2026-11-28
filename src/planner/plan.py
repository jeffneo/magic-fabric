"""The context planner: a principal and an intent in, a scoped context plan out.

Traversal 1 of CLAUDE.md, at one instant (the plan's ``asOf``):

  request -> agent -> mode (from its A2A card)
          -> effective scope: host ∩ tenant ∩ process ∩ user (if delegated) ∩ domain
          -> concepts the intent names, kept if their domain is in scope
          -> an access decision per concept (AuthZEN: OpenFGA and OPA decide)
          -> certified, currently valid BOUND_TO -> asset -> native asset -> source
             -> jurisdiction, plus asset -> data class -> governing PolicyRef
          -> sources ranked by authority, freshness, latency and custody
          -> certified knowledge about those concepts whose scope covers the request

The plan is persisted (Request, ContextPlan, SELECTED, APPLIED) so it can be audited.
It never fetches data and never decides access: sources execute the plan and enforce
their own policies; the mandate and tenant filters are a pre-filter for them.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from neo4j import Driver

from authz import context as graph_context
from authz import decision as authz_decision
from connectors.a2a import agent_uid
from graph import queries
from memory import knowledge as memory_knowledge

from . import intent as intents
from . import ranking
from .entitlement import effective_scope, path_steps, principal_uid

Decider = Callable[[dict], dict]
AUTHZEN_URL = os.environ.get("AUTHZEN_URL", "http://localhost:8001")


class PlanRefused(Exception):
    pass


@dataclass(frozen=True)
class PlanRequest:
    intent: str
    agent: str
    user: str | None = None
    jurisdiction: str | None = None  # custody preference, e.g. "US"
    # Concepts asked for explicitly (uids), on top of what the intent text names: a
    # workflow plans for every concept its tools read.
    concepts: tuple[str, ...] = ()
    # Agents earlier in an A2A delegation chain, nearest first (the acting agent took the
    # work from via[0], which took it from via[1], ...). Read from the token's act chain.
    via: tuple[str, ...] = ()
    # Opaque options forwarded to every AuthZEN request's context (e.g. which engines
    # decide). The planner neither reads nor depends on them.
    decision_context: tuple[tuple[str, object], ...] = ()


def http_decider(token: str | None, url: str = AUTHZEN_URL) -> Decider:
    """Ask the AuthZEN adapter over HTTP, presenting the caller's own token."""

    def decide(req: dict) -> dict:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        r = httpx.post(f"{url}/access/v1/evaluation", json=req, headers=headers, timeout=30)
        r.raise_for_status()
        return r.json()

    return decide


def local_decider(driver: Driver, database: str, at: datetime) -> Decider:
    """The same decision flow, in-process (tests, or a planner embedded with the PDP)."""

    def decide(req: dict) -> dict:
        return authz_decision.evaluate(req, driver=driver, database=database, at=at).as_dict()

    return decide


def _rows(session, name: str, **params) -> list:
    return list(session.run(queries.load(name), **params))


def plan(driver: Driver, database: str, req: PlanRequest, *, decide: Decider,
         at: datetime | None = None, persist: bool = True) -> dict:  # fmt: skip
    at = at or datetime.now(UTC)
    mode = "delegated" if req.user else "autonomous"
    plan_id, request_id = f"plan:{uuid.uuid4()}", f"request:{uuid.uuid4()}"

    with driver.session(database=database) as s:
        modes = {r["mode"] for r in _rows(s, "plan_agent_modes", agent=agent_uid(req.agent),
                                           at=at)}  # fmt: skip
    if not modes:
        raise PlanRefused(f"unknown agent {req.agent!r} (no A2A card in the graph)")
    if mode not in modes:
        raise PlanRefused(f"{req.agent} may act {sorted(modes)}, not {mode}")
    if req.via:
        # The chain runs from the agent that started to the one acting now.
        chain = [agent_uid(a) for a in reversed(req.via)] + [agent_uid(req.agent)]
        with driver.session(database=database) as s:
            hops = [r.data() for r in _rows(s, "plan_delegation", chain=chain, at=at)]
        refused = [h for h in hops if not h["allowed"]]
        if refused:
            raise PlanRefused(f"{refused[0]['from'].split(':')[-1]} may not delegate to "
                              f"{refused[0]['to'].split(':')[-1]}")  # fmt: skip

    # Intent -> concepts (deterministic), then the scope for the domains they touch.
    vocab = intents.vocabulary(driver, database, at)
    matches = intents.classify(req.intent, vocab)
    domain_of = {t.concept: t.domain for t in vocab}
    named = {m.concept for m in matches}
    for uid in req.concepts:
        if uid not in domain_of:
            raise PlanRefused(f"unknown concept {uid!r}")
        if uid not in named:
            matches.append(intents.Match(uid, domain_of[uid], uid, "requested"))
    matches.sort(key=lambda m: m.concept)
    historical = intents.is_historical(req.intent)
    scope = effective_scope(driver, database, agent=req.agent, user=req.user,
                            domains=sorted({m.domain for m in matches}), via=list(req.via),
                            at=at)  # fmt: skip

    subject: dict = {"type": "agent", "id": req.agent, "properties": {}}
    if req.via:
        subject["properties"]["via"] = list(req.via)
    if req.user:
        subject["properties"]["on_behalf_of"] = {"type": "user", "id": req.user}
    extra_context = dict(req.decision_context)

    concepts, selected, applied, gaps = [], [], [], []
    for m in matches:
        entry = {"uid": m.concept, "name": m.concept.split("/")[-1], "domain": m.domain,
                 "matchedBy": {"term": m.term, "kind": m.kind}}  # fmt: skip
        concepts.append(entry)
        if m.domain not in scope.domains:
            entry["status"] = "out_of_scope"
            entry["reason"] = f"domain {m.domain} is not in the effective scope"
            continue

        ev = decide({"subject": subject, "action": {"name": "read"},
                     "resource": {"type": "concept", "id": m.concept},
                     "context": {"at": at.isoformat()} | extra_context})  # fmt: skip
        entry["decision"] = {"allowed": ev["decision"], "reason": ev["context"]["reason"]}
        for t in ev["context"].get("trace", []):
            if t.get("applicable"):
                applied.append({"policy": t["policy"], "engine": t["engine"],
                                "principal": t["principal"], "concept": m.concept,
                                "decision": "allow" if t["allowed"] else "deny"})  # fmt: skip
        if not ev["decision"]:
            entry["status"] = "denied"
            continue

        with driver.session(database=database) as s:
            bindings = [dict(r) for r in _rows(s, "plan_bindings", concept=m.concept, at=at)]
        if not bindings:
            entry["status"] = "no_certified_source"
            gaps.append(f"{entry['name']}: no certified binding at {at.isoformat()}")
            continue
        for b in bindings:
            b["path"] = path_steps(b.pop("hp"))
            res = graph_context.asset(driver, database, b["asset"], at)
            b["dataClasses"] = res["dataClasses"]
            with driver.session(database=database) as s:
                rows = _rows(s, "dataclass_policies", classes=res["dataClasses"], at=at)
            b["policies"] = [r["policy"] for r in rows]
        ranked = ranking.rank(bindings, historical=historical, jurisdiction=req.jurisdiction)
        for b in ranked:
            b["selected"] = b["rank"] == 1
        entry["status"] = "included"
        entry["bindings"] = ranked
        top = ranked[0]
        selected.append({
            "concept": m.concept, "assetUid": top["assetUid"], "rank": 1,
            "route": top["route"], "cid": top["cid"], "score": top["score"],
        })  # fmt: skip

    included = {c["uid"] for c in concepts if c.get("status") == "included"}
    known = memory_knowledge.for_plan(driver, database, concepts=included, agent=req.agent,
                                      user=req.user, tenants=scope.tenants, at=at)  # fmt: skip
    knowledge = [{"uid": k["uid"], "kind": k["kind"], "statement": k["statement"],
                  "procedure": k["procedure"], "workflow": k["workflow"], "scope": k["scope"],
                  "ratifiedBy": k["ratifiedBy"], "candidate": k["candidate"]}
                 for k in known]  # fmt: skip

    body = {
        "planId": plan_id, "requestId": request_id, "asOf": at.isoformat(),
        "intent": req.intent, "historical": historical, "mode": mode,
        "agent": req.agent, "onBehalfOf": req.user, "via": list(req.via),
        "decisionContext": extra_context,
        "scope": scope.as_dict(),
        "filters": {"mandate_id": scope.mandates, "tenant_id": scope.tenants},
        "concepts": concepts,
        "selected": [{"concept": x["concept"], "asset": next(
            b["asset"] for c in concepts for b in c.get("bindings", [])
            if b["cid"] == x["cid"]), "route": x["route"], "bindingCid": x["cid"]}
            for x in selected],
        "policies": applied,
        "knowledge": knowledge,
        "gaps": gaps,
    }  # fmt: skip
    if persist:
        with driver.session(database=database) as s:
            s.run(queries.load("plan_persist"), requestId=request_id, planId=plan_id,
                  intent=req.intent, at=at, mode=mode,
                  principals=[principal_uid("agent", req.agent)]
                  + [principal_uid("agent", a) for a in req.via]
                  + ([principal_uid("user", req.user)] if req.user else []),
                  viaUids=[agent_uid(a) for a in req.via],
                  agentUid=agent_uid(req.agent),
                  userUid=principal_uid("user", req.user) if req.user else None,
                  body=json.dumps(body, default=str), concepts=[c["uid"] for c in concepts],
                  mandates=scope.mandates, tenants=scope.tenants, domains=scope.domains,
                  selected=selected, applied=applied,
                  knowledge=[k["uid"] for k in knowledge]).consume()  # fmt: skip
    return body


def explain(driver: Driver, database: str, plan_id: str, *, now: datetime | None = None) -> dict:
    """A persisted plan, why it says what it says, and what has changed since."""
    now = now or datetime.now(UTC)
    with driver.session(database=database) as s:
        rec = s.run(queries.load("plan_read"), planId=plan_id).single()
        if not rec:
            raise PlanRefused(f"no plan {plan_id}")
        body = json.loads(rec["body"])
        drift = []
        for sel in rec["selected"]:
            now_rec = s.run(queries.load("plan_binding_now"), cid=sel["bindingCid"]).single()
            if now_rec and now_rec["endedAt"] is not None:
                drift.append({"concept": sel["concept"], "asset": sel["asset"],
                              "binding": sel["bindingCid"],
                              "change": f"binding version ended; now "
                                        f"{now_rec['supersededBy'] or 'withdrawn'}"})  # fmt: skip

    lines = [f"Plan {plan_id} for {body['agent']} ({body['mode']}"
             + (f", on behalf of {body['onBehalfOf']})" if body["onBehalfOf"] else ")")
             + f" as of {body['asOf']}."]  # fmt: skip
    sc = body["scope"]
    lines.append(f"Scope: mandates {sc['mandates'] or 'none'}; tenants {sc['tenants'] or 'none'};"
                 f" domains {sc['domains'] or 'none'}.")  # fmt: skip
    for c in body["concepts"]:
        line = f"- {c['name']} (matched '{c['matchedBy']['term']}'): {c['status']}"
        if c["status"] == "included":
            top = next(b for b in c["bindings"] if b["selected"])
            line += (f"; source {top['asset']} via {top['route']}, "
                     f"score {top['score']} {top['factors']}, "
                     f"home {top['homeAsset']} in {top['jurisdiction']}")  # fmt: skip
        elif c.get("reason") or c.get("decision"):
            line += f"; {c.get('reason') or c['decision']['reason']}"
        lines.append(line)
    if drift:
        lines.append(f"Since then: {len(drift)} selected binding(s) changed.")
    return {"planId": plan_id, "asOf": body["asOf"], "intent": rec["intent"],
            "explanation": lines, "scopePaths": sc["paths"], "excluded": sc["excluded"],
            "selected": rec["selected"], "applied": rec["applied"], "drift": drift,
            "plan": body}  # fmt: skip
