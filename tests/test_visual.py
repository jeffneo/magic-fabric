"""The 3D visual's export against the running stack, and its local server."""

from __future__ import annotations

import functools
import http.server
import json
import threading
import urllib.request

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable

from demo import visual
from graph.driver import driver as make_driver

pytestmark = pytest.mark.stack


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    d = make_driver()
    try:
        d.verify_connectivity()
        httpx.get("http://localhost:8003/health", timeout=3).raise_for_status()
    except (ServiceUnavailable, httpx.HTTPError):
        pytest.skip("Neo4j or the planner is not running")
    finally:
        d.close()
    out = tmp_path_factory.mktemp("visual") / "runs.json"
    data = visual.export(out, with_matrix=False, progress=lambda m: None)
    return out, data


def test_both_principals_are_recorded_with_their_scopes(exported):
    _, data = exported
    alone, for_jordan = data["runs"]["autonomous"], data["runs"]["portfolio_manager"]
    assert len(alone["mandates"]) == 4 and for_jordan["mandates"] == ["m_nw_global_equity"]
    assert alone["fingerprint"] != for_jordan["fingerprint"]
    removed = [x for x in for_jordan["excluded"] if x["term"] == "mandate"]
    assert len(removed) == 3
    assert any(b["selected"] for b in for_jordan["paths"]["bindings"])


def test_every_crossing_is_drawn_between_known_nodes_and_carries_its_history(exported):
    _, data = exported
    for e in data["edges"]:
        assert e["from"] in data["nodes"] and e["to"] in data["nodes"], e["id"]
        if not e["synthetic"]:
            assert e["versions"], f"{e['id']} has no version"
            assert all(
                v["status"] in ("candidate", "certified", "deprecated") for v in e["versions"]
            )
    run = data["runs"]["portfolio_manager"]
    ids = {e["id"] for e in data["edges"]}
    assert set(run["planEdges"]) <= ids
    assert run["episode"]["edge"] in ids
    assert data["nodes"][run["planId"]]["kind"] == "ContextPlan"


def test_the_server_serves_the_page_and_the_recorded_runs(exported):
    out, _ = exported
    handler = functools.partial(visual._Handler, data_file=out)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        page = urllib.request.urlopen(f"{base}/").read().decode()
        assert "Seam Graph 3D" in page
        runs = json.loads(urllib.request.urlopen(f"{base}/runs.json").read())
        assert set(runs["runs"]) == {"autonomous", "portfolio_manager"}
        assert urllib.request.urlopen(f"{base}/app.js").status == 200
    finally:
        server.shutdown()
        server.server_close()
