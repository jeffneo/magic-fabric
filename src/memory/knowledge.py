"""The gate between observation and knowledge: ratify, scope, demote, look up.

Our addition to CoALA: episodes produce candidates; only a person's ratification makes
a candidate knowledge (semantic or procedural). Every knowledge item is SCOPED_TO one
scope, and the planner includes only certified knowledge whose scope covers a request:

  user:<id>    private to a person (they must be able to see every tenant it came from)
  agent:<id>   private to an agent (likewise)
  tenant:<id>  within a tenant (other tenants it came from must allow it to leave them)
  shared       everyone on the host (every tenant it came from must allow it)

The ratifier must be a steward of the candidate's domain (OpenFGA decides); the scope
must pass the shareability check (contract terms). Demotion: status deprecated + validTo.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from neo4j import Driver

from authz import openfga
from graph import queries

from . import shareability

ESTATE = "estate"
SCOPE_TARGET = {
    "user": lambda i: f"openfga:user:{i}",
    "agent": lambda i: f"a2a:{i}",
    "tenant": lambda i: f"openfga:tenant:{i}",
    "shared": lambda _: "openfga:host:h_seam_platform",
}


class RatificationRefused(Exception):
    pass


def parse_scope(scope: str) -> tuple[str, str | None]:
    kind, _, ident = scope.partition(":")
    if kind not in SCOPE_TARGET or (kind != "shared" and not ident):
        raise RatificationRefused("scope is shared, user:<id>, agent:<id> or tenant:<id>")
    return kind, ident or None


def _candidate(driver: Driver, database: str, uid: str) -> dict:
    with driver.session(database=database) as s:
        rec = s.run(queries.load("memory_candidate"), candidate=uid).single()
    if not rec or rec["candidate"] is None:
        raise RatificationRefused(f"no candidate {uid}")
    return rec.data()


def _domain(domains: list[str]) -> str:
    return sorted(domains)[0] if len(domains) == 1 else ESTATE  # several domains: the estate


def ratify(driver: Driver, database: str, candidate: str, *, by: str, scope: str, reason: str,
           attest_aggregated: bool = False, now: datetime | None = None,
           checker=openfga.check) -> dict:  # fmt: skip
    now = now or datetime.now(UTC)
    kind, ident = parse_scope(scope)
    if not reason.strip():
        raise RatificationRefused("a reason is required")
    c = _candidate(driver, database, candidate)
    if c["candidate"].get("retiredAt"):
        raise RatificationRefused("the candidate is retired (its evidence is gone)")
    if c["liveKnowledge"]:
        raise RatificationRefused(f"already ratified as {c['liveKnowledge'][0]}")

    domain = _domain(c["domains"])
    decision = checker(f"user:{by}", "steward", f"domain:{domain}")
    if not decision.allowed:
        raise RatificationRefused(f"not authorized: {decision.ref}")

    report = shareability.check(driver, database, candidate, at=now)
    why_not = shareability.allowed_scope(driver, database, report, kind, ident,
                                         attest_aggregated=attest_aggregated, at=now)  # fmt: skip
    if why_not:
        raise RatificationRefused(f"scope {scope} not allowed: {why_not}")

    scope_key = "shared" if kind == "shared" else f"{kind}:{ident}"
    with driver.session(database=database) as s:
        rec = s.run(queries.load("memory_ratify"), candidate=candidate,
                    userUid=f"openfga:user:{by}", targetUid=SCOPE_TARGET[kind](ident),
                    scopeUid=f"memory:scope/{scope_key}", scopeKey=scope_key, now=now,
                    ratificationUid=f"memory:ratification/{uuid.uuid4()}",
                    knowledgeUid=f"memory:knowledge/{uuid.uuid4()}", reason=reason,
                    decisionRef=decision.ref, verdict=report["verdict"],
                    attested=attest_aggregated, by=f"user:{by}").single()  # fmt: skip
    if not rec:
        raise RatificationRefused("scope target or user not found in the graph")
    return {"knowledge": rec["knowledge"], "ratification": rec["ratification"],
            "scope": scope_key, "domain": domain, "decision": decision.ref,
            "verdict": report["verdict"]}  # fmt: skip


def deprecate(driver: Driver, database: str, knowledge: str, *, by: str, reason: str,
              now: datetime | None = None, checker=openfga.check) -> dict:  # fmt: skip
    """Demote knowledge: status deprecated, validTo now. Plans stop including it."""
    now = now or datetime.now(UTC)
    with driver.session(database=database) as s:
        rec = s.run(
            "MATCH (ki:KnowledgeItem {uid: $k})-[:PROMOTED_FROM]->(c:Candidate) "
            "RETURN ki.status AS status, c.uid AS candidate", k=knowledge).single()  # fmt: skip
    if not rec or rec["status"] != "certified":
        raise RatificationRefused(f"{knowledge} is not live certified knowledge")
    domain = _domain(_candidate(driver, database, rec["candidate"])["domains"])
    decision = checker(f"user:{by}", "steward", f"domain:{domain}")
    if not decision.allowed:
        raise RatificationRefused(f"not authorized: {decision.ref}")
    with driver.session(database=database) as s:
        s.run("""MATCH (ki:KnowledgeItem {uid: $k})
                 SET ki.status = 'deprecated', ki.validTo = $now, ki.deprecatedBy = $by,
                     ki.deprecationReason = $reason""",
              k=knowledge, now=now, by=f"user:{by}", reason=reason).consume()  # fmt: skip
    return {"knowledge": knowledge, "status": "deprecated", "decision": decision.ref}


def items(driver: Driver, database: str, *, at: datetime | None = None,
          status: str | None = "certified") -> list[dict]:  # fmt: skip
    at = at or datetime.now(UTC)
    with driver.session(database=database) as s:
        return [r.data() for r in s.run(queries.load("memory_knowledge"), at=at, status=status)]


def covers(item: dict, *, agent: str, user: str | None, tenants: list[str]) -> bool:
    kind, _, ident = item["scope"].partition(":")
    return (
        kind == "shared"
        or (kind == "agent" and ident == agent)
        or (kind == "user" and ident == user)
        or (kind == "tenant" and ident in tenants)
    )


def for_plan(
    driver: Driver,
    database: str,
    *,
    concepts: set[str],
    agent: str,
    user: str | None,
    tenants: list[str],
    at: datetime,
) -> list[dict]:
    """Certified knowledge a plan may include: about its concepts (or, for procedures,
    its agent's workflow), and scoped to cover this request."""
    out = []
    for k in items(driver, database, at=at):
        relevant = bool(set(k["about"]) & concepts) or (
            k["kind"] == "procedural" and k["agent"] == agent
        )
        if relevant and covers(k, agent=agent, user=user, tenants=tenants):
            out.append(k)
    return out
