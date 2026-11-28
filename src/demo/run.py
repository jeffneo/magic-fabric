"""One demo run: the canonical request, carried by the chosen standards.

Shows the context plan, the decision trace (which engine decided, under which
policies), the graph paths as a ready-to-run Neo4j Browser query, trace and lineage
ids, and a hop table. Every choice is a parameter of the agent side; the planner is
the same code for every run.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from agent import a2a
from agent import runner as agent_runner
from agent.lineage import Emitter

from . import hops
from .options import AGENT, INTENT, SECOND_AGENT, SECOND_SKILL, WORKFLOW, Options


def execute(opts: Options, *, skills_dir: Path | None = None,
            episode_timeout: float = 30) -> dict:  # fmt: skip
    gw = hops.GATEWAYS[opts.gateway]
    if opts.route == "mcp" or (opts.a2a != "none" and gw.carries_a2a):
        gw.check()
    token = hops.issue(opts)
    emitter = Emitter() if opts.lineage else None
    via_gateway = opts.route == "mcp"
    out = agent_runner.run(
        AGENT, WORKFLOW, INTENT, on_behalf_of=opts.user, use_skills=opts.skills,
        trace_enabled=opts.telemetry, skills_dir=skills_dir, bearer=token.bearer,
        planner_route=opts.route, planner_url=gw.planner_mcp_url if via_gateway else None,
        planner_tool=gw.planner_tool if via_gateway else None,
        decision_context={"engines": opts.engine_list}, lineage=emitter,
    )  # fmt: skip
    result: dict = {
        "options": opts.as_dict(), "agent": AGENT, "workflow": WORKFLOW, "intent": INTENT,
        "plan": out.plan, "error": out.error, "skill": out.skill,
        "calls": out.calls, "traceId": out.trace_id if opts.telemetry else None,
        "lineage": emitter.emitted if emitter else [],
    }  # fmt: skip
    if out.plan:
        result["decisions"] = decision_trace(out.plan)
        result["browserQuery"] = browser_query(out.plan)
        if opts.a2a != "none":
            result["a2a"] = a2a_hop(opts, gw, token.bearer, out)
    if opts.telemetry and out.plan:
        result["episode"] = ingest_episode(out.trace_id, timeout=episode_timeout)
    if opts.exchange:
        from . import exchange

        result["exchange"] = exchange.run()
    result["hops"] = hops.hop_table(opts, token, result)
    return result


# --- Decision trace ------------------------------------------------------------------


def decision_trace(plan: dict) -> dict:
    """Which engine decided what, for whom, under which policy; plus what the
    entitlement pre-filter removed before any engine was asked."""
    names = {c["uid"]: c["name"] for c in plan["concepts"]}
    rows = [{"concept": names.get(p["concept"], p["concept"]), "principal": p["principal"],
             "engine": p["engine"], "policy": p["policy"], "decision": p["decision"]}
            for p in plan["policies"]]  # fmt: skip
    prefiltered = [{"concept": c["name"], "status": c["status"], "reason": c.get("reason")}
                   for c in plan["concepts"] if c["status"] != "included"]  # fmt: skip
    return {
        "engines": plan.get("decisionContext", {}).get("engines"),
        "decidedBy": sorted({r["engine"] for r in rows}),
        "applied": rows,
        "prefiltered": prefiltered,
        "excludedByScope": plan["scope"]["excluded"],
    }


# --- Graph paths, as a Neo4j Browser query ------------------------------------------------


def _q(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _path_pattern(steps: list) -> str:
    """[uid, REL, uid, '<REL', uid, ...] -> an exact, currently valid path pattern."""
    out = [f"({{uid: {_q(steps[0])}}})"]
    for i in range(1, len(steps), 2):
        rel, node = steps[i], steps[i + 1]
        var = f"r{i // 2}"
        cond = f"[{var}:{rel.lstrip('<')} WHERE {var}.validTo IS NULL]"
        out.append(f"<-{cond}-" if rel.startswith("<") else f"-{cond}->")
        out.append(f"({{uid: {_q(node)}}})")
    return "".join(out)


def browser_query(plan: dict) -> str:
    """A Cypher query for Neo4j Browser (http://localhost:7474) that draws the paths
    behind the plan: who asked, the entitlement paths that set the scope, the certified
    bindings and the sources' residency, the data classes and the policies applied."""
    pid = _q(plan["planId"])
    seen, scope_paths = set(), []
    for term in ("host", "mandate", "domain"):
        for paths in plan["scope"]["paths"].get(term, {}).values():
            for p in paths:
                key = tuple(p)
                if p and key not in seen:
                    seen.add(key)
                    scope_paths.append(p)
    union = "\n    UNION\n".join(f"    MATCH p = {_path_pattern(p)} RETURN p"
                                 for p in scope_paths) or "    RETURN null AS p"  # fmt: skip
    return f"""// Graph paths behind {plan["planId"]}. Paste into Neo4j Browser.
MATCH (plan:ContextPlan {{uid: {pid}}})
CALL (plan) {{
  MATCH p = (plan)-[:FOR]->(:Request)-[:BY]->()
  RETURN collect(p) AS request
}}
CALL () {{
  CALL () {{
{union}
  }}
  RETURN collect(p) AS scope
}}
CALL (plan) {{
  MATCH (plan)-[s:SELECTED]->(a:Asset)
  MATCH p = (:Concept)-[b:BOUND_TO WHERE b.cid = s.bindingCid]->(a)
            -[x1:SAME_AS WHERE x1.validTo IS NULL]-{{0,1}}(:Asset)
            -[x2:SERVED_BY WHERE x2.validTo IS NULL]->(:Source)
            -[x3:LOCATED_IN WHERE x3.validTo IS NULL]->(:Jurisdiction)
  RETURN collect(p) AS sources
}}
CALL (plan) {{
  OPTIONAL MATCH p = (plan)-[:SELECTED]->(:Asset)
                     -[x4:CLASSIFIED_AS WHERE x4.validTo IS NULL]->(:DataClass)
                     <-[x5:GOVERNS WHERE x5.validTo IS NULL]-(:PolicyRef)
  RETURN collect(p) AS governance
}}
CALL (plan) {{
  OPTIONAL MATCH p = (plan)-[:APPLIED]->(:PolicyRef)
  RETURN collect(p) AS applied
}}
CALL (plan) {{
  OPTIONAL MATCH p = (plan)-[:INCLUDED]->(:KnowledgeItem)-[:PROMOTED_FROM]->(:Candidate)
  RETURN collect(p) AS knowledge
}}
RETURN request, scope, sources, governance, applied, knowledge"""


# --- Agent to agent ------------------------------------------------------------------------


def a2a_hop(opts: Options, gw: hops.Gateway, bearer: str, out) -> dict:
    plan = out.plan
    if opts.a2a == "delegate":
        url = f"{gw.a2a_base}/{SECOND_AGENT}/a2a"
        text = "Check settlement status and any failed settlements for these portfolios"
        data = {"skill": SECOND_SKILL, "decisionContext": {"engines": opts.engine_list},
                "telemetry": opts.telemetry, "traceId": out.trace_id,
                "planId": plan["planId"]}  # fmt: skip
    else:
        url = f"{gw.a2a_base}/queues/human-review/a2a"
        text = f"Review plan {plan['planId']} before its results are used"
        data = {"planId": plan["planId"], "traceId": out.trace_id,
                "mandates": plan["filters"]["mandate_id"]}  # fmt: skip
    try:
        task = a2a.send_message(url, bearer, text, data)
    except Exception as exc:  # an A2A error is reported, not raised: the run stands
        return {"target": url, "state": "ERROR", "text": str(exc)[:300]}
    return {"target": url, "taskId": task["id"], "state": task["status"]["state"],
            "text": a2a.task_text(task), "data": a2a.task_data(task)}  # fmt: skip


# --- Telemetry -> Episode --------------------------------------------------------------------


def ingest_episode(trace_id: str, timeout: float = 30) -> dict:
    """Pull this run's spans from the collector's file export into the graph (the OTel
    connector, scoped to one trace) and return the Episode linked to the plan."""
    from connectors.otel import TRACE_DIR, OtelConnector, spans_from_lines, spans_to_snapshot
    from graph.driver import NEO4J_DATABASE
    from graph.driver import driver as make_driver
    from graph.sync import apply

    deadline = time.monotonic() + timeout
    d = make_driver()
    try:
        while True:
            lines = []
            for p in sorted(TRACE_DIR.glob("*.jsonl*")):
                lines += [ln for ln in p.read_text().splitlines() if trace_id in ln]
            spans = [s for s in spans_from_lines(lines) if s.get("traceId") == trace_id]
            snap = spans_to_snapshot(spans)
            if snap.nodes:
                apply(d, OtelConnector(), snap, database=NEO4J_DATABASE)
                with d.session(database=NEO4J_DATABASE) as s:
                    rows = s.run("""MATCH (e:Episode {traceId: $t})
                                    OPTIONAL MATCH (e)-[:FOLLOWED]->(p:ContextPlan)
                                    RETURN e.uid AS episode, p.uid AS plan,
                                           e.toolCalls AS toolCalls, e.status AS status""",
                                 t=trace_id).data()  # fmt: skip
                if rows:
                    return {"traceId": trace_id, "spans": len(spans), **rows[0]}
            if time.monotonic() > deadline:
                return {
                    "traceId": trace_id,
                    "episode": None,
                    "note": f"no spans for this trace in {TRACE_DIR} after {timeout}s",
                }
            time.sleep(1)
    finally:
        d.close()


def to_json(result: dict) -> str:
    return json.dumps(result, indent=2, default=str)
