"""Effective entitlement scope: an intersection, computed as a pre-filter.

    effective scope = host ∩ tenant ∩ process ∩ user (if delegated) ∩ domain

An agent acts either autonomously, under its own ceiling, or on behalf of a user, in
which case the user's scope further narrows the agent's ceiling. An agent never simply
inherits a user's permissions: every term is intersected across all principals in play.

Only certified crossings valid at ``at`` count, so the scope "as of" any moment is
reproducible. Every element of the result carries the graph paths that justify it.
This is a pre-filter: it narrows what a plan may consider before anything is fetched.
Access decisions themselves stay with OpenFGA and OPA (the AuthZEN adapter).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from neo4j import Driver

from graph import queries


def principal_uid(kind: str, ident: str) -> str:
    if kind not in ("user", "agent"):
        raise ValueError(f"principal kind must be user or agent, not {kind!r}")
    return f"openfga:{kind}:{ident}"


def path_steps(path) -> list:
    """A neo4j Path as [node, REL, node, ...] in walking order, nodes by uid. A hop walked
    against the relationship's direction is written "<REL" (e.g. Mandate-[IN_BUSINESS_LINE]
    ->BusinessLine walked from the business line to the mandate)."""
    if path is None:
        return []
    nodes = list(path.nodes)
    steps: list = [nodes[0]["uid"]]
    for i, rel in enumerate(path.relationships):
        forward = rel.start_node.element_id == nodes[i].element_id
        steps += [rel.type if forward else f"<{rel.type}", nodes[i + 1]["uid"]]
    return steps


@dataclass
class PrincipalScope:
    uid: str
    mandates: dict[str, list[list]] = field(default_factory=dict)  # mandate -> paths
    processes: set[str] = field(default_factory=set)
    hosts: set[str] = field(default_factory=set)
    domains: dict[str, list[list]] = field(default_factory=dict)  # domain -> paths
    process_paths: list[list] = field(default_factory=list)


@dataclass
class EffectiveScope:
    mode: str  # autonomous | delegated
    principals: list[str]
    at: datetime
    hosts: list[str]
    tenants: list[str]
    business_lines: list[str]
    mandates: list[str]
    domains: list[str]
    paths: dict[str, dict[str, list[list]]]  # term -> element -> justifying paths
    excluded: list[dict]  # what one principal had and the intersection removed, and why

    def as_dict(self) -> dict:
        return {
            "mode": self.mode, "principals": self.principals, "at": self.at.isoformat(),
            "hosts": self.hosts, "tenants": self.tenants,
            "business_lines": self.business_lines, "mandates": self.mandates,
            "domains": self.domains, "paths": self.paths, "excluded": self.excluded,
        }  # fmt: skip


def _principal_scope(session, uid: str, at: datetime) -> PrincipalScope:
    ps = PrincipalScope(uid)
    for r in session.run(queries.load("scope_mandates"), principal=uid, at=at):
        ps.mandates.setdefault(r["mandate"], []).append(path_steps(r["path"]))
    for r in session.run(queries.load("scope_processes"), principal=uid, at=at):
        ps.processes.add(r["process"])
        ps.hosts.add(r["host"])
        ps.process_paths.append(path_steps(r["path"]))
        if r["domain"]:
            # principal -MEMBER_OF-> process, then process -GRANTED-> scope -COVERS-> domain
            ps.domains.setdefault(r["domain"], []).append(
                path_steps(r["path"])[:3] + path_steps(r["dpath"])[1:]
            )
    return ps


def effective_scope(
    driver: Driver,
    database: str,
    *,
    agent: str | None = None,
    user: str | None = None,
    domains: list[str] | None = None,
    via: list[str] | None = None,
    at: datetime | None = None,
) -> EffectiveScope:
    """The scope for an agent (autonomous), an agent on behalf of a user (delegated), or a
    user acting directly. ``domains`` narrows to the domains an intent touches.

    ``via``: agents earlier in an A2A delegation chain (the acting agent took the work
    from them). Their ceilings intersect the host and mandate terms; the domain term
    stays with the acting agent and the user, since it is their work being done."""
    at = at or datetime.now(UTC)
    if not agent and not user:
        raise ValueError("need an agent, a user, or both")
    via = list(via or [])
    principals = (
        ([principal_uid("agent", agent)] if agent else [])
        + [principal_uid("agent", a) for a in via]
        + ([principal_uid("user", user)] if user else [])
    )
    mode = "delegated" if agent and user else "autonomous" if agent else "direct"

    with driver.session(database=database) as s:
        scopes = [_principal_scope(s, p, at) for p in principals]
        context = {r["mandate"]: r.data()
                   for r in s.run(queries.load("scope_mandate_context"), at=at)}  # fmt: skip

    excluded: list[dict] = []

    def intersect(pairs: list[tuple[PrincipalScope, set[str]]], term: str) -> set[str]:
        """Intersect a term over (principal, its set) pairs; record what was removed."""
        common = set.intersection(*(have for _, have in pairs)) if pairs else set()
        for ps, have in pairs:
            for x in sorted(have - common):
                missing = [o.uid for o, h in pairs if x not in h]
                excluded.append({"term": term, "element": x, "heldBy": ps.uid,
                                 "missingFor": missing})  # fmt: skip
        return common

    hosts = intersect([(ps, ps.hosts) for ps in scopes], "host")
    mandates = intersect([(ps, set(ps.mandates)) for ps in scopes], "mandate")
    # Tenant term: a mandate counts only if its tenant is on a host every principal shares.
    on_host = {m for m in mandates if set(context.get(m, {}).get("hosts", [])) & hosts}
    for m in sorted(mandates - on_host):
        excluded.append({"term": "tenant", "element": m, "heldBy": None,
                         "missingFor": ["tenant not on a shared host"]})  # fmt: skip
    mandates = on_host
    via_uids = {principal_uid("agent", a) for a in via}
    domain_set = intersect(
        [(ps, set(ps.domains)) for ps in scopes if ps.uid not in via_uids], "domain"
    )
    if domains is not None:
        for d in sorted(domain_set - set(domains)):
            excluded.append({"term": "domain", "element": d, "heldBy": None,
                             "missingFor": ["not in the intent"]})  # fmt: skip
        domain_set &= set(domains)

    paths: dict[str, dict[str, list[list]]] = {"mandate": {}, "domain": {}, "host": {}}
    for m in sorted(mandates):
        paths["mandate"][m] = [p for ps in scopes for p in ps.mandates[m]]
    for d in sorted(domain_set):
        paths["domain"][d] = [p for ps in scopes for p in ps.domains.get(d, [])]
    for h in sorted(hosts):
        paths["host"][h] = [p for ps in scopes for p in ps.process_paths if p[-1].endswith(h)]

    return EffectiveScope(
        mode=mode, principals=principals, at=at, hosts=sorted(hosts),
        tenants=sorted({context[m]["tenant"] for m in mandates}),
        business_lines=sorted({context[m]["businessLine"] for m in mandates}),
        mandates=sorted(mandates), domains=sorted(domain_set), paths=paths,
        excluded=excluded,
    )  # fmt: skip
