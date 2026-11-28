"""Memory: episodes -> candidates -> ratification -> knowledge -> Agent Skills.

  uv run python -m memory mine                     # candidates from ingested episodes
  uv run python -m memory candidates
  uv run python -m memory shareability CANDIDATE
  uv run python -m memory ratify CANDIDATE --by u_an_sam --scope tenant:t_northwind --reason ...
                                           [--attest-aggregated]
  uv run python -m memory deprecate KNOWLEDGE --by u_an_sam --reason ...
  uv run python -m memory knowledge
  uv run python -m memory export-skills [--out DIR]

Episodes come from traces: `uv run python -m connectors sync --only otel`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent.skills import SKILLS_DIR
from graph.driver import NEO4J_DATABASE, driver
from graph.sync import apply

from . import knowledge, shareability, skills
from .candidates import MemoryMiner


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument("--database", default=NEO4J_DATABASE)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("mine")
    sub.add_parser("candidates")
    sh = sub.add_parser("shareability")
    sh.add_argument("candidate")
    ra = sub.add_parser("ratify")
    ra.add_argument("candidate")
    ra.add_argument("--by", required=True)
    ra.add_argument("--scope", required=True)
    ra.add_argument("--reason", required=True)
    ra.add_argument("--attest-aggregated", action="store_true")
    de = sub.add_parser("deprecate")
    de.add_argument("knowledge")
    de.add_argument("--by", required=True)
    de.add_argument("--reason", required=True)
    sub.add_parser("knowledge")
    ex = sub.add_parser("export-skills")
    ex.add_argument("--out", type=Path, default=SKILLS_DIR)
    args = ap.parse_args()
    db = args.database

    with driver() as d:
        try:
            if args.command == "mine":
                miner = MemoryMiner(d, db)
                print(apply(d, miner, miner.extract(), database=db))
            elif args.command == "candidates":
                with d.session(database=db) as s:
                    rows = s.run("""MATCH (k:Candidate) WHERE k.retiredAt IS NULL
                                    OPTIONAL MATCH (ki:KnowledgeItem)-[:PROMOTED_FROM]->(k)
                                    RETURN k.uid AS uid, k.kind AS kind, k.evidence AS n,
                                           k.statement AS statement,
                                           collect(ki.status) AS knowledge
                                    ORDER BY kind, uid""").data()  # fmt: skip
                for r in rows:
                    state = "ratified" if "certified" in r["knowledge"] else "candidate"
                    print(f"{r['uid']}  {r['kind']:<10} {r['n']} ev  {state:<9} {r['statement']}")
            elif args.command == "shareability":
                print(json.dumps(shareability.check(d, db, args.candidate), indent=2, default=str))
            elif args.command == "ratify":
                print(json.dumps(knowledge.ratify(d, db, args.candidate, by=args.by,
                                                  scope=args.scope, reason=args.reason,
                                                  attest_aggregated=args.attest_aggregated),
                                 indent=2))  # fmt: skip
            elif args.command == "deprecate":
                print(knowledge.deprecate(d, db, args.knowledge, by=args.by, reason=args.reason))
            elif args.command == "knowledge":
                for k in knowledge.items(d, db, status=None):
                    print(f"{k['uid']}  {k['kind']:<10} {k['status']:<10} {k['scope']:<20} "
                          f"{k['statement']}")  # fmt: skip
            elif args.command == "export-skills":
                written, snap = skills.export(d, db, args.out)
                print(apply(d, skills.SkillsPublisher(snap), snap, database=db))
                for p in written:
                    print(f"wrote {p}/SKILL.md")
        except knowledge.RatificationRefused as e:
            sys.exit(f"refused: {e}")


if __name__ == "__main__":
    main()
