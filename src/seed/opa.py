"""Write OPA's organisational data from the scenario.

OPA owns attributes it decides on. The wall side of each business line is one: the
graph tells OPA which business lines a principal is scoped to, and OPA's rules work out
which side of the wall that puts them on. Written into the policy directory OPA
watches, so it reloads without a restart.
"""

from __future__ import annotations

import json
from pathlib import Path

from .scenario import REPO_ROOT

ORG_FILE = REPO_ROOT / "compose" / "opa" / "policies" / "seam" / "org" / "data.json"


def write(sc: dict, path: Path = ORG_FILE) -> dict[str, int]:
    doc = {
        "business_lines": {
            b["id"]: {"name": b["name"], "wall_side": b["wall_side"]} for b in sc["business_lines"]
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n")
    return {"business_lines": len(doc["business_lines"])}
