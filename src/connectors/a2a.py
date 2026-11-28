"""A2A agent cards -> Agent mirror nodes, ACTS_AS and MAY_DELEGATE_TO.

  card                         -> (:Agent {name, description, skills, url})
  extension modes [m, ...]     -> (:Agent)-[:ACTS_AS {mode: m}]->(:Principal) for each mode
  extension mayDelegateTo      -> (:Agent)-[:MAY_DELEGATE_TO]->(:Agent)

The principal is the OpenFGA agent object (the OpenFGA connector's identity), so this
connector syncs after it. An agent may act only in the modes its card declares.
"""

from __future__ import annotations

import os

import httpx

from agent.cards import governance

from . import openfga
from .base import Snapshot

HOME = "a2a"
AGENTS_URL = os.environ.get("AGENTS_URL", "http://localhost:9100")


def agent_uid(agent_id: str) -> str:
    return f"{HOME}:{agent_id}"


def cards_to_snapshot(cards: list[tuple[str, dict]]) -> Snapshot:
    """``cards``: (card URL, card) pairs."""
    snap = Snapshot()
    for url, c in cards:
        gov = governance(c)
        principal = gov.get("principal", "")
        if not principal.startswith("agent:"):
            raise ValueError(f"card at {url} names no agent principal")
        agent_id = principal.split(":", 1)[1]
        snap.node("Agent", agent_uid(agent_id), HOME, url, {
            "name": c["name"], "agentId": agent_id, "description": c.get("description", ""),
            "version": c.get("version", ""), "skills": [s["id"] for s in c.get("skills", [])],
            "url": c["supportedInterfaces"][0]["url"],
        })  # fmt: skip
        for mode in gov.get("modes", []):
            snap.cross("ACTS_AS", "Agent", agent_uid(agent_id), "Principal",
                       openfga.object_uid(principal), {"mode": mode}, key=mode)  # fmt: skip
        for target in gov.get("mayDelegateTo", []):
            snap.cross("MAY_DELEGATE_TO", "Agent", agent_uid(agent_id), "Agent",
                       agent_uid(target.split(":", 1)[1]))  # fmt: skip
    return snap


class A2AConnector:
    name = "a2a"
    home_system = HOME
    owned_labels = ("Agent",)
    owned_crossings = ("ACTS_AS", "MAY_DELEGATE_TO")

    def extract(self) -> Snapshot:
        with httpx.Client(timeout=10) as c:
            index = c.get(f"{AGENTS_URL}/agents").raise_for_status().json()
            cards = []
            for entry in index:
                # Fetch through AGENTS_URL; the card's public URL may not resolve here.
                path = entry["card"].split("/", 3)[3]
                cards.append(
                    (entry["card"], c.get(f"{AGENTS_URL}/{path}").raise_for_status().json())
                )
        return cards_to_snapshot(cards)
