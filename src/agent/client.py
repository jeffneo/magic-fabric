"""What a stub agent does: get its token, optionally act for a user, and ask for a plan.

Two interchangeable routes to the planner: direct HTTP (`POST /plan`) or an MCP tool
call (`plan_context`). Both carry the same bearer token and must give the same plan.
"""

from __future__ import annotations

import json
import os

import anyio
import httpx
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:8002")
PLANNER_URL = os.environ.get("PLANNER_URL", "http://localhost:8003")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:8004/mcp")
TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"


def token(sub: str, principal_type: str) -> str:
    r = httpx.post(f"{IDENTITY_URL}/token", json={"sub": sub, "principal_type": principal_type})
    return r.raise_for_status().json()["access_token"]


def exchange(subject_token: str, actor_token: str) -> str:
    """RFC 8693: the actor takes on the subject's work; the act chain grows."""
    r = httpx.post(f"{IDENTITY_URL}/token/exchange", data={
        "grant_type": TOKEN_EXCHANGE, "subject_token": subject_token, "actor_token": actor_token,
    })  # fmt: skip
    return r.raise_for_status().json()["access_token"]


def obo_token(agent: str, user: str, client_id: str = "seam-demo") -> str:
    """The IETF agent on-behalf-of draft (experimental): an authorization-code grant in
    which the user consents to `requested_actor`, and the agent proves itself with an
    `actor_token` at the token endpoint. Same resulting claims: sub = user, act = agent."""
    import base64
    import hashlib
    import secrets

    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    r = httpx.get(f"{IDENTITY_URL}/oauth/authorize", params={
        "client_id": client_id, "requested_actor": agent, "login_hint": user,
        "code_challenge": challenge.rstrip(b"=").decode(), "response_type": "code",
    })  # fmt: skip
    if r.status_code == 404:
        raise RuntimeError(
            "the agent on-behalf-of profile is off (IDENTITY_EXPERIMENTAL_AGENT_OBO)"
        )
    code = r.raise_for_status().json()["code"]
    r = httpx.post(f"{IDENTITY_URL}/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
        "client_id": client_id, "actor_token": token(agent, "agent"),
    })  # fmt: skip
    return r.raise_for_status().json()["access_token"]


def acting_token(agent: str, on_behalf_of: str | None = None) -> str:
    """The agent's own token, or (RFC 8693) a delegated token for a user."""
    agent_token = token(agent, "agent")
    if not on_behalf_of:
        return agent_token
    r = httpx.post(f"{IDENTITY_URL}/token/exchange", data={
        "grant_type": TOKEN_EXCHANGE, "subject_token": token(on_behalf_of, "user"),
        "actor_token": agent_token,
    })  # fmt: skip
    return r.raise_for_status().json()["access_token"]


def plan_http(bearer: str, intent: str, jurisdiction: str | None = None, *,
              concepts: list[str] | None = None, decision_context: dict | None = None,
              url: str | None = None) -> dict:  # fmt: skip
    body = {"intent": intent, "jurisdiction": jurisdiction, "concepts": concepts or [],
            "decision_context": decision_context or {}}  # fmt: skip
    r = httpx.post(f"{url or PLANNER_URL}/plan", json=body,
                   headers={"Authorization": f"Bearer {bearer}"}, timeout=120)  # fmt: skip
    if r.status_code != 200:
        raise RuntimeError(f"planner refused ({r.status_code}): {r.json().get('detail')}")
    return r.json()


async def _call_tool(bearer: str, tool: str, args: dict, url: str) -> dict:
    headers = {"Authorization": f"Bearer {bearer}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=120) as http,
        streamable_http_client(url, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        result = await session.call_tool(tool, args)
    if result.is_error:
        raise RuntimeError(f"{tool} failed: {result.content[0].text if result.content else ''}")
    if result.structured_content is not None:
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


def call_mcp(bearer: str, tool: str, args: dict, url: str = MCP_URL) -> dict:
    return anyio.run(_call_tool, bearer, tool, args, url)


def plan_mcp(bearer: str, intent: str, jurisdiction: str | None = None, *,
             concepts: list[str] | None = None, decision_context: dict | None = None,
             url: str | None = None) -> dict:  # fmt: skip
    args = {"intent": intent} | ({"jurisdiction": jurisdiction} if jurisdiction else {})
    if concepts:
        args["concepts"] = concepts
    if decision_context:
        args["decision_context"] = decision_context
    return call_mcp(bearer, "plan_context", args, url or MCP_URL)
