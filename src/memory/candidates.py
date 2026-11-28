"""Episodes -> candidate knowledge, with evidence. The graph proposes; people certify.

A "connector" whose home system is the graph's own episodic memory. Deterministic
rules, each needing repeated evidence (``MIN_EVIDENCE`` episodes):

  procedural  a workflow run that succeeded end to end with the same tool order
              -> "to run W as A: plan, then call t1, t2, ... in that order"
  semantic    a concept served from the same asset in several governed runs
              -> "concept C is served from asset X via route R"
  semantic    a concept plans could not include, run after run
              -> "plans cannot include C: no certified source / out of scope"

Candidates hold no instance data (no rows, no values): only models and procedures.
Each is (:Candidate)-[:DERIVED_FROM]->(:Episode) for every piece of evidence and
(:Candidate)-[:ABOUT]->(:Concept).
"""

from __future__ import annotations

import hashlib
import json

from neo4j import Driver

from connectors.base import Snapshot
from graph import queries

HOME = "memory"
MIN_EVIDENCE = 2


def candidate_uid(key: str) -> str:
    return f"{HOME}:candidate/{hashlib.sha256(key.encode()).hexdigest()[:16]}"


def episodes(driver: Driver, database: str) -> list[dict]:
    with driver.session(database=database) as s:
        rows = [r.data() for r in s.run(queries.load("memory_episodes"))]
    for r in rows:
        r["plan_body"] = json.loads(r.pop("body"))
    return rows


def mine(rows: list[dict], min_evidence: int = MIN_EVIDENCE) -> Snapshot:
    snap = Snapshot()
    groups: dict[str, dict] = {}

    def add(key: str, kind: str, statement: str, about: set[str], episode: str, **extra):
        g = groups.setdefault(key, {"kind": kind, "statement": statement, "about": set(),
                                    "episodes": [], **extra})  # fmt: skip
        g["about"] |= about
        if episode not in g["episodes"]:
            g["episodes"].append(episode)

    for r in rows:
        body = r["plan_body"]
        included = {c["uid"] for c in body["concepts"] if c["status"] == "included"}
        calls = [c.split(":") for c in r["toolCalls"]]
        if r["status"] == "ok" and calls and all(st == "ok" for _, st in calls):
            tools = [t for t, _ in calls if t != "plan_context"]
            key = f"procedural|{r['agent']}|{r['workflow']}|{','.join(tools)}"
            order = ", ".join(tools)
            statement = (f"To run {r['workflow']} as {r['agent']}: plan the context first, "
                         f"then call {order} in that order, each with the plan id.")  # fmt: skip
            add(key, "procedural", statement, included, r["episode"], workflow=r["workflow"],
                agent=r["agent"], procedure=tools)  # fmt: skip
        for sel in body.get("selected", []):
            name = sel["concept"].split("/")[-1]
            key = f"semantic|source|{sel['concept']}|{sel['asset']}|{sel['route']}"
            statement = (f"{name} is served from {sel['asset']} (route {sel['route']}) "
                         "in governed plans.")  # fmt: skip
            add(key, "semantic", statement, {sel["concept"]}, r["episode"])
        for c in body["concepts"]:
            if c["status"] in ("no_certified_source", "out_of_scope"):
                key = f"semantic|gap|{c['uid']}|{c['status']}"
                why = ("it has no certified source" if c["status"] == "no_certified_source"
                       else "its domain is outside the agent's scope")  # fmt: skip
                add(key, "semantic", f"Plans cannot include {c['name']}: {why}.", {c["uid"]},
                    r["episode"])  # fmt: skip

    for key, g in sorted(groups.items()):
        if len(g["episodes"]) < min_evidence:
            continue
        uid = candidate_uid(key)
        props = {"kind": g["kind"], "statement": g["statement"], "key": key,
                 "evidence": len(g["episodes"]), "workflow": g.get("workflow", ""),
                 "agent": g.get("agent", ""), "procedure": g.get("procedure", [])}  # fmt: skip
        snap.node("Candidate", uid, HOME, key, props)
        for e in g["episodes"]:
            snap.cross("DERIVED_FROM", "Candidate", uid, "Episode", e, method="inferred")
        for c in sorted(g["about"]):
            snap.cross("ABOUT", "Candidate", uid, "Concept", c, method="inferred")
    return snap


class MemoryMiner:
    """Mines candidates from the episodes already in the graph."""

    name = "memory"
    home_system = HOME
    owned_labels = ("Candidate",)
    owned_crossings = ("DERIVED_FROM", "ABOUT")

    def __init__(self, driver: Driver, database: str, min_evidence: int = MIN_EVIDENCE):
        self.driver, self.database, self.min_evidence = driver, database, min_evidence

    def extract(self) -> Snapshot:
        return mine(episodes(self.driver, self.database), self.min_evidence)
