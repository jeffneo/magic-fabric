"""Trace parsing, candidate mining, shareability verdicts and skills, without a graph."""

from __future__ import annotations

from datetime import UTC, datetime

from agent.skills import choose, parse
from connectors.otel import spans_from_lines, spans_to_snapshot
from memory.candidates import mine
from memory.shareability import _verdict
from memory.skills import render, skill_name

from .otlp import trace_line


def test_a_traced_run_becomes_an_episode_linked_to_its_plan():
    tid, line = trace_line(agent="a1", plan_id="plan:1", tools=["get_positions", "get_risk"],
                           ok=[True, False], on_behalf_of="u1")  # fmt: skip
    snap = spans_to_snapshot(spans_from_lines([line]))
    (ep,) = snap.nodes
    assert ep.uid == f"otel:trace/{tid}" and ep.props["status"] == "error"
    assert ep.props["toolCalls"] == ["plan_context:ok", "get_positions:ok", "get_risk:error"]
    assert ep.props["onBehalfOf"] == "u1"
    rels = {(c.type, c.to_uid): c for c in snap.crossings}
    assert rels[("FOLLOWED", "plan:1")].method == "observed"
    assert rels[("USED", "mcp:seam-analytics/get_risk")].props == {"calls": 1, "errors": 1}


def test_a_run_without_a_plan_is_not_an_episode():
    _, line = trace_line(agent="a1", plan_id=None, tools=["get_positions"])
    assert spans_to_snapshot(spans_from_lines([line])).nodes == []


def _row(ep: str, ok: bool = True, tools=("get_positions", "get_exposure")) -> dict:
    calls = ["plan_context:ok"] + [f"{t}:{'ok' if ok else 'error'}" for t in tools]
    return {"episode": ep, "agent": "a1", "workflow": "wf", "status": "ok" if ok else "error",
            "toolCalls": calls, "plan_body": {
                "concepts": [{"uid": "ossie:pm/position", "name": "position", "status": "included"},
                             {"uid": "ossie:pm/exposure", "name": "exposure",
                              "status": "no_certified_source"}],
                "selected": [{"concept": "ossie:pm/position", "asset": "v.positions",
                              "route": "virtual_view"}]}}  # fmt: skip


def test_mining_needs_repeated_evidence_and_successful_runs():
    assert [n for n in mine([_row("e1")]).nodes] == []  # one episode is not evidence
    snap = mine([_row("e1"), _row("e2"), _row("e3", ok=False)])
    kinds = {n.props["key"].split("|")[0] + "|" + n.props["key"].split("|")[1]: n
             for n in snap.nodes}  # fmt: skip
    proc = next(n for n in snap.nodes if n.props["kind"] == "procedural")
    assert proc.props["procedure"] == ["get_positions", "get_exposure"]
    assert proc.props["evidence"] == 2  # the failed run is not evidence for a procedure
    gap = next(n for n in snap.nodes if "gap" in n.props["key"])
    assert gap.props["evidence"] == 3 and "no certified source" in gap.props["statement"]
    assert "semantic|source" in kinds
    derived = {(c.from_uid, c.to_uid) for c in snap.crossings if c.type == "DERIVED_FROM"}
    assert (proc.uid, "e3") not in derived and (gap.uid, "e3") in derived


def test_shareability_verdicts():
    terms = {("t1", "perf"): {"aggregateOnly": False, "anonymizedOnly": False},
             ("t2", "perf"): {"aggregateOnly": True, "anonymizedOnly": True}}  # fmt: skip
    assert _verdict(set(), {"perf"}, terms) == ("shareable", [])
    assert _verdict({"t1"}, {"perf"}, terms) == ("shareable", [])
    assert _verdict({"t1", "t2"}, {"perf"}, terms)[0] == "aggregated_anonymized_only"
    assert _verdict({"t1"}, {"perf", "hold"}, terms) == ("tenant_only", [("t1", "hold")])
    assert _verdict({"t1"}, {"perf"}, terms, never={"mnpi"})[0] == "not_shareable"


ITEM = {"uid": "memory:knowledge/1", "candidate": "memory:candidate/1", "ratifications": ["r1"],
        "ratifiedBy": "user:u1", "validFrom": datetime(2026, 1, 1, tzinfo=UTC),
        "scope": "tenant:t_northwind", "workflow": "portfolio-review", "agent": "a1",
        "procedure": ["get_positions", "get_exposure"], "evidence": 2,
        "statement": "Plan, then get_positions, get_exposure."}  # fmt: skip


def test_skills_follow_the_agent_skills_format_and_round_trip(tmp_path):
    name = skill_name(ITEM)
    assert name == "portfolio-review-for-tenant-t-northwind"
    folder = tmp_path / name
    folder.mkdir()
    (folder / "SKILL.md").write_text(render(ITEM))
    skill = parse(folder)
    assert skill.name == name and len(skill.description) <= 1024
    assert skill.tools == ["get_positions", "get_exposure"]
    assert skill.meta("knowledge") == "memory:knowledge/1"
    assert all(isinstance(v, str) for v in skill.metadata.values())
    assert choose([skill], workflow="portfolio-review", agent="a1", tenants=["t_northwind"])
    assert choose([skill], workflow="portfolio-review", agent="a1", tenants=["t_harbor"]) is None


def test_a_line_the_collector_is_still_writing_is_skipped_until_it_is_whole():
    _, line = trace_line(agent="a1", plan_id="plan:1", tools=["get_positions"])
    assert spans_from_lines([line[: len(line) // 2]]) == []
    assert spans_from_lines([line[: len(line) // 2], line]) == spans_from_lines([line])
