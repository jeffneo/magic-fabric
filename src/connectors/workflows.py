"""Serverless Workflow 1.0 definitions -> Workflow / Step / Control mirror nodes.

The agent platform's process definitions (CNCF Serverless Workflow DSL 1.0) are the
home system. Mirrored:

  document                         -> (:Workflow); metadata.agent -> (:Agent)-[:EXECUTES]
  first task                       -> (:Workflow)-[:STARTS_AT]->(:Step)
  task order, `then`, switch cases -> (:Step)-[:NEXT {case}]->(:Step)
  call task -> use.functions[fn].metadata {mcpServer, mcpTool}
                                   -> (:Step)-[:USES]->(:Tool)
  document.metadata.controls       -> (:Control {protects: [step uid]}): the steps every
                                      path must pass the control to reach
  task metadata.controls           -> (:Control)-[:GUARDS]->(:Step)

Tools and agents are other connectors' identities; sync after mcp and a2a.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from . import a2a, mcp_tools
from .base import Snapshot

HOME = "workflow"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = REPO_ROOT / "scenarios" / "investment_ops" / "workflows"
FLOW_END = "end"


def workflow_uid(name: str) -> str:
    return f"{HOME}:{name}"


def step_uid(workflow: str, task: str) -> str:
    return f"{HOME}:{workflow}/{task}"


def control_uid(control: str) -> str:
    return f"{HOME}:control/{control}"


def _tasks(doc: dict) -> list[tuple[str, dict]]:
    out = []
    for item in doc.get("do", []):
        ((name, body),) = item.items()
        out.append((name, body or {}))
    return out


def _kind(body: dict) -> str:
    for k in ("call", "switch", "set", "wait", "emit", "listen", "run", "try", "for", "fork"):
        if k in body:
            return k
    return "task"


def workflows_to_snapshot(docs: list[dict]) -> Snapshot:
    snap = Snapshot()
    for doc in docs:
        meta_doc = doc["document"]
        wf = meta_doc["name"]
        meta = meta_doc.get("metadata", {})
        snap.node("Workflow", workflow_uid(wf), HOME, f"{meta_doc['namespace']}/{wf}", {
            "name": wf, "title": meta_doc.get("title", ""), "summary": meta_doc.get("summary", ""),
            "version": meta_doc.get("version", ""), "dsl": meta_doc.get("dsl", ""),
            "skill": meta.get("skill", ""),
        })  # fmt: skip
        if meta.get("agent"):
            snap.cross("EXECUTES", "Agent", a2a.agent_uid(meta["agent"]), "Workflow",
                       workflow_uid(wf), {"skill": meta.get("skill", "")})  # fmt: skip
        for c in meta.get("controls", []):
            snap.node(
                "Control",
                control_uid(c["id"]),
                HOME,
                f"control/{c['id']}",
                {
                    "name": c["name"],
                    "description": c.get("description", ""),
                    "workflow": wf,
                    "protects": [step_uid(wf, t) for t in c.get("protects", [])],
                },
            )

        functions = (doc.get("use") or {}).get("functions", {})
        tasks = _tasks(doc)
        names = [n for n, _ in tasks]
        for i, (name, body) in enumerate(tasks):
            kind = _kind(body)
            snap.node("Step", step_uid(wf, name), HOME, f"{wf}/{name}",
                      {"name": name, "kind": kind, "workflow": wf, "ordinal": i})  # fmt: skip
            if i == 0:
                snap.cross("STARTS_AT", "Workflow", workflow_uid(wf), "Step", step_uid(wf, name))
            if kind == "call":
                fmeta = (functions.get(body["call"]) or {}).get("metadata", {})
                if fmeta.get("mcpTool"):
                    tool = mcp_tools.tool_uid(fmeta["mcpServer"], fmeta["mcpTool"])
                    snap.cross("USES", "Step", step_uid(wf, name), "Tool", tool)
            for c in (body.get("metadata") or {}).get("controls", []):
                snap.cross("GUARDS", "Control", control_uid(c), "Step", step_uid(wf, name))

            # Transitions: switch cases, else `then`, else the next task in order.
            targets: list[tuple[str, str]] = []
            if kind == "switch":
                for case in body["switch"]:
                    ((case_name, spec),) = case.items()
                    targets.append((case_name, spec.get("then", FLOW_END)))
            elif "then" in body:
                targets.append(("", body["then"]))
            elif i + 1 < len(tasks):
                targets.append(("", names[i + 1]))
            for case_name, target in targets:
                if target in (FLOW_END, "exit"):
                    continue
                if target == "continue":
                    target = names[i + 1] if i + 1 < len(tasks) else FLOW_END
                    if target == FLOW_END:
                        continue
                if target not in names:
                    raise ValueError(f"{wf}/{name}: transition to unknown task {target!r}")
                snap.cross("NEXT", "Step", step_uid(wf, name), "Step", step_uid(wf, target),
                           {"case": case_name}, key=case_name)  # fmt: skip
    return snap


class WorkflowsConnector:
    name = "workflows"
    home_system = HOME
    owned_labels = ("Workflow", "Step", "Control")
    owned_crossings = ("STARTS_AT", "NEXT", "USES", "GUARDS", "EXECUTES")

    def __init__(self, directory: Path = DEFAULT_DIR):
        self.directory = directory

    def extract(self) -> Snapshot:
        docs = [yaml.safe_load(p.read_text()) for p in sorted(self.directory.glob("*.sw.yaml"))]
        return workflows_to_snapshot(docs)
