"""The modularity proof: run the option matrix and assert that results are identical
across interchangeable choices, and change only when the principal changes.

Default (factored) matrix, per principal:
  * every combination of the hops that carry the plan: route × gateway × engines ×
    token (token only when delegated), with the side options off;
  * each side option on its own against that baseline: A2A delegate, A2A human queue,
    telemetry, lineage, skills.
``full=True`` runs the whole cartesian product instead.

Assertions:
  1. Every run got a plan.
  2. Within a principal, every run's plan fingerprint is identical (scope, concepts and
     their statuses, selected sources, filters, knowledge, gaps).
  3. Within a principal and a procedure setting, the tool calls and row counts are
     identical (following a skill may legitimately change which tools run).
  4. Different principals give different scopes (the canonical test case).
  5. A2A outcomes are identical across the choices that should not affect them.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from .options import CHOICES, Options

PRINCIPALS = ("autonomous", "portfolio_manager")


def plan_fingerprint(plan: dict | None) -> dict | None:
    if not plan:
        return None
    sc = plan["scope"]
    return {
        "mode": plan["mode"], "agent": plan["agent"], "onBehalfOf": plan["onBehalfOf"],
        "via": plan.get("via", []), "historical": plan["historical"],
        "filters": plan["filters"], "selected": plan["selected"], "gaps": plan["gaps"],
        "concepts": [(c["name"], c["status"],
                      next((b["asset"] for b in c.get("bindings", []) if b["selected"]), None))
                     for c in plan["concepts"]],
        "knowledge": sorted(k["uid"] for k in plan.get("knowledge", [])),
        "scope": {k: sc[k] for k in ("hosts", "tenants", "business_lines", "mandates",
                                      "domains", "excluded")},
    }  # fmt: skip


def calls_fingerprint(result: dict) -> list:
    return [(c["tool"], c["status"], c.get("rows")) for c in result["calls"]
            if c["tool"] != "plan_context"]  # fmt: skip


def a2a_fingerprint(result: dict) -> tuple | None:
    a = result.get("a2a")
    if not a:
        return None
    data = a.get("data") or {}
    return (
        a["state"],
        tuple(data.get("chain") or ()),
        str(data.get("scope")),
        tuple((c["tool"], c["status"], c.get("rows")) for c in data.get("calls", [])),
    )


def options_matrix(principals=PRINCIPALS, *, full: bool = False) -> list[Options]:
    runs: list[Options] = []
    for p in principals:
        delegated = p != "autonomous"
        tokens = CHOICES["token"] if delegated else ("rfc8693",)
        if full:
            for route, gw, eng, tok, a2a, tel, lin, sk in itertools.product(
                CHOICES["route"],
                CHOICES["gateway"],
                CHOICES["engines"],
                tokens,
                CHOICES["a2a"],
                (False, True),
                (False, True),
                (False, True),
            ):
                runs.append(Options(p, route, a2a, gw, eng, tok, tel, lin, sk))
            continue
        for route, gw, eng, tok in itertools.product(
            CHOICES["route"], CHOICES["gateway"], CHOICES["engines"], tokens
        ):
            runs.append(Options(p, route, "none", gw, eng, tok, telemetry=False))
        base = Options(p, telemetry=False)
        runs += [base.with_(a2a="delegate"), base.with_(a2a="human"),
                 base.with_(a2a="delegate", gateway="agentgateway"),
                 base.with_(telemetry=True), base.with_(lineage=True),
                 base.with_(skills=True)]  # fmt: skip
    return runs


def run_matrix(options: list[Options], *, workers: int = 4, execute=None,
               progress=None) -> list[dict]:  # fmt: skip
    if execute is None:
        from .run import execute

    def one(o: Options) -> dict:
        try:
            r = execute(o)
        except Exception as exc:
            r = {"options": o.as_dict(), "plan": None, "calls": [], "error": repr(exc)}
        if progress:
            progress(o, r)
        return r

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, options))


def check(results: list[dict]) -> dict:
    failures: list[str] = []
    by_principal: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_principal[r["options"]["principal"]].append(r)
        if not r.get("plan"):
            failures.append(f"no plan: {Options(**r['options']).label()}: {r.get('error')}")

    fingerprints = {}
    for p, rs in by_principal.items():
        groups = defaultdict(list)
        for r in rs:
            fp = plan_fingerprint(r.get("plan"))
            if fp is not None:
                groups[repr(fp)].append(Options(**r["options"]).label())
        if len(groups) > 1:
            failures.append(f"{p}: {len(groups)} different plans across interchangeable "
                            f"choices: " + " | ".join(v[0] for v in groups.values()))  # fmt: skip
        if groups:
            fingerprints[p] = next(iter(groups))
        for skills in (False, True):
            calls = {repr(calls_fingerprint(r)) for r in rs
                     if r.get("plan") and r["options"]["skills"] is skills}  # fmt: skip
            if len(calls) > 1:
                failures.append(f"{p}: tool results differ (skills={skills})")
        for mode in ("delegate", "human"):
            outcomes = {a2a_fingerprint(r) for r in rs
                        if r["options"]["a2a"] == mode and r.get("plan")}  # fmt: skip
            if len(outcomes) > 1:
                failures.append(f"{p}: A2A {mode} outcomes differ: {outcomes}")
    scopes = {p: plan_fingerprint(next(r for r in rs if r.get("plan"))["plan"])["scope"]
              for p, rs in by_principal.items() if any(r.get("plan") for r in rs)}  # fmt: skip
    names = sorted(scopes)
    for a, b in itertools.combinations(names, 2):
        if scopes[a] == scopes[b]:
            failures.append(f"principals {a} and {b} got the same scope")
    return {
        "ok": not failures, "runs": len(results), "failures": failures,
        "principals": {p: {"runs": len(rs), "distinctPlans":
                           len({repr(plan_fingerprint(r["plan"])) for r in rs if r.get("plan")}),
                           "mandates": scopes.get(p, {}).get("mandates")}
                       for p, rs in by_principal.items()},
    }  # fmt: skip
