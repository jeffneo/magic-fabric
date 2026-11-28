"""Process verification (CLAUDE.md traversal 4) over a workflow's NEXT graph.

reachability   which steps can be reached from the start, and which cannot
cycles         every loop, as the path around it
dominance      does a control dominate a terminal step: does every path from the
               start to that step pass a step the control guards? If not, the
               shortest bypassing path is the counterexample.
"""

from __future__ import annotations

from neo4j import Driver

from planner.entitlement import path_steps

from . import queries


def _rows(driver: Driver, database: str, name: str, **params) -> list:
    with driver.session(database=database) as s:
        return list(s.run(queries.load(name), **params))


def dominates(driver: Driver, database: str, workflow: str, control: str,
              terminal: str) -> dict:  # fmt: skip
    rec = _rows(driver, database, "process_dominance", workflow=workflow, control=control,
                terminal=terminal)  # fmt: skip
    if not rec:
        return {"control": control, "terminal": terminal, "dominates": True}
    return {"control": control, "terminal": terminal, "dominates": False,
            "bypass": rec[0]["bypass"], "path": path_steps(rec[0]["p"])}  # fmt: skip


def verify(driver: Driver, database: str, workflow: str) -> dict:
    steps = [r.data() for r in _rows(driver, database, "process_steps", workflow=workflow)]
    if not steps:
        return {"workflow": workflow, "found": False}
    loops, seen = [], set()
    for r in _rows(driver, database, "process_cycles", workflow=workflow):
        members = frozenset(r["loop"])
        if members not in seen:  # one entry per loop, whichever step it starts from
            seen.add(members)
            loops.append({"loop": r["loop"], "path": path_steps(r["p"])})
    controls = sorted({c for s in steps for c in s["guardedBy"]})
    terminals = [s for s in steps if s["terminal"] and s["reachable"]]
    dominance = [dominates(driver, database, workflow, c, s["uid"])
                 for s in steps for c in s["protectedBy"]]  # fmt: skip
    return {
        "workflow": workflow, "found": True,
        "steps": [s["name"] for s in steps],
        "unreachable": [s["name"] for s in steps if not s["reachable"]],
        "terminals": [t["name"] for t in terminals],
        "cycles": loops, "controls": controls, "dominance": dominance,
        "violations": [d for d in dominance if not d["dominates"]],
    }  # fmt: skip
