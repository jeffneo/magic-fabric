"""The AuthZEN decision flow.

1. Principals: the subject, plus the user it acts for when delegated. Every principal in
   play must be permitted: a delegated agent gets the intersection, never the user's
   permissions on their own.
2. Context from the graph: the subject's personas and business lines, and the resource's
   attributes (a mandate's identity; a concept's domain and certified bindings; an
   asset's data classes, inherited through aliases and virtual views).
3. Decisions from the engines, per principal:
     OpenFGA  mandate -> viewer;  concept -> domain worker (not for agents earlier in
              an A2A chain: the work is the acting agent's);  asset -> not applicable;
              tool -> domain worker for the domains it requires, else host#user
     OPA      data classes present -> data.seam.dataclass;  otherwise not applicable
   An engine that has nothing to say abstains. The decision is permit only if every
   applicable engine permits for every principal, and at least one engine applied.
4. The trace: which engine decided what, under which policy (PolicyRef uid), and the
   graph paths behind the context. The graph supplies context; it never decides.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime

from neo4j import Driver

from planner.entitlement import principal_uid

from . import context as graph_context
from . import opa, tokens
from . import openfga as fga

ENGINES = ("openfga", "opa")
DEFAULT_ENGINES = tuple(
    e.strip() for e in os.environ.get("AUTHZEN_ENGINES", "openfga,opa").split(",") if e.strip()
)
RESOURCE_TYPES = ("mandate", "concept", "asset", "tool")
ACTIONS = ("read", "call")


class BadRequest(ValueError):
    pass


@dataclass
class Evaluation:
    decision: bool
    context: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"decision": self.decision, "context": self.context}


def principals_of(subject: dict) -> list[tuple[str, str]]:
    """[(kind, id)] in play: the subject, then the user it acts for (if delegated)."""
    kind, ident = subject.get("type"), subject.get("id")
    if kind not in ("user", "agent") or not ident:
        raise BadRequest("subject must be {type: user|agent, id}")
    out = [(kind, ident)]
    via = (subject.get("properties") or {}).get("via") or []
    if via and kind != "agent":
        raise BadRequest("only an agent acts through other agents")
    out += [("agent", a) for a in via]  # an A2A chain: every agent in it must be permitted
    obo = (subject.get("properties") or {}).get("on_behalf_of")
    if obo:
        if kind != "agent" or obo.get("type") != "user" or not obo.get("id"):
            raise BadRequest("on_behalf_of must name a user, and only an agent can act for one")
        out.append(("user", obo["id"]))
    return out


def subject_from_token(token_claims: dict) -> dict:
    """The AuthZEN subject a token stands for (its whole delegation chain). Lets a
    gateway send {"type": "token"} and forward the caller's bearer token."""
    agents, user = tokens.chain_of(token_claims)
    if not agents:
        return {"type": "user", "id": token_claims["sub"]}
    props: dict = {}
    if agents[1:]:
        props["via"] = agents[1:]
    if user:
        props["on_behalf_of"] = {"type": "user", "id": user}
    return {"type": "agent", "id": agents[0], "properties": props}


def check_token(subject: dict, token_claims: dict) -> None:
    """The bearer token must be the subject's own: no asking on someone else's behalf."""
    agents, user = tokens.chain_of(token_claims)
    principals = principals_of(subject)
    want_agents = [i for k, i in principals if k == "agent"]
    want_user = next((i for k, i in principals if k == "user"), None)
    if not agents and principals == [("user", token_claims["sub"])]:
        return  # a person asking for themselves
    if (agents, user) != (want_agents, want_user):
        raise PermissionError(f"token is for agents={agents} user={user}, "
                              "not the request's subject")  # fmt: skip


