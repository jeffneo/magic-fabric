"""The certification workflow: propose, certify, deprecate.

The graph proposes with evidence; people certify. Every status change is a new
version of the crossing (the old one gets ``validTo``, the new one ``supersedes`` it),
so "what was its status when the agent ran?" always has an answer.

Rules:
  - Transitions: candidate -> certified; candidate or certified -> deprecated.
    A deprecated crossing is not revived: propose it again.
  - Authority: the user must be a steward of the crossing's domain. The graph works
    out the domain (the semantic domain an endpoint sits in, else ``estate``) and
    OpenFGA decides (``domain#steward``). The decision is recorded on the new version.
  - Separation of duties: nobody certifies a crossing they asserted themselves.
  - Endpoints must be live (not retired).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from neo4j import Driver

from authz import openfga
from authz.openfga import Decision
from connectors.base import content_version

from . import queries
from .model import CROSSING_METHODS, check_crossing

ESTATE = "estate"
TRANSITIONS = {"certified": {"candidate"}, "deprecated": {"candidate", "certified"}}

Checker = Callable[[str, str, str], Decision]


class CertificationError(Exception):
    pass


class NotAuthorized(CertificationError):
    def __init__(self, decision: Decision):
        super().__init__(f"not authorized: {decision.ref}")
        self.decision = decision


@dataclass(frozen=True)
class Outcome:
    cid: str  # the new version
    supersedes: str | None
    status: str
    domain: str | None
    decision: Decision | None


def _new_cid(rel_type: str) -> str:
    return f"{rel_type}:{uuid.uuid4()}"


def _single(driver: Driver, database: str, name: str, **params) -> dict | None:
    with driver.session(database=database) as s:
        rec = s.run(queries.load(name), **params).single()
        return rec.data() if rec else None


def domain_of(driver: Driver, database: str, from_uid: str, to_uid: str) -> str:
    rec = _single(driver, database, "crossing_domain", fromUid=from_uid, toUid=to_uid)
    return rec["domain"] if rec else ESTATE


def _user_exists(driver: Driver, database: str, user: str) -> bool:
    rec = _single(driver, database, "node_by_uid", uid=f"openfga:user:{user}")
    return bool(rec) and rec["retiredAt"] is None


def transition(
    driver: Driver,
    database: str,
    cid: str,
    *,
    to_status: str,
    by: str,
    reason: str,
    now: datetime | None = None,
    checker: Checker = openfga.check,
) -> Outcome:
    now = now or datetime.now(UTC)
    if to_status not in TRANSITIONS:
        raise CertificationError(f"unknown target status {to_status!r}")
    if not reason.strip():
        raise CertificationError("a reason is required")
    cur = _single(driver, database, "crossing_get", cid=cid)
    if not cur:
        raise CertificationError(f"no crossing {cid}")
    props = cur["props"]
    if props.get("validTo") is not None:
        raise CertificationError(f"{cid} is a past version (validTo {props['validTo']})")
    if props["status"] not in TRANSITIONS[to_status]:
        raise CertificationError(f"cannot move {props['status']} -> {to_status}")
    if cur["fromRetired"] or cur["toRetired"]:
        raise CertificationError("an endpoint is retired")
    if to_status == "certified" and props.get("assertedBy") == f"user:{by}":
        raise CertificationError("separation of duties: you asserted this crossing")

    domain = domain_of(driver, database, cur["fromUid"], cur["toUid"])
    decision = checker(f"user:{by}", "steward", f"domain:{domain}")
    if not decision.allowed:
        raise NotAuthorized(decision)

    rec = _single(driver, database, "crossing_transition", cid=cid, type=cur["type"],
                  newCid=_new_cid(cur["type"]), now=now, status=to_status, by=f"user:{by}",
                  reason=reason, decisionRef=decision.ref)  # fmt: skip
    if not rec:
        raise CertificationError(f"{cid} changed concurrently; reload and retry")
    return Outcome(rec["cid"], cid, to_status, domain, decision)


def certify(driver: Driver, database: str, cid: str, *, by: str, reason: str,
            **kwargs) -> Outcome:  # fmt: skip
    return transition(driver, database, cid, to_status="certified", by=by, reason=reason,
                      **kwargs)  # fmt: skip


def deprecate(driver: Driver, database: str, cid: str, *, by: str, reason: str,
              **kwargs) -> Outcome:  # fmt: skip
    return transition(driver, database, cid, to_status="deprecated", by=by, reason=reason,
                      **kwargs)  # fmt: skip


def propose(
    driver: Driver,
    database: str,
    *,
    rel_type: str,
    from_uid: str,
    to_uid: str,
    by: str,
    props: dict | None = None,
    method: str = "declared",
    key: str = "",
    now: datetime | None = None,
) -> Outcome:
    """A person asserts a crossing. It starts as a candidate for a steward to review."""
    now = now or datetime.now(UTC)
    rel_type = check_crossing(rel_type)
    if method not in CROSSING_METHODS:
        raise CertificationError(f"unknown method {method!r}")
    if not _user_exists(driver, database, by):
        raise CertificationError(f"unknown user {by!r}")
    for uid in (from_uid, to_uid):
        node = _single(driver, database, "node_by_uid", uid=uid)
        if not node:
            raise CertificationError(f"no node {uid}")
        if node["retiredAt"] is not None:
            raise CertificationError(f"{uid} is retired")
    props = dict(props or {})
    reserved = {"cid", "status", "method", "assertedBy", "certifiedBy", "validFrom", "validTo"}
    if reserved & props.keys():
        raise CertificationError(f"reserved properties: {sorted(reserved & props.keys())}")
    version = content_version({"props": props, "method": method})
    with driver.session(database=database) as s:
        rec = s.run(queries.propose_crossing(rel_type), fromUid=from_uid, toUid=to_uid,
                    props=props, key=key, method=method, by=f"user:{by}", now=now,
                    cid=_new_cid(rel_type), version=version).single()  # fmt: skip
    if not rec:
        raise CertificationError("you already have an open crossing like this")
    domain = domain_of(driver, database, from_uid, to_uid)
    return Outcome(rec["cid"], None, "candidate", domain, None)


def pending(driver: Driver, database: str, *, rel_type: str | None = None,
            domain: str | None = None) -> list[dict]:  # fmt: skip
    with driver.session(database=database) as s:
        return [r.data() for r in s.run(queries.load("crossing_pending"), type=rel_type,
                                        domain=domain)]  # fmt: skip


def apply_scenario(driver: Driver, database: str, decisions: list[dict], **kwargs) -> dict:
    """Apply scenario stewards' certifications through the workflow. Idempotent: a
    binding already certified is skipped; a deprecated one is left alone."""
    from connectors.ossie import asset_uid_for_source

    counts = {"certified": 0, "already": 0, "skipped": 0}
    for d in decisions:
        concept = f"ossie:{d['concept']}"
        with driver.session(database=database) as s:
            rec = s.run("""MATCH (c {uid: $c})-[r:BOUND_TO]->(a {uid: $a})
                           WHERE r.validTo IS NULL RETURN r.cid AS cid, r.status AS status""",
                        c=concept, a=asset_uid_for_source(d["source"])).single()  # fmt: skip
        if not rec or rec["status"] == "deprecated":
            counts["skipped"] += 1
        elif rec["status"] == "certified":
            counts["already"] += 1
        else:
            certify(driver, database, rec["cid"], by=d["by"], reason=d["reason"], **kwargs)
            counts["certified"] += 1
    return counts
