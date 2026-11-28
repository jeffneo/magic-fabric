"""A2A (Agent2Agent) agent cards for the stub agents, built from the scenario.

Cards follow A2A 1.0: served at <agent base URL>/.well-known/agent-card.json, with
`supportedInterfaces`, `capabilities`, `skills` and the input/output modes. The facts
governance needs (which principal the agent is, the modes it may act in, the agents it
may hand work to) travel in a declared card extension, so any A2A client can ignore them.
"""

from __future__ import annotations

import os

GOVERNANCE_EXTENSION = "https://seam-graph.dev/a2a/extensions/governance/v1"
A2A_VERSION = "1.0"
PUBLIC_BASE = os.environ.get("AGENTS_PUBLIC_BASE", "http://localhost:9100")


def card(agent: dict, base: str = PUBLIC_BASE) -> dict:
    url = f"{base}/{agent['id']}"
    return {
        "name": agent["name"],
        "description": agent.get("description", agent["name"]),
        "version": "0.1.0",
        "provider": {"organization": "Seam graph prototype", "url": base},
        "supportedInterfaces": [
            {"url": f"{url}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": A2A_VERSION}
        ],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
            "extensions": [
                {
                    "uri": GOVERNANCE_EXTENSION,
                    "description": "Principal identity, permitted modes and delegation targets.",
                    "required": False,
                    "params": {
                        "principal": f"agent:{agent['id']}",
                        "modes": agent["modes"],
                        "mayDelegateTo": [f"agent:{a}" for a in agent.get("may_delegate_to", [])],
                    },
                }
            ],
        },  # fmt: skip
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["application/json"],
        "skills": [
            {
                "id": s["id"],
                "name": s["name"],
                "description": s["description"],
                "tags": s.get("tags", []),
            }
            for s in agent.get("skills", [])
        ],  # fmt: skip
    }


def governance(card_doc: dict) -> dict:
    for ext in card_doc.get("capabilities", {}).get("extensions", []):
        if ext.get("uri") == GOVERNANCE_EXTENSION:
            return ext.get("params", {})
    return {}