def evaluate(
    request: dict,
    *,
    driver: Driver,
    database: str,
    engines: tuple[str, ...] | None = None,
    at: datetime | None = None,
) -> Evaluation:
    subject, action = request.get("subject") or {}, request.get("action") or {}
    resource, ctx = request.get("resource") or {}, request.get("context") or {}
    at = at or (datetime.fromisoformat(ctx["at"]) if ctx.get("at") else datetime.now(UTC))
    engines = tuple(ctx.get("engines") or engines or DEFAULT_ENGINES)
    if set(engines) - set(ENGINES) or not engines:
        raise BadRequest(f"engines must be a non-empty subset of {ENGINES}")
    if action.get("name") not in ACTIONS:
        raise BadRequest(f"action must be one of {ACTIONS}")
    rtype, rid = resource.get("type"), resource.get("id")
    if rtype not in RESOURCE_TYPES or not rid:
        raise BadRequest(f"resource must be {{type: one of {RESOURCE_TYPES}, id}}")
    principals = principals_of(subject)
    via = set((subject.get("properties") or {}).get("via") or [])

    # --- Context from the graph -------------------------------------------------------
    if rtype == "asset":
        res = graph_context.asset(driver, database, rid, at)
    elif rtype == "concept":
        res = graph_context.concept(driver, database, rid, at)
    elif rtype == "tool":
        server = (resource.get("properties") or {}).get("server", "seam-graph")
        res = graph_context.tool(driver, database, rid, server, at)
    else:
        res = {"name": rid, "known": True, "dataClasses": []}
    if not res["known"]:
        return Evaluation(False, {"reason": f"unknown {rtype} {rid!r}", "engines": engines})

    subjects = {}
    for kind, ident in principals:
        subjects[(kind, ident)] = graph_context.subject(
            driver, database, principal_uid(kind, ident), at)  # fmt: skip

    # --- Decisions from the engines, per principal ----------------------------------------
    trace = []
    for kind, ident in principals:
        who = f"{kind}:{ident}"
        attrs = subjects[(kind, ident)]
        if "openfga" in engines:
            if rtype == "mandate":
                d = fga.check(who, "viewer", f"mandate:{rid}")
                trace.append(_fga_entry(who, d, "openfga:mandate#viewer"))
            elif rtype == "tool" and res["domains"] and ident not in via:
                for dom in res["domains"]:
                    d = fga.check(who, "worker", f"domain:{dom}")
                    trace.append(_fga_entry(who, d, "openfga:domain#worker"))
            elif rtype == "tool":
                d = fga.check(who, "user", "host:h_seam_platform")
                trace.append(_fga_entry(who, d, "openfga:host#user"))
            elif rtype == "concept" and ident in via:
                # Domain work belongs to the acting agent and the user; an agent earlier
                # in an A2A chain is held to its ceiling and the data rules, not this.
                why = "delegating agent: domain work is the actor's"
                trace.append({"engine": "openfga", "principal": who, "applicable": False,
                              "reason": why})  # fmt: skip
            elif rtype == "concept":
                d = fga.check(who, "worker", f"domain:{res['domain']}")
                trace.append(_fga_entry(who, d, "openfga:domain#worker"))
            else:
                trace.append({"engine": "openfga", "principal": who, "applicable": False,
                              "reason": "no relationship policy for assets"})  # fmt: skip
        if "opa" in engines:
            if res["dataClasses"]:
                opa_input = {
                    "subject": {
                        "kind": kind, "id": ident,
                        "persona": (attrs["personas"] or ["agent"])[0] if kind == "user"
                                   else "agent",
                        "business_lines": attrs["businessLines"],
                        "tenant": None, "external": False,
                    },
                    "resource": {"data_classes": res["dataClasses"], "tenant": None},
                    "context": {"aggregated": bool(ctx.get("aggregated")),
                                "anonymized": bool(ctx.get("anonymized"))},
                }  # fmt: skip
                out = opa.evaluate(opa_input)
                trace.append({
                    "engine": "opa", "principal": who, "applicable": True,
                    "allowed": out["allowed"], "policy": "opa:seam.dataclass/allow",
                    "fired": [f"opa:seam.dataclass/{r}" for r in out["fired"]],
                    "input": opa_input,
                })  # fmt: skip
            else:
                trace.append({"engine": "opa", "principal": who, "applicable": False,
                              "reason": "resource carries no data class"})  # fmt: skip

    applied = [t for t in trace if t["applicable"]]
    decision = bool(applied) and all(t["allowed"] for t in applied)
    denials = [t for t in applied if not t["allowed"]]
    if not applied:
        reason = "no applicable policy in the selected engines"
    elif denials:
        first = denials[0]
        reason = (f"{first['engine']} denied {first['principal']}"
                  + (f" ({', '.join(first['fired'])})" if first.get("fired") else ""))  # fmt: skip
    else:
        reason = "every applicable engine permitted every principal"

    has_user = any(k == "user" for k, _ in principals) and principals[0][0] == "agent"
    return Evaluation(decision, {
        "reason": reason,
        "mode": "delegated" if has_user else
                ("autonomous" if principals[0][0] == "agent" else "direct"),
        "principals": [f"{k}:{i}" for k, i in principals],
        "engines": list(engines),
        "at": at.isoformat(),
        "trace": trace,
        "graph": {
            "subjects": {f"{k}:{i}": v for (k, i), v in subjects.items()},
            "resource": {k: v for k, v in res.items()},
        },
    })  # fmt: skip


def _fga_entry(who: str, d: fga.Decision, policy: str) -> dict:
    return {"engine": "openfga", "principal": who, "applicable": True, "allowed": d.allowed,
            "policy": policy, "check": d.ref, "modelId": d.model_id}  # fmt: skip


def evaluate_many(batch: dict, **kwargs) -> list[Evaluation]:
    """AuthZEN 1.0 batch: top-level subject/action/resource/context are defaults."""
    semantic = (batch.get("options") or {}).get("evaluations_semantic", "execute_all")
    defaults = {k: batch.get(k) for k in ("subject", "action", "resource", "context")}
    out = []
    for item in batch.get("evaluations") or [{}]:
        req = {k: item.get(k) or defaults.get(k) for k in defaults}
        ev = evaluate(req, **kwargs)
        out.append(ev)
        if (semantic == "deny_on_first_deny" and not ev.decision) or (
            semantic == "permit_on_first_permit" and ev.decision
        ):
            break
    return out
