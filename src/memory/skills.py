"""Ratified procedural knowledge -> Agent Skills folders (agentskills.io format).

Each certified procedural knowledge item becomes a folder holding SKILL.md: YAML
frontmatter (`name` matching the folder, `description`, `metadata` with string values)
and Markdown instructions. `metadata` carries provenance back to the graph (knowledge,
candidate, ratification, who ratified, the evidence) and the scope the skill covers,
which agents check before loading it. Exporting also mirrors each skill as
(:KnowledgeItem)-[:PUBLISHED_AS]->(:Skill); deprecated knowledge loses its skill.
"""

from __future__ import annotations

import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import yaml
from neo4j import Driver

from agent.skills import PREFIX, SKILLS_DIR
from connectors.base import Snapshot

from . import knowledge as memory_knowledge

HOME = "agent-skills"
MARKER = ".seam-graph-export"  # only folders we wrote are ever removed


def skill_name(item: dict) -> str:
    scope = item["scope"].replace(":", "-")
    name = re.sub(r"[^a-z0-9-]+", "-", f"{item['workflow']}-for-{scope}".lower()).strip("-")
    return re.sub(r"-{2,}", "-", name)[:64].rstrip("-")


def render(item: dict) -> str:
    tools = item["procedure"] or []
    front = {
        "name": skill_name(item),
        "description": (f"Ratified procedure for the {item['workflow']} workflow, as "
                        f"{item['agent']}: plan first, then {', '.join(tools)}. Use when "
                        f"running {item['workflow']} for {item['scope']}.")[:1024],  # fmt: skip
        "metadata": {
            PREFIX + "knowledge": item["uid"], PREFIX + "candidate": item["candidate"],
            PREFIX + "ratification": ",".join(item["ratifications"]),
            PREFIX + "ratified-by": item["ratifiedBy"],
            PREFIX + "ratified-at": str(item["validFrom"]),
            PREFIX + "scope": item["scope"], PREFIX + "workflow": item["workflow"],
            PREFIX + "agent": item["agent"], PREFIX + "tools": ",".join(tools),
            PREFIX + "evidence": f"{item['evidence']} episodes",
        },
    }  # fmt: skip
    steps = ["1. Call `plan_context` with the request's intent (and the concepts the tools "
             "below read). Keep the returned `planId`."]  # fmt: skip
    steps += [f"{i}. Call `{t}` with `plan_id`." for i, t in enumerate(tools, start=2)]
    body = "\n".join([
        f"# {item['workflow']}: ratified procedure", "", item["statement"], "", "## Steps", "",
        *steps, "",
        "Each tool runs the plan's selected source as you, so the source decides what you "
        "may read. If a tool refuses, report the refusal; do not work around it.", "",
        "## Provenance", "",
        f"- Knowledge item `{item['uid']}`, ratified by {item['ratifiedBy']} "
        f"({item['validFrom']}), scope `{item['scope']}`.",
        f"- Promoted from candidate `{item['candidate']}`, observed in {item['evidence']} "
        "governed runs.",
        "- Ask the seam graph's `explain_plan` and `check_memory_shareability` tools for the "
        "paths behind it.", "",
    ])  # fmt: skip
    return "---\n" + yaml.safe_dump(front, sort_keys=False, width=1000) + "---\n" + body


def export(driver: Driver, database: str, out_dir: Path = SKILLS_DIR,
           at: datetime | None = None) -> tuple[list[Path], Snapshot]:  # fmt: skip
    at = at or datetime.now(UTC)
    procedural = [k for k in memory_knowledge.items(driver, database, at=at)
                  if k["kind"] == "procedural"]  # fmt: skip
    out_dir.mkdir(parents=True, exist_ok=True)
    keep, written, snap = set(), [], Snapshot()
    for item in procedural:
        name = skill_name(item)
        folder = out_dir / name
        folder.mkdir(exist_ok=True)
        (folder / "SKILL.md").write_text(render(item))
        (folder / MARKER).write_text(item["uid"] + "\n")
        keep.add(name)
        written.append(folder)
        uid = f"{HOME}:{name}"
        snap.node("Skill", uid, HOME, name, {"name": name, "path": str(folder),
                                             "scope": item["scope"]})  # fmt: skip
        snap.cross("PUBLISHED_AS", "KnowledgeItem", item["uid"], "Skill", uid)
    for folder in out_dir.iterdir():
        if folder.is_dir() and (folder / MARKER).exists() and folder.name not in keep:
            shutil.rmtree(folder)  # knowledge was demoted: withdraw its skill
    return written, snap


class SkillsPublisher:
    name = "skills"
    home_system = HOME
    owned_labels = ("Skill",)
    owned_crossings = ("PUBLISHED_AS",)

    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot

    def extract(self) -> Snapshot:
        return self.snapshot
