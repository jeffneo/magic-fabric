"""The 3D visual: real demo runs, exported for a browser page that animates them.

`uv run demo visual` runs the canonical request for the autonomous agent and for the
agent acting for Jordan (telemetry and lineage on), runs a slice of the option matrix
for the plan fingerprints, pulls from Neo4j every node and crossing those plans touch
(with every version of each crossing, for the as-of slider), writes
data/visual/runs.json, and serves src/demo/visual/ with it.

Nothing on the page is invented: every glow is a crossing on a real plan's path, every
thickness is that crossing's certification status at the chosen moment.
"""

from __future__ import annotations

import functools
import hashlib
import http.server
import json
import sys
import webbrowser
from datetime import UTC, datetime
from pathlib import Path

from graph import queries
from planner.entitlement import path_steps

from . import hops, matrix
from .options import AGENT, INTENT, WORKFLOW, Options

VISUAL_DIR = Path(__file__).parent / "visual"
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_FILE = REPO_ROOT / "data" / "visual" / "runs.json"
PRINCIPALS = ("autonomous", "portfolio_manager")
KIND_PRIORITY = ("ContextPlan", "Episode", "KnowledgeItem", "User", "Process", "Host",
                 "Scope", "BusinessLine", "Mandate", "Domain", "Concept", "Asset",
                 "Source", "Jurisdiction", "DataClass", "PolicyRef")  # fmt: skip


def kind_of(uid: str, labels: list[str]) -> str:
    if uid.startswith("openfga:agent:"):
        return "Agent"  # an agent's policy principal (the A2A card mirrors as :Agent)
    return next((k for k in KIND_PRIORITY if k in labels), labels[0] if labels else "Node")


def fingerprint(plan: dict | None) -> str | None:
    fp = matrix.plan_fingerprint(plan)
    if fp is None:
        return None
    return hashlib.sha256(json.dumps(fp, sort_keys=True, default=str).encode()).hexdigest()[:12]


class Edges:
    """Crossings in their stored direction, keyed `from|TYPE|to`."""

    def __init__(self):
        self.items: dict[str, dict] = {}

    def add(self, a: str, rel: str, b: str, synthetic: bool = False) -> str:
        frm, to, typ = (b, a, rel[1:]) if rel.startswith("<") else (a, b, rel)
        eid = f"{frm}|{typ}|{to}"
        self.items.setdefault(eid, {"id": eid, "from": frm, "to": to, "type": typ,
                                    "synthetic": synthetic, "versions": []})  # fmt: skip
        return eid

    def walk(self, steps: list) -> dict:
        """A walked path [uid, REL, uid, '<REL', uid, ...] -> its nodes and edge ids."""
        nodes = steps[0::2]
        edges = [self.add(steps[i - 1], steps[i], steps[i + 1]) for i in range(1, len(steps), 2)]
        return {"nodes": nodes, "edges": edges}


