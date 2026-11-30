"""The 3D visual's export logic and page files, without the stack."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from demo.visual import VISUAL_DIR, Edges, fingerprint, kind_of, run_record


def test_edges_keep_their_stored_direction_whatever_the_walk():
    e = Edges()
    fwd = e.add("a", "COVERS", "b")
    back = e.add("m", "<IN_BUSINESS_LINE", "bl")
    assert fwd == "a|COVERS|b"
    assert back == "bl|IN_BUSINESS_LINE|m"  # walked from the line to the mandate
    assert e.items[back]["from"] == "bl" and e.items[back]["to"] == "m"
    assert e.add("a", "COVERS", "b") == fwd and len(e.items) == 2  # no duplicates
    w = e.walk(["u", "GRANTED", "s", "COVERS", "m"])
    assert w == {"nodes": ["u", "s", "m"], "edges": ["u|GRANTED|s", "s|COVERS|m"]}


def test_kinds_come_from_labels_with_the_agent_principal_named():
    assert kind_of("openfga:agent:a1", ["Principal"]) == "Agent"
    assert kind_of("openfga:user:u1", ["Principal", "User"]) == "User"
    assert kind_of("datahub:x", ["Asset", "VirtualView"]) == "Asset"
    assert kind_of("x", []) == "Node"


def _result() -> dict:
    plan = {
        "planId": "plan:1", "requestId": "request:1", "mode": "delegated", "onBehalfOf": "u1",
        "filters": {"mandate_id": ["m1"]}, "historical": False, "via": [], "agent": "a1",
        "gaps": [], "knowledge": [{"uid": "k1", "kind": "procedural", "workflow": "wf"}],
        "selected": [{"concept": "c1", "asset": "v.pos", "route": "virtual_view",
                      "bindingCid": "B1"}],
        "policies": [{"policy": "opa:allow", "engine": "opa", "principal": "agent:a1",
                      "concept": "c1", "decision": "allow"},
                     {"policy": "openfga:worker", "engine": "openfga", "principal": "user:u1",
                      "concept": "c1", "decision": "allow"}],
        "concepts": [{"uid": "c1", "name": "position", "status": "included", "bindings": [
            {"cid": "B1", "assetUid": "a:v", "asset": "v.pos", "route": "virtual_view",
             "mode": "virtual", "score": 19, "jurisdiction": "US",
             "path": ["a:v", "SERVED_BY", "src:trino", "LOCATED_IN", "j:US"], "selected": True}]},
            {"uid": "c2", "name": "settlement", "status": "out_of_scope",
             "reason": "domain outside scope"}],
        "scope": {"mandates": ["m1"], "tenants": ["t1"], "domains": ["d"], "excluded": [],
                  "hosts": ["h"], "business_lines": ["b"],
                  "paths": {"mandate": {"m1": [["u", "GRANTED", "s", "COVERS", "m"]]}}},
    }  # fmt: skip
    return {"plan": plan, "traceId": "t" * 32, "hops": [], "calls": [], "lineage": [],
            "episode": {"episode": "otel:trace/t", "plan": "plan:1"}}  # fmt: skip


def test_a_run_record_carries_paths_by_role_and_the_plan_record():
    edges, names = Edges(), {}
    r = run_record(_result(), edges, names)
    assert r["paths"]["scope"][0]["principal"] == "u"
    (b,) = r["paths"]["bindings"]
    assert b["selected"] and b["nodes"] == ["c1", "a:v", "src:trino", "j:US"]
    assert b["edges"][0] == "c1|BOUND_TO|a:v"
    assert r["selectedAssets"] == {"a:v": "c1"}
    assert set(r["planEdges"]) == {"plan:1|SELECTED|a:v", "plan:1|APPLIED|openfga:worker",
                                   "plan:1|APPLIED|opa:allow", "plan:1|INCLUDED|k1"}  # fmt: skip
    assert r["episode"]["edge"] == "otel:trace/t|FOLLOWED|plan:1"
    assert r["decisions"]["c1"] == {"allow": 2, "deny": 0, "engines": ["opa", "openfga"]}
    assert edges.items["plan:1|SELECTED|a:v"]["synthetic"] is True
    assert names["a:v"] == "v.pos"
    assert r["fingerprint"] == fingerprint(_result()["plan"]) and len(r["fingerprint"]) == 12


def test_the_page_pins_its_libraries_and_loads_its_script():
    html = (VISUAL_DIR / "index.html").read_text()
    assert re.search(r"three@\d+\.\d+\.\d+/build/three\.module\.js", html)
    assert '<script type="module" src="app.js">' in html
    js = (VISUAL_DIR / "app.js").read_text()
    assert "fetch('runs.json'" in js and "STEPS" in js


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_script_parses(tmp_path):
    copy = tmp_path / "app.mjs"
    copy.write_text((VISUAL_DIR / "app.js").read_text())
    out = subprocess.run(["node", "--check", str(copy)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
