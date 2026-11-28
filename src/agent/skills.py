"""Load Agent Skills (agentskills.io format) and choose one that covers a run.

A skill is a folder holding SKILL.md: YAML frontmatter (`name`, `description`,
`metadata`) then Markdown instructions. Skills exported from the graph carry their
provenance and scope in `metadata` (string values, per the format):

  seam-graph.knowledge / .candidate / .ratification   graph identities
  seam-graph.scope      shared | tenant:<id> | agent:<id> | user:<id>
  seam-graph.workflow   the workflow the procedure is for
  seam-graph.tools      the tool order, comma-separated
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = Path(os.environ.get("SKILLS_DIR", REPO_ROOT / "data" / "skills"))
PREFIX = "seam-graph."


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    metadata: dict
    body: str
    path: Path

    def meta(self, key: str, default: str = "") -> str:
        return str(self.metadata.get(PREFIX + key, default))

    @property
    def tools(self) -> list[str]:
        return [t for t in self.meta("tools").split(",") if t]

    def covers(self, *, agent: str, tenants: list[str], user: str | None = None) -> bool:
        kind, _, ident = self.meta("scope", "shared").partition(":")
        return (kind == "shared" or (kind == "agent" and ident == agent)
                or (kind == "tenant" and ident in tenants)
                or (kind == "user" and ident == user))  # fmt: skip


def parse(path: Path) -> Skill:
    text = (path / "SKILL.md").read_text()
    if not text.startswith("---\n"):
        raise ValueError(f"{path}: SKILL.md must start with YAML frontmatter")
    front, body = text[4:].split("\n---\n", 1)
    meta = yaml.safe_load(front)
    if meta.get("name") != path.name:
        raise ValueError(f"{path}: frontmatter name must match the folder name")
    return Skill(meta["name"], meta["description"], meta.get("metadata") or {}, body, path)


def load(directory: Path | None = None) -> list[Skill]:
    root = directory or SKILLS_DIR
    if not root.exists():
        return []
    return [parse(p) for p in sorted(root.iterdir()) if (p / "SKILL.md").exists()]


def choose(found: list[Skill], *, workflow: str, agent: str, tenants: list[str],
           user: str | None = None) -> Skill | None:  # fmt: skip
    """The narrowest skill for this workflow that covers the run."""
    order = {"user": 0, "agent": 1, "tenant": 2, "shared": 3}
    fit = [s for s in found if s.meta("workflow") == workflow
           and s.covers(agent=agent, tenants=tenants, user=user)]  # fmt: skip
    return min(fit, key=lambda s: order.get(s.meta("scope", "shared").split(":")[0], 9),
               default=None)  # fmt: skip