def run_record(result: dict, edges: Edges, names: dict[str, str]) -> dict:
    """What the page needs from one demo run: paths by role, decisions, ids."""
    plan = result["plan"]
    scope = []
    for term, elements in plan["scope"]["paths"].items():
        for element, paths in elements.items():
            for p in paths:
                if p:
                    scope.append({"term": term, "element": element, "principal": p[0],
                                  **edges.walk(p)})  # fmt: skip
    bindings, selected_assets = [], {}
    selected_cids = {s["bindingCid"] for s in plan["selected"]}
    for c in plan["concepts"]:
        for b in c.get("bindings", []):
            names[b["assetUid"]] = b["asset"]
            walk = edges.walk([c["uid"], "BOUND_TO", *b["path"]])
            selected = b["cid"] in selected_cids
            if selected:
                selected_assets[b["assetUid"]] = c["uid"]
            bindings.append({"concept": c["uid"], "asset": b["assetUid"], "selected": selected,
                             "route": b["route"], "mode": b["mode"], "score": b["score"],
                             "jurisdiction": b["jurisdiction"], **walk})  # fmt: skip
    plan_uid = plan["planId"]
    names[plan_uid] = plan_uid
    plan_edges = [edges.add(plan_uid, "SELECTED", a, synthetic=True) for a in selected_assets]
    policies = sorted({p["policy"] for p in plan["policies"]})
    plan_edges += [edges.add(plan_uid, "APPLIED", p, synthetic=True) for p in policies]
    knowledge = [k["uid"] for k in plan.get("knowledge", [])]
    for k in plan.get("knowledge", []):
        names[k["uid"]] = f"{k['kind']} knowledge · {k['workflow']}"
    plan_edges += [edges.add(plan_uid, "INCLUDED", k, synthetic=True) for k in knowledge]
    episode = result.get("episode") or {}
    if episode.get("episode"):
        names[episode["episode"]] = f"episode {result['traceId'][:8]}"
        episode["edge"] = edges.add(episode["episode"], "FOLLOWED", plan_uid, synthetic=True)
    decisions: dict[str, dict] = {}
    for p in plan["policies"]:
        d = decisions.setdefault(p["concept"], {"allow": 0, "deny": 0, "engines": set()})
        d["allow" if p["decision"] == "allow" else "deny"] += 1
        d["engines"].add(p["engine"])
    return {
        "planId": plan_uid, "requestId": plan["requestId"], "mode": plan["mode"],
        "onBehalfOf": plan["onBehalfOf"], "fingerprint": fingerprint(plan),
        "mandates": plan["scope"]["mandates"], "tenants": plan["scope"]["tenants"],
        "domains": plan["scope"]["domains"], "excluded": plan["scope"]["excluded"],
        "concepts": [{"uid": c["uid"], "name": c["name"], "status": c["status"],
                      "reason": c.get("reason"), "domain": c.get("domain")}
                     for c in plan["concepts"]],
        "decisions": {k: {**v, "engines": sorted(v["engines"])} for k, v in decisions.items()},
        "policies": policies, "knowledge": knowledge, "planEdges": plan_edges,
        "paths": {"scope": scope, "bindings": bindings},
        "selectedAssets": selected_assets,
        "traceId": result.get("traceId"), "episode": episode,
        "lineage": result.get("lineage", []), "hops": result["hops"],
        "calls": result["calls"], "skill": result.get("skill"),
    }  # fmt: skip


def graph_extras(driver, database: str, records: dict, edges: Edges, names: dict) -> dict:
    """Candidates, concept domains and data-class governance for the plans' concepts."""
    concepts = sorted({c["uid"] for r in records.values() for c in r["concepts"]})
    assets = sorted({a for r in records.values() for a in r["selectedAssets"]})
    extras = {"candidates": [], "domains": [], "governance": []}
    with driver.session(database=database) as s:
        for row in s.run(queries.load("visual_candidates"), concepts=concepts):
            names.setdefault(row["asset"], row["name"])
            extras["candidates"].append({"concept": row["concept"], "asset": row["asset"],
                                         "edge": edges.add(row["concept"], "BOUND_TO",
                                                           row["asset"])})  # fmt: skip
        for row in s.run(queries.load("visual_in_domain"), concepts=concepts):
            extras["domains"].append({"concept": row["concept"], "domain": row["domain"],
                                      "edge": edges.add(row["concept"], "IN_DOMAIN",
                                                        row["domain"])})  # fmt: skip
        for row in s.run(queries.load("visual_governance"), assets=assets):
            extras["governance"].append({"asset": row["asset"],
                                         **edges.walk(path_steps(row["p"]))})  # fmt: skip
    return extras


