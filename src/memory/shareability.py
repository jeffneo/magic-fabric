"""Memory shareability (CLAUDE.md traversal 5).

  candidate -> episodes -> plans -> assets touched -> data classes
            -> tenants in those plans' scope -> each tenant's CONTRACT_ALLOWS terms

Knowledge learned from a tenant's data may leave that tenant only on that tenant's
contract terms for every class of data involved.

  verdict  shareable                    no tenant data, or every term allows it
           aggregated_anonymized_only   allowed, but only aggregated and anonymized
           tenant_only                  some tenant has no term for some class
           not_shareable                it touched a class that may never be shared (MNPI)
Only classes OPA marks as tenant data need a tenant's terms; reference data does not.
Plus which scopes a ratifier may choose: ``allowed_scope``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from neo4j import Driver

from authz import context as graph_context
from graph import queries
from planner.entitlement import effective_scope, path_steps


def _verdict(tenants: set[str], classes: set[str], terms: dict,
             never: set[str] = frozenset()) -> tuple[str, list]:  # fmt: skip
    if never:
        return "not_shareable", []
    missing = [(t, c) for t in sorted(tenants) for c in sorted(classes) if (t, c) not in terms]
    if not tenants or not classes:
        return "shareable", []
    if missing:
        return "tenant_only", missing
    if any(terms[(t, c)]["aggregateOnly"] or terms[(t, c)]["anonymizedOnly"]
           for t in tenants for c in classes):  # fmt: skip
        return "aggregated_anonymized_only", []
    return "shareable", []


def check(driver: Driver, database: str, candidate: str, *, at: datetime | None = None) -> dict:
    at = at or datetime.now(UTC)
    with driver.session(database=database) as s:
        rows = list(s.run(queries.load("memory_shareability"), candidate=candidate))
    if not rows:
        return {"candidate": candidate, "found": False}
    tenants: set[str] = set()
    assets: dict[str, dict] = {}
    evidence = []
    for r in rows:
        tenants |= set(r["tenants"] or [])
        steps = path_steps(r["p"])
        if r["asset"]:
            if r["asset"] not in assets:
                assets[r["asset"]] = graph_context.asset(driver, database, r["asset"], at)
            steps = steps + ["SELECTED", r["selected"][2]]
        evidence.append({"episode": r["episode"], "plan": r["plan"], "asset": r["asset"],
                         "path": steps})  # fmt: skip
    touched = {c for a in assets.values() for c in a["dataClasses"]}
    with driver.session(database=database) as s:
        kinds = {r["dataClass"]: r.data() for r in s.run(
            queries.load("memory_dataclasses"), classes=sorted(touched))}  # fmt: skip
    classes = {c for c in touched if kinds.get(c, {}).get("tenantData", True)}
    never = {c for c in touched if kinds.get(c, {}).get("neverShare")}
    with driver.session(database=database) as s:
        rows = s.run(queries.load("memory_contracts"), tenants=sorted(tenants), at=at)
        terms = {(r["tenant"], r["dataClass"]): r.data() for r in rows}
    verdict, missing = _verdict(tenants, classes, terms, never)
    return {
        "candidate": candidate, "found": True, "at": at.isoformat(),
        "tenantsTouched": sorted(tenants), "dataClasses": sorted(touched),
        "tenantDataClasses": sorted(classes), "neverShare": sorted(never),
        "assets": sorted(assets),
        "classPaths": {a: v["classPaths"] for a, v in assets.items()},
        "terms": [{"tenant": t, "dataClass": c, **{k: v for k, v in x.items()
                                                    if k not in ("tenant", "dataClass")}}
                  for (t, c), x in sorted(terms.items()) if c in classes],  # fmt: skip
        "missingTerms": [{"tenant": t, "dataClass": c} for t, c in missing],
        "verdict": verdict, "shareableBeyondOneTenant": verdict != "tenant_only",
        "evidence": evidence,
    }  # fmt: skip


def allowed_scope(
    driver: Driver,
    database: str,
    report: dict,
    kind: str,
    ident: str | None,
    *,
    attest_aggregated: bool = False,
    at: datetime | None = None,
) -> str | None:
    """None if the scope is allowed; otherwise the reason it is not."""
    tenants = set(report["tenantsTouched"])
    classes = set(report["tenantDataClasses"])
    never = set(report["neverShare"])
    terms = {(t["tenant"], t["dataClass"]): t for t in report["terms"]}

    def beyond(others: set[str]) -> str | None:
        verdict, missing = _verdict(others, classes, terms, never)
        if verdict == "not_shareable":
            return f"it was learned from {sorted(never)}, which may never be shared"
        if verdict == "tenant_only":
            return f"no contract term lets {missing[0][0]}'s {missing[0][1]} data leave it"
        if verdict == "aggregated_anonymized_only" and not attest_aggregated:
            return ("the contract allows only aggregated, anonymized use: attest that the "
                    "knowledge is aggregated and anonymized")  # fmt: skip
        return None

    if kind == "shared":
        return beyond(tenants)
    if kind == "tenant":
        return beyond(tenants - {ident})
    if never and kind != "user":
        return f"it was learned from {sorted(never)}, which may never be shared"
    if kind in ("agent", "user"):
        scope = effective_scope(driver, database, **{kind: ident}, at=at)
        unseen = tenants - set(scope.tenants)
        return f"{kind} {ident} cannot see {sorted(unseen)}" if unseen else None
    return f"unknown scope kind {kind!r}"
