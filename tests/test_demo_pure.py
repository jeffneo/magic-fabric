"""The standards demo's pieces, without the stack: options, the hop table, the Browser
query, lineage events, the Ossie diff, and the modularity check itself."""

from __future__ import annotations

import copy
from datetime import UTC, datetime

import pytest

from agent.lineage import dataset, dataset_urn, events, job_urn
from demo import exchange, hops, matrix
from demo.__main__ import main
from demo.options import Options
from demo.run import _path_pattern, browser_query


def test_options_validate_and_map_personas_to_users():
    assert Options().user is None and not Options().delegated
    assert Options("portfolio_manager").user == "u_pm_jordan"
    assert Options("u_an_noor").user == "u_an_noor"
    assert Options(engines="both").engine_list == ["openfga", "opa"]
    with pytest.raises(ValueError):
        Options(gateway="nginx")


def test_the_factored_matrix_varies_every_hop_and_each_side_option():
    runs = matrix.options_matrix()
    auto = [o for o in runs if o.principal == "autonomous"]
    pm = [o for o in runs if o.principal == "portfolio_manager"]
    assert len(auto) == 2 * 3 * 3 + 6 and len(pm) == 2 * 3 * 3 * 2 + 6
    assert {o.token for o in pm} == {"rfc8693", "obo"} and {o.token for o in auto} == {"rfc8693"}
    for field, values in {"route": {"http", "mcp"}, "a2a": {"none", "delegate", "human"},
                          "gateway": {"none", "agentgateway", "agent-router"},
                          "engines": {"both", "openfga", "opa"}}.items():  # fmt: skip
        assert {getattr(o, field) for o in pm} == values
    assert all(any(getattr(o, s) for o in pm) for s in ("telemetry", "lineage", "skills"))
    assert len(matrix.options_matrix(("autonomous",), full=True)) == 2 * 3 * 3 * 3 * 8


def _plan(mandates, engines=("openfga",), plan_id="plan:1") -> dict:
    return {"planId": plan_id, "requestId": "r", "mode": "autonomous", "agent": "a",
            "onBehalfOf": None, "via": [], "historical": False,
            "filters": {"mandate_id": mandates}, "selected": [{"asset": "v.positions"}],
            "gaps": [], "knowledge": [], "decisionContext": {"engines": list(engines)},
            "policies": [{"policy": f"{e}:x", "engine": e, "principal": "agent:a",
                          "concept": "c1", "decision": "allow"} for e in engines],
            "concepts": [{"uid": "c1", "name": "position", "status": "included",
                          "bindings": [{"asset": "v.positions", "selected": True}]}],
            "scope": {"hosts": ["h"], "tenants": ["t"], "business_lines": ["b"],
                      "mandates": mandates, "domains": ["d"], "excluded": [],
                      "at": datetime.now(UTC).isoformat(), "paths": {}}}  # fmt: skip


def _result(opts: Options, plan: dict, rows: int = 5) -> dict:
    return {"options": opts.as_dict(), "plan": plan,
            "calls": [{"tool": "plan_context", "status": "ok"},
                      {"tool": "get_positions", "status": "ok", "rows": rows}]}  # fmt: skip


def test_the_check_passes_when_only_the_principal_changes_the_plan():
    results = [_result(Options(engines=e, route=r), _plan(["m1", "m2"], plan_id=f"p{e}{r}"))
               for e in ("openfga", "opa") for r in ("http", "mcp")]  # fmt: skip
    results.append(_result(Options("portfolio_manager"), _plan(["m1"])))
    # Following a skill may change the tools; that is compared within its own group.
    results.append(_result(Options(skills=True), _plan(["m1", "m2"]), rows=9))
    report = matrix.check(results)
    assert report["ok"], report["failures"]
    assert report["principals"]["autonomous"]["distinctPlans"] == 1


def test_the_check_fails_when_an_interchangeable_choice_changes_the_plan():
    a = _result(Options(engines="openfga"), _plan(["m1", "m2"]))
    b = _result(Options(engines="opa"), _plan(["m1"]))
    c = _result(Options("portfolio_manager"), _plan(["m1"]))
    failures = matrix.check([a, b, c])["failures"]
    assert any("different plans" in f for f in failures)
    d = copy.deepcopy(a)
    d["options"]["route"] = "http"
    d["calls"][1]["rows"] = 4
    assert any("tool results differ" in f for f in matrix.check([a, d, c])["failures"])
    same = _result(Options("portfolio_manager"), _plan(["m1", "m2"]))
    assert any("same scope" in f for f in matrix.check([a, same])["failures"])
    broken = {"options": Options(gateway="agentgateway").as_dict(), "plan": None,
              "calls": [], "error": "refused"}  # fmt: skip
    assert any("no plan" in f for f in matrix.check([a, c, broken])["failures"])