def describe_graph(driver, database: str, edges: Edges, names: dict) -> dict:
    uids = sorted({u for e in edges.items.values() for u in (e["from"], e["to"])})
    nodes = {}
    with driver.session(database=database) as s:
        for row in s.run(queries.load("visual_nodes"), uids=uids):
            nodes[row["uid"]] = {"uid": row["uid"], "kind": kind_of(row["uid"], row["labels"]),
                                 "labels": row["labels"],
                                 "name": names.get(row["uid"], row["name"])}  # fmt: skip
        real = [{"id": e["id"], "from": e["from"], "to": e["to"], "type": e["type"]}
                for e in edges.items.values() if not e["synthetic"]]  # fmt: skip
        for row in s.run(queries.load("visual_edge_versions"), edges=real):
            edges.items[row["id"]]["versions"].append(
                {k: row[k] for k in ("status", "method", "assertedBy", "certifiedBy",
                                     "validFrom", "validTo")})  # fmt: skip
    for uid in uids:  # runtime records the plan wrote (plan, episode, knowledge)
        if uid not in nodes:
            kind = (
                "ContextPlan"
                if uid.startswith("plan:")
                else "Episode"
                if uid.startswith("otel:")
                else "KnowledgeItem"
            )
            nodes[uid] = {"uid": uid, "kind": kind, "labels": [kind], "name": names.get(uid, uid)}
    return nodes


def modularity(principals=PRINCIPALS, workers: int = 4) -> dict:
    """Plan fingerprints across interchangeable choices, per principal."""
    gateways = ["none"] + [g for g in ("agentgateway", "agent-router") if _up(g)]
    options = [Options(p, route, "none", gw, eng, tok, telemetry=False)
               for p in principals for route in ("mcp", "http") for gw in gateways
               for eng in ("both", "openfga", "opa")
               for tok in (("rfc8693", "obo") if p != "autonomous" else ("rfc8693",))
               if route == "mcp" or gw == "none"]  # fmt: skip
    out: dict[str, list] = {p: [] for p in principals}
    for r in matrix.run_matrix(options, workers=workers):
        o = r["options"]
        out[o["principal"]].append({"route": o["route"], "gateway": o["gateway"],
                                    "engines": o["engines"], "token": o["token"],
                                    "fingerprint": fingerprint(r.get("plan"))})  # fmt: skip
    return {"gateways": gateways, "combinations": out}


def _up(gateway: str) -> bool:
    try:
        hops.GATEWAYS[gateway].check()
        return True
    except RuntimeError:
        return False


def export(out: Path = DATA_FILE, *, execute=None, driver=None, database: str | None = None,
           with_matrix: bool = True, progress=print) -> dict:  # fmt: skip
    from graph.driver import NEO4J_DATABASE
    from graph.driver import driver as make_driver

    if execute is None:
        from .run import execute
    database = database or NEO4J_DATABASE
    edges, names, records = Edges(), {}, {}
    for p in PRINCIPALS:
        progress(f"running the canonical request: {p}")
        result = execute(Options(p, telemetry=True, lineage=True))
        if not result.get("plan"):
            raise RuntimeError(f"{p}: no plan ({result.get('error')})")
        records[p] = run_record(result, edges, names)
    own = driver is None
    d = driver or make_driver()
    try:
        extras = graph_extras(d, database, records, edges, names)
        nodes = describe_graph(d, database, edges, names)
    finally:
        if own:
            d.close()
    data = {
        "generatedAt": datetime.now(UTC).isoformat(), "agent": AGENT, "workflow": WORKFLOW,
        "intent": INTENT, "runs": records, "nodes": nodes,
        "edges": list(edges.items.values()), **extras,
    }  # fmt: skip
    if with_matrix:
        progress("running the option matrix for plan fingerprints")
        data["modularity"] = modularity()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, default=str))
    progress(f"wrote {out} ({len(nodes)} nodes, {len(edges.items)} crossings)")
    return data


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, data_file: Path, **kwargs):
        self.data_file = data_file
        super().__init__(*args, directory=str(VISUAL_DIR), **kwargs)

    def do_GET(self):  # noqa: N802 (http.server's name)
        if self.path.split("?")[0] == "/runs.json":
            body = self.data_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, *args):  # keep the terminal quiet
        pass


def serve(port: int = 8770, data_file: Path = DATA_FILE, open_browser: bool = True) -> None:
    if not data_file.exists():
        sys.exit(f"{data_file} not found: run `uv run demo visual` (without --no-export)")
    handler = functools.partial(_Handler, data_file=data_file)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"serving the 3D visual at {url}  (Ctrl-C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
