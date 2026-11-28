"""Stub agent: ask the planner for a context plan.

  uv run python -m agent ask "holdings and market value of my portfolios"
  uv run python -m agent ask "..." --on-behalf-of u_pm_jordan --via mcp
  uv run python -m agent explain PLAN_ID --via mcp
  uv run python -m agent run portfolio-review "holdings and exposure" [--skills] [--no-trace]

Intent classification is the planner's (deterministic, from the semantic model).
"""

from __future__ import annotations

import argparse
import json

from . import client


def summarize(plan: dict) -> str:
    who = plan["agent"] + (f" for {plan['onBehalfOf']}" if plan["onBehalfOf"] else "")
    out = [f"{plan['planId']}  ({who}, {plan['mode']})",
           f"  scope: mandates {plan['filters']['mandate_id']}"]  # fmt: skip
    for c in plan["concepts"]:
        top = next((b for b in c.get("bindings", []) if b["selected"]), None)
        if top:
            detail = (f"{top['asset']} via {top['route']} "
                      f"(score {top['score']}, {top['jurisdiction']})")  # fmt: skip
        else:
            detail = c.get("reason") or (c.get("decision") or {}).get("reason", "")
        out.append(f"  {c['name']:<22} {c['status']:<20} {detail}")
    for g in plan["gaps"]:
        out.append(f"  gap: {g}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument("--agent", default="a_portfolio_analyst")
    ap.add_argument("--on-behalf-of")
    ap.add_argument("--via", choices=["http", "mcp"], default="http")
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="command", required=True)
    a = sub.add_parser("ask")
    a.add_argument("intent")
    a.add_argument("--jurisdiction")
    e = sub.add_parser("explain")
    e.add_argument("plan_id")
    r = sub.add_parser("run", help="run a workflow (traced), optionally following skills")
    r.add_argument("workflow")
    r.add_argument("intent")
    r.add_argument("--skills", action="store_true", help="follow a ratified procedure")
    r.add_argument("--no-trace", action="store_true")
    args = ap.parse_args()

    if args.command == "run":
        from .runner import run

        out = run(args.agent, args.workflow, args.intent, on_behalf_of=args.on_behalf_of,
                  use_skills=args.skills, trace_enabled=not args.no_trace)  # fmt: skip
        print(f"trace {out.trace_id}  plan {(out.plan or {}).get('planId')}"
              + (f"  skill {out.skill}" if out.skill else ""))  # fmt: skip
        for c in out.calls:
            print(f"  {c['tool']:<24} {c['status']:<6} {c.get('rows') or c.get('error') or ''}")
        return
    bearer = client.acting_token(args.agent, args.on_behalf_of)
    if args.command == "ask":
        fn = client.plan_mcp if args.via == "mcp" else client.plan_http
        plan = fn(bearer, args.intent, args.jurisdiction)
        print(json.dumps(plan, indent=2, default=str) if args.json else summarize(plan))
    else:
        out = client.call_mcp(bearer, "explain_plan", {"plan_id": args.plan_id})
        print(json.dumps(out, indent=2) if args.json else "\n".join(out["explanation"]))


if __name__ == "__main__":
    main()
