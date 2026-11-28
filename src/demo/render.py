"""Plain-text rendering of a demo run."""

from __future__ import annotations


def _table(rows: list[dict], cols: list[str], widths: dict[str, int] | None = None) -> list[str]:
    widths = widths or {}
    w = {c: min(widths.get(c, 60), max([len(c)] + [len(str(r.get(c, ""))) for r in rows]))
         for c in cols}  # fmt: skip
    line = "  " + "  ".join(c.upper().ljust(w[c]) for c in cols)
    out = [line, "  " + "  ".join("-" * w[c] for c in cols)]
    for r in rows:
        out.append("  " + "  ".join(str(r.get(c, ""))[: w[c]].ljust(w[c]) for c in cols))
    return out


def text(result: dict, *, query: bool = True) -> str:
    o = result["options"]
    out = [f"== {result['agent']} · {result['workflow']}", f'   "{result["intent"]}"', ""]
    out += ["HOP TABLE"] + _table(result["hops"], ["hop", "choice", "standard"],
                                  {"standard": 110}) + [""]  # fmt: skip
    plan = result.get("plan")
    if not plan:
        out.append(f"NO PLAN: {result.get('error')}")
        return "\n".join(out)
    sc = plan["scope"]
    who = plan["agent"] + (f" for {plan['onBehalfOf']}" if plan["onBehalfOf"] else "")
    out += [f"CONTEXT PLAN {plan['planId']}  ({who}, {plan['mode']})",
            f"  scope    tenants {sc['tenants']}  business lines {sc['business_lines']}",
            f"           mandates {sc['mandates']}",
            f"           domains {sc['domains']}"]  # fmt: skip
    for c in plan["concepts"]:
        top = next((b for b in c.get("bindings", []) if b["selected"]), None)
        detail = (f"{top['asset']} via {top['route']} (score {top['score']}, "
                  f"{top['jurisdiction']})" if top else (c.get("reason") or ""))  # fmt: skip
        out.append(f"  {c['name']:<22} {c['status']:<14} {detail}")
    for k in plan.get("knowledge", []):
        out.append(f"  knowledge  {k['uid']} ({k['kind']}, {k['scope']})")
    for g in plan.get("gaps", []):
        out.append(f"  gap        {g}")
    out.append("")
    dec = result["decisions"]
    out += [f"DECISION TRACE  engines {dec['engines']}, decided by {dec['decidedBy']}"]
    out += _table(dec["applied"], ["concept", "principal", "engine", "policy", "decision"])
    for x in dec["prefiltered"]:
        out.append(f"  pre-filter: {x['concept']} {x['status']} ({x['reason']})")
    for x in dec["excludedByScope"]:
        out.append(f"  scope removed {x['term']} {x['element']} "
                   f"(held by {x['heldBy']}, missing for {x['missingFor']})")  # fmt: skip
    out.append("")
    out.append("TOOL CALLS")
    for c in result["calls"]:
        out.append(
            f"  {c['tool']:<24} {c['status']:<6} "
            f"{c.get('rows') if c.get('rows') is not None else c.get('error') or ''}"
        )
    if result.get("skill"):
        out.append(f"  (procedure from Agent Skill {result['skill']})")
    out.append("")
    out.append("IDS")
    out.append(f"  plan      {plan['planId']}   request {plan['requestId']}")
    out.append(f"  trace     {result.get('traceId') or '(telemetry off)'}")
    ep = result.get("episode")
    if ep:
        out.append(
            f"  episode   {ep.get('episode') or ep.get('note')}"
            + (f"  FOLLOWED {ep['plan']}" if ep.get("plan") else "")
        )
    for ln in result.get("lineage", []):
        out.append(f"  lineage   run {ln['runId']}  {ln['tool']} reads {ln['dataset']}")
    if not o["lineage"]:
        out.append("  lineage   (off)")
    if result.get("a2a"):
        a = result["a2a"]
        out += ["", f"AGENT → AGENT  {a['state']}  {a.get('taskId', '')}",
                f"  {a['target']}", f"  {a['text']}"]  # fmt: skip
        data = a.get("data") or {}
        if data.get("chain"):
            out.append(
                f"  chain {data['chain']}  plan {data.get('planId')}  trace {data.get('traceId')}"
            )
        if data.get("scope"):
            out.append(f"  scope {data['scope']}")
        for c in data.get("calls", []):
            out.append(
                f"  {c['tool']:<24} {c['status']:<6} {c.get('rows') or c.get('error') or ''}"
            )
    if result.get("exchange"):
        x = result["exchange"]
        out += ["", f"SEMANTIC EXCHANGE  Ossie {x['specVersion']}: {x['models']} models, "
                    f"{x['datasets']} datasets, {x['metrics']} metrics → {x['dir']}",
                f"  round trip (export → re-import → export): "
                f"{'identical' if x['roundTripIdentical'] else 'DIFFERS'}"]  # fmt: skip
        if x["roundTripDiff"]:
            out.append(x["roundTripDiff"])
        out.append("  diff, scenario source YAML → graph export:")
        out.append(x["sourceDiff"] or "  (none)")
    if query:
        out += ["", "NEO4J BROWSER QUERY (http://localhost:7474)", result["browserQuery"]]
    return "\n".join(out)
