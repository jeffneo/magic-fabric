"""Verify a caller's JWT and read its principal chain (RFC 8693 ``act``)."""

from __future__ import annotations

import os
from functools import cache

import httpx
import jwt

IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:8002")
AUDIENCE = "seam-graph"


@cache
def _keys() -> dict:
    jwks = httpx.get(f"{IDENTITY_URL}/.well-known/jwks.json", timeout=10).raise_for_status()
    return {k["kid"]: jwt.PyJWK(k).key for k in jwks.json()["keys"]}


def chain(token: str) -> tuple[str, str | None]:
    """(subject, actor): who the token is for, and the agent acting for them, if any."""
    kid = jwt.get_unverified_header(token).get("kid")
    keys = _keys()
    if kid not in keys:
        _keys.cache_clear()
        keys = _keys()
    claims = jwt.decode(token, keys[kid], algorithms=["RS256"], audience=AUDIENCE)
    act = claims.get("act") or {}
    return claims["sub"], act.get("sub")


def claims(token: str) -> dict:
    """The verified claims of a token."""
    kid = jwt.get_unverified_header(token).get("kid")
    keys = _keys()
    if kid not in keys:
        _keys.cache_clear()
        keys = _keys()
    return jwt.decode(token, keys[kid], algorithms=["RS256"], audience=AUDIENCE)


def chain_of(c: dict) -> tuple[list[str], str | None]:
    """(agents, user) from verified claims. Agents run outermost (the one acting now)
    to innermost (the one that started); user is the person behind it all, if any."""
    agents, act = [], c.get("act")
    while act:
        agents.append(act["sub"])
        act = act.get("act")
    if c.get("principal_type") == "agent":
        agents.append(c["sub"])  # an autonomous chain: the root is an agent, no user
        return agents, None
    return agents, c["sub"]


def acting_chain(token: str) -> tuple[str, list[str], str | None]:
    """(acting agent, the agents it acts through, user) behind a token."""
    agents, user = chain_of(claims(token))
    if not agents:
        raise PermissionError("only an agent can ask for a plan (directly or on someone's behalf)")
    return agents[0], agents[1:], user


def acting_principals(token: str) -> tuple[str, str | None]:
    """(agent, user) behind a token: an agent's own token means it acts autonomously;
    a delegated token (sub = user, act = agent) means it acts on that user's behalf."""
    c = claims(token)
    act = (c.get("act") or {}).get("sub")
    if act:
        return act, c["sub"]
    if c.get("principal_type") != "agent":
        raise PermissionError("only an agent can ask for a plan (directly or on someone's behalf)")
    return c["sub"], None
