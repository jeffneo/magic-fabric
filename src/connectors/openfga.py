"""OpenFGA model and tuples -> Principal, Scope, anchor and PolicyRef mirror nodes.

References, never decisions: OpenFGA keeps deciding. The graph mirrors who exists,
who belongs to what, and which relation grants which scope, so it can compute a
pre-filter and explain a path; the check itself goes back to OpenFGA.

  type#relation in the model     -> (:PolicyRef {engine: "openfga", type, relation})
  user / tenant / host / process -> (:Principal:User|Tenant|Host|Process)
  agent                          -> (:Principal); the A2A connector adds (:Agent)-[:ACTS_AS]
  business_line / mandate        -> (:BusinessLine) / (:Mandate) scope anchors
  host#member, process#member    -> MEMBER_OF
  business_line#member           -> GRANTED (users) or HAS_CEILING (agents) -> (:Scope)-[:COVERS]
  mandate#manager                -> GRANTED -> (:Scope)-[:COVERS]->(:Mandate)
  mandate#tenant / #business_line -> OF_TENANT / IN_BUSINESS_LINE
  domain#participant             -> (:Principal:Process)-[:GRANTED]->(:Scope)-[:COVERS]->(:Domain)
  persona#member                 -> (:Principal)-[:HOLDS_PERSONA]->(:Persona)
  domain#steward                 -> a PolicyRef only; certification asks OpenFGA directly

Domains are the Ossie connector's identities, so this connector syncs after it.
"""

from __future__ import annotations

import os

import httpx

from . import ossie
from .base import Snapshot

HOME = "openfga"
OPENFGA_URL = os.environ.get("OPENFGA_URL", "http://localhost:8080")
STORE_NAME = os.environ.get("OPENFGA_STORE", "seam-graph")

PRINCIPAL_SUBTYPE = {"user": "User", "tenant": "Tenant", "host": "Host", "process": "Process"}
ANCHOR_LABEL = {"business_line": "BusinessLine", "mandate": "Mandate"}


def object_uid(obj: str) -> str:
    """openfga:<type>:<id>, the identity of any OpenFGA object."""
    return f"{HOME}:{obj}"


def scope_uid(obj: str) -> str:
    return f"{HOME}:scope/{obj}"


def policyref_uid(type_: str, relation: str) -> str:
    return f"{HOME}:{type_}#{relation}"


def _label_of(obj: str) -> str:
    kind = obj.split(":", 1)[0]
    if kind in ANCHOR_LABEL:
        return ANCHOR_LABEL[kind]
    if kind == "persona":
        return "Persona"
    if kind == "domain":
        return "Domain"
    return "Principal"


def _uid_of(obj: str) -> str:
    kind, ident = obj.split(":", 1)
    return ossie.domain_uid(ident) if kind == "domain" else object_uid(obj)


def model_and_tuples_to_snapshot(model: dict, tuples: list[dict], model_id: str) -> Snapshot:
    snap = Snapshot()
    for td in model["type_definitions"]:
        for rel in td.get("relations") or {}:
            snap.node("PolicyRef", policyref_uid(td["type"], rel), HOME,
                      f"{td['type']}#{rel}", {
                          "engine": "openfga", "type": td["type"], "relation": rel,
                          "modelId": model_id,
                      })  # fmt: skip

    objects: set[str] = set()
    for t in tuples:
        objects.update([t["user"], t["object"]])
    for obj in sorted(objects):
        kind, ident = obj.split(":", 1)
        if (
            kind not in PRINCIPAL_SUBTYPE
            and kind not in ANCHOR_LABEL
            and kind not in ("agent", "persona")
        ):
            continue  # domain: the Ossie connector owns Domain identities
        label = _label_of(obj)
        extra = (PRINCIPAL_SUBTYPE[kind],) if kind in PRINCIPAL_SUBTYPE else ()
        snap.node(label, object_uid(obj), HOME, obj, {"name": ident, "kind": kind},
                  extra_labels=extra)  # fmt: skip

    for t in tuples:
        user, rel, obj = t["user"], t["relation"], t["object"]
        utype, otype = user.split(":", 1)[0], obj.split(":", 1)[0]
        props = {"policyRef": policyref_uid(otype, rel), "tuple": f"{user}#{rel}@{obj}"}
        if rel == "member" and otype in ("host", "process"):
            snap.cross("MEMBER_OF", "Principal", object_uid(user), "Principal",
                       object_uid(obj), props)  # fmt: skip
        elif rel == "member" and otype == "persona":
            snap.cross("HOLDS_PERSONA", "Principal", object_uid(user), "Persona",
                       object_uid(obj), props)  # fmt: skip
        elif (
            (rel == "member" and otype == "business_line")
            or (rel == "manager" and otype == "mandate")
            or (rel == "participant" and otype == "domain")
        ):
            snap.node("Scope", scope_uid(obj), HOME, f"scope/{obj}",
                      {"name": obj, "covers": obj})  # fmt: skip
            snap.cross("COVERS", "Scope", scope_uid(obj), _label_of(obj), _uid_of(obj))
            grant = "HAS_CEILING" if utype == "agent" else "GRANTED"
            snap.cross(grant, "Principal", object_uid(user), "Scope", scope_uid(obj), props)
        elif rel == "tenant" and otype == "mandate":
            snap.cross("OF_TENANT", "Mandate", object_uid(obj), "Principal",
                       object_uid(user), props)  # fmt: skip
        elif rel == "business_line" and otype == "mandate":
            snap.cross("IN_BUSINESS_LINE", "Mandate", object_uid(obj), "BusinessLine",
                       object_uid(user), props)  # fmt: skip
    # Scope nodes are emitted once per tuple that grants them; keep one of each.
    snap.nodes = list({n.uid: n for n in snap.nodes}.values())
    return snap


class OpenFgaConnector:
    name = "openfga"
    home_system = HOME
    owned_labels = ("PolicyRef", "Principal", "Scope", "BusinessLine", "Mandate", "Persona")
    owned_crossings = ("MEMBER_OF", "GRANTED", "HAS_CEILING", "COVERS", "OF_TENANT",
                       "IN_BUSINESS_LINE", "HOLDS_PERSONA")  # fmt: skip

    def extract(self) -> Snapshot:
        with httpx.Client(base_url=OPENFGA_URL, timeout=30) as c:
            stores = c.get("/stores").raise_for_status().json().get("stores", [])
            store = next(s["id"] for s in stores if s["name"] == STORE_NAME)
            models = c.get(f"/stores/{store}/authorization-models",
                           params={"page_size": 1}).raise_for_status().json()  # fmt: skip
            model = models["authorization_models"][0]
            tuples, token = [], None
            while True:
                body = {"page_size": 100} | ({"continuation_token": token} if token else {})
                res = c.post(f"/stores/{store}/read", json=body).raise_for_status().json()
                tuples += [t["key"] for t in res.get("tuples", [])]
                token = res.get("continuation_token")
                if not token:
                    break
        return model_and_tuples_to_snapshot(model, tuples, model["id"])
