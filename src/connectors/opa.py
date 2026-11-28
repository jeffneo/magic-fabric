"""OPA bundle metadata -> PolicyRef and DataClass mirror nodes.

Policy logic stays in OPA. The graph mirrors references: each annotated rule becomes a
(:PolicyRef {engine: "opa", package, rule}), each data class in data.seam.dataclasses a
(:DataClass), and a rule's ``custom.governs`` annotation a GOVERNS crossing.

Rule metadata uses OPA's standard ``# METADATA`` annotation blocks. OPA's REST API
returns each module's raw source but omits annotations from the AST, so they are parsed
from the raw source here.
"""

from __future__ import annotations

import os
import re

import httpx
import yaml

from .base import Snapshot

HOME = "opa"
OPA_URL = os.environ.get("OPA_URL", "http://localhost:8181")
DATACLASS_DOC = "seam/dataclasses"

_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.M)
_RULE_HEAD = re.compile(r"^\s*(?:default\s+)?([A-Za-z_]\w*)")


def policyref_uid(package: str, rule: str) -> str:
    return f"{HOME}:{package}/{rule}"


def dataclass_uid(class_id: str) -> str:
    return f"{HOME}:dataclass/{class_id}"


def parse_annotations(raw: str) -> tuple[str, dict, list[tuple[str, dict]]]:
    """(package, package annotation, [(rule, rule annotation)]) from Rego source."""
    package = _PACKAGE.search(raw).group(1)
    lines = raw.splitlines()
    package_meta: dict = {}
    rules: list[tuple[str, dict]] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() != "# METADATA":
            i += 1
            continue
        block = []
        i += 1
        while i < len(lines) and lines[i].lstrip().startswith("#"):
            block.append(re.sub(r"^\s*# ?", "", lines[i]))
            i += 1
        meta = yaml.safe_load("\n".join(block)) or {}
        while i < len(lines) and not lines[i].strip():
            i += 1
        target = lines[i] if i < len(lines) else ""
        if target.lstrip().startswith("package"):
            package_meta = meta
        elif m := _RULE_HEAD.match(target):
            rules.append((m.group(1), meta))
    return package, package_meta, rules


def policies_to_snapshot(modules: list[dict], classes: list[dict]) -> Snapshot:
    snap = Snapshot()
    known = {c["id"] for c in classes}
    for c in classes:
        snap.node("DataClass", dataclass_uid(c["id"]), HOME, f"dataclass/{c['id']}", {
            "name": c["id"], "title": c.get("name", ""),
            "sensitivity": c.get("sensitivity", ""), "description": c.get("description", ""),
            "tenantData": bool(c.get("tenant_data", True)),
            "neverShare": bool(c.get("never_share", False)),
        })  # fmt: skip
    for mod in modules:
        package, pmeta, rules = parse_annotations(mod["raw"])
        for rule, meta in rules:
            uid = policyref_uid(package, rule)
            snap.node("PolicyRef", uid, HOME, f"{package}/{rule}", {
                "engine": "opa", "package": package, "rule": rule,
                "path": f"data.{package}.{rule}", "module": mod["id"],
                "title": meta.get("title", ""),
                "description": (meta.get("description") or "").strip(),
                "packageTitle": pmeta.get("title", ""),
            })  # fmt: skip
            for class_id in (meta.get("custom") or {}).get("governs", []) or []:
                if class_id not in known:
                    raise ValueError(f"{uid} governs unknown data class {class_id}")
                snap.cross("GOVERNS", "PolicyRef", uid, "DataClass", dataclass_uid(class_id))
    return snap


class OpaConnector:
    name = "opa"
    home_system = HOME
    owned_labels = ("PolicyRef", "DataClass")
    owned_crossings = ("GOVERNS",)

    def extract(self) -> Snapshot:
        with httpx.Client(base_url=OPA_URL, timeout=30) as c:
            modules = c.get("/v1/policies").raise_for_status().json()["result"]
            doc = c.get(f"/v1/data/{DATACLASS_DOC}").raise_for_status().json()
        return policies_to_snapshot(modules, doc.get("result", {}).get("classes", []))