def test_the_hop_table_names_a_standard_per_hop_and_says_what_is_not_on_the_path():
    token = hops.Token("t", "OAuth 2.0 Token Exchange (RFC 8693)")
    rows = {r["hop"]: r for r in hops.hop_table(
        Options("portfolio_manager", route="http", gateway="agent-router", a2a="delegate",
                engines="opa", lineage=True), token, {})}  # fmt: skip
    assert len(rows) == 11
    assert "not on the planner path" in rows["Gateway"]["standard"]
    assert "does not proxy A2A" in rows["Agent → agent"]["standard"]
    assert rows["Decision behind AuthZEN"]["standard"].endswith("OPA (Rego)")
    assert rows["Lineage"]["standard"].startswith("OpenLineage")
    assert rows["Telemetry"]["choice"] == "on" and rows["Procedures"]["standard"] == "—"
    mcp = {r["hop"]: r for r in hops.hop_table(Options(gateway="agent-router"), token, {})}
    assert "seam-graph__plan_context" in mcp["Agent → planner"]["standard"]
    assert mcp["Delegation token"]["choice"] == "agent token"


def test_the_browser_query_matches_each_scope_path_exactly():
    pattern = _path_pattern(["openfga:agent:a1", "HAS_CEILING", "openfga:scope/bl", "COVERS",
                             "openfga:bl", "<IN_BUSINESS_LINE", "openfga:mandate:m1"])  # fmt: skip
    assert pattern == (
        "({uid: 'openfga:agent:a1'})-[r0:HAS_CEILING WHERE r0.validTo IS NULL]->"
        "({uid: 'openfga:scope/bl'})-[r1:COVERS WHERE r1.validTo IS NULL]->"
        "({uid: 'openfga:bl'})<-[r2:IN_BUSINESS_LINE WHERE r2.validTo IS NULL]-"
        "({uid: 'openfga:mandate:m1'})")  # fmt: skip
    plan = _plan(["m1"])
    path = ["openfga:agent:a", "MEMBER_OF", "openfga:host:h"]
    plan["scope"]["paths"] = {"host": {"h": [path, path]}, "mandate": {}}
    q = browser_query(plan)
    assert q.count("MATCH p = ({uid: 'openfga:agent:a'})") == 1  # duplicates folded
    assert "(plan:ContextPlan {uid: 'plan:1'})" in q and "RETURN request, scope" in q
    assert "O\\'Brien" in _path_pattern(["O'Brien"])


def test_lineage_events_name_datasets_the_way_datahub_ingested_them():
    start, complete = events("a1", "wf", "get_positions", "virtual.investment.positions",
                             plan_id="plan:1", trace_id="t1", run_id="r1")  # fmt: skip
    assert (start["eventType"], complete["eventType"]) == ("START", "COMPLETE")
    assert start["job"]["name"] == "wf.a1.get_positions"
    assert start["inputs"] == [{"namespace": "trino://trino:8443",
                                "name": "virtual.investment.positions"}]  # fmt: skip
    facets = start["run"]["facets"]
    assert facets["seam_graph"]["planId"] == "plan:1" and facets["processing_engine"]["name"]
    assert dataset("ops.compliance.restricted_list")["namespace"] == "postgres://postgres:5432"
    assert dataset_urn("ops.x.y") == "urn:li:dataset:(urn:li:dataPlatform:postgres,ops.x.y,DEV)"
    assert job_urn("a1", "wf", "t") == (
        "urn:li:dataJob:(urn:li:dataFlow:(seam-graph-agents,wf,dev),wf.a1.t)"
    )


def test_the_ossie_diff_is_empty_only_for_identical_models():
    m = {"name": "pm", "datasets": [{"name": "position", "source": "a.b.c"}]}
    assert exchange.diff([m], [copy.deepcopy(m)]) == ""
    changed = copy.deepcopy(m)
    changed["datasets"][0]["source"] = "a.b.d"
    d = exchange.diff([m], [changed], "scenario", "graph")
    assert "-  source: a.b.c" in d and "+  source: a.b.d" in d and "graph/pm.ossie.yaml" in d


def test_the_cli_rejects_unknown_choices():
    with pytest.raises(SystemExit):
        main(["--gateway", "nginx"])
