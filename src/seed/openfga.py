"""Seed OpenFGA from the scenario: one store, the authorization model, and tuples.

Idempotent: the store is found by name, a new model version is written only when the
model changed, and tuples are reconciled (missing ones written, extra ones deleted).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

OPENFGA_URL = os.environ.get("OPENFGA_URL", "http://localhost:8080")
STORE_NAME = "seam-graph"
BATCH = 50  # OpenFGA's default limit is 100 tuple writes per request


def scenario_tuples(sc: dict) -> list[dict]:
    t: list[tuple[str, str, str]] = []
    host = f"host:{sc['host']['id']}"
    for tenant in sc["tenants"]:
        t.append((f"tenant:{tenant['id']}", "member", host))
    for p in sc["processes"]:
        t.append((f"process:{p['id']}", "member", host))
        t.append((f"process:{p['id']}", "process", host))
        for m in p["members"]:
            kind = "agent" if m.startswith("a_") else "user"
            t.append((f"{kind}:{m}", "member", f"process:{p['id']}"))
    for m in sc["mandates"]:
        t.append((f"tenant:{m['tenant']}", "tenant", f"mandate:{m['id']}"))
        t.append((f"business_line:{m['business_line']}", "business_line", f"mandate:{m['id']}"))
    managers = {(p["manager"], p["mandate"]) for p in sc["portfolios"]}
    for user, mandate in sorted(managers):
        t.append((f"user:{user}", "manager", f"mandate:{mandate}"))
    all_lines = [b["id"] for b in sc["business_lines"]]
    for s in sc["staff"]:
        if s["persona"] == "compliance":
            lines = all_lines  # above the wall
        elif s["persona"] in ("analyst", "operations"):
            lines = [s["business_line"]]
        else:
            lines = []  # portfolio managers are scoped by mandate, not by line
        for bl in lines:
            t.append((f"user:{s['id']}", "member", f"business_line:{bl}"))
    for a in sc["agents"]:
        for bl in a["ceiling"]["business_lines"]:
            t.append((f"agent:{a['id']}", "member", f"business_line:{bl}"))
    for p in sc["processes"]:
        for domain in p.get("domains", []):
            t.append((f"process:{p['id']}", "participant", f"domain:{domain}"))
    for s in sc["staff"]:
        t.append((f"user:{s['id']}", "member", f"persona:{s['persona']}"))
    for domain, users in sc.get("stewards", {}).items():
        for u in users:
            t.append((f"user:{u}", "steward", f"domain:{domain}"))
    return [{"user": u, "relation": r, "object": o} for u, r, o in sorted(set(t))]


def _normalized(obj):
    """Drop the empty fields OpenFGA adds when it stores a model (condition, module...)."""
    if isinstance(obj, dict):
        return {k: _normalized(v) for k, v in obj.items() if v not in ("", None, {})}
    if isinstance(obj, list):
        return [_normalized(v) for v in obj]
    return obj


def _store_id(c: httpx.Client) -> str:
    stores = c.get("/stores").raise_for_status().json().get("stores", [])
    for s in stores:
        if s["name"] == STORE_NAME:
            return s["id"]
    return c.post("/stores", json={"name": STORE_NAME}).raise_for_status().json()["id"]


def _read_all(c: httpx.Client, store: str) -> list[dict]:
    out, token = [], None
    while True:
        body = {"page_size": 100} | ({"continuation_token": token} if token else {})
        res = c.post(f"/stores/{store}/read", json=body).raise_for_status().json()
        out += [t["key"] for t in res.get("tuples", [])]
        token = res.get("continuation_token")
        if not token:
            return out


def seed(sc: dict, model_file: Path) -> dict[str, int]:
    model = json.loads(model_file.read_text())
    with httpx.Client(base_url=OPENFGA_URL, timeout=30) as c:
        store = _store_id(c)
        latest = c.get(f"/stores/{store}/authorization-models",
                       params={"page_size": 1}).raise_for_status().json()  # fmt: skip
        current = (latest.get("authorization_models") or [None])[0]
        same = bool(current) and _normalized(current["type_definitions"]) == _normalized(
            model["type_definitions"]
        )
        if same:
            model_id = current["id"]
        else:
            res = c.post(f"/stores/{store}/authorization-models", json=model)
            model_id = res.raise_for_status().json()["authorization_model_id"]

        want = {json.dumps(t, sort_keys=True) for t in scenario_tuples(sc)}
        have = {json.dumps({k: t[k] for k in ("user", "relation", "object")}, sort_keys=True)
                for t in _read_all(c, store)}  # fmt: skip
        writes = [json.loads(x) for x in sorted(want - have)]
        deletes = [json.loads(x) for x in sorted(have - want)]
        for i in range(0, len(deletes), BATCH):
            c.post(f"/stores/{store}/write", json={
                "authorization_model_id": model_id,
                "deletes": {"tuple_keys": deletes[i:i + BATCH]}}).raise_for_status()  # fmt: skip
        for i in range(0, len(writes), BATCH):
            c.post(f"/stores/{store}/write", json={
                "authorization_model_id": model_id,
                "writes": {"tuple_keys": writes[i:i + BATCH]}}).raise_for_status()  # fmt: skip
    return {"tuples": len(want), "written": len(writes), "deleted": len(deletes),
            "model_changed": int(not same)}  # fmt: skip
