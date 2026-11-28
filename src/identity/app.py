"""Mock identity provider: a local JWT issuer with RFC 8693 token exchange.

Mock only. The signing key is generated on first start and kept in
``IDENTITY_KEY_FILE`` so tokens and Trino's cached JWKS survive restarts.

- ``POST /token`` issues a token for a principal (user or agent).
- ``POST /token/exchange`` implements the RFC 8693 shape: an agent (actor) exchanges
  a user's token (subject) for a delegated token whose ``act`` claim records the
  chain. If the subject token was itself delegated (an agent handing work to another
  agent), its ``act`` nests inside the new one: the current actor is outermost.
- ``GET /.well-known/jwks.json`` publishes the verification key.

Experimental, behind ``IDENTITY_EXPERIMENTAL_AGENT_OBO=true``: the IETF draft profile
for AI agents acting on behalf of users (draft-oauth-ai-agents-on-behalf-of-user-02).
It is an authorization-code grant, not token exchange:

- ``GET /oauth/authorize`` takes ``requested_actor`` (the agent) plus PKCE. The mock
  auto-consents for ``login_hint`` (the user) and returns the code as JSON.
- ``POST /oauth/token`` (``grant_type=authorization_code``) takes the code, the PKCE
  verifier and an ``actor_token`` issued to the agent; its ``sub`` must equal the
  consented ``requested_actor``. The access token has ``sub`` = user, ``azp`` = client
  and ``act.sub`` = agent, the same ``act`` shape as token exchange.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException, Query
from jwt.algorithms import RSAAlgorithm
from pydantic import BaseModel

ISSUER = os.environ.get("IDENTITY_ISSUER", "http://localhost:8002")
AUDIENCE = "seam-graph"
KID = "seam-mock-1"
TOKEN_TTL_SECONDS = 3600
TOKEN_EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
JWT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"
EXPERIMENTAL_AGENT_OBO = os.environ.get("IDENTITY_EXPERIMENTAL_AGENT_OBO", "false") == "true"
AUTH_CODE_TTL_SECONDS = 120

KEY_FILE = Path(os.environ.get("IDENTITY_KEY_FILE", "data/identity/signing-key.pem"))


def _load_or_create_key() -> rsa.RSAPrivateKey:
    if KEY_FILE.exists():
        return serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return key


_private_key = _load_or_create_key()
_public_jwk = RSAAlgorithm.to_jwk(_private_key.public_key(), as_dict=True) | {
    "kid": KID,
    "use": "sig",
    "alg": "RS256",
}

app = FastAPI(title="seam-graph mock identity")


class TokenRequest(BaseModel):
    sub: str
    principal_type: Literal["user", "agent", "service"]
    tenant: str | None = None
    extra: dict = {}


def _sign(claims: dict) -> str:
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
        "jti": str(uuid.uuid4()),
        **claims,
    }
    return jwt.encode(payload, _private_key, algorithm="RS256", headers={"kid": KID})


def _verify(token: str) -> dict:
    try:
        return jwt.decode(token, _private_key.public_key(), algorithms=["RS256"], audience=AUDIENCE)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=400, detail=f"invalid token: {exc}") from exc


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/.well-known/jwks.json")
def jwks() -> dict:
    return {"keys": [_public_jwk]}


@app.post("/token")
def issue_token(req: TokenRequest) -> dict:
    claims = {"sub": req.sub, "principal_type": req.principal_type, **req.extra}
    if req.tenant:
        claims["tenant"] = req.tenant
    return {"access_token": _sign(claims), "token_type": "Bearer", "expires_in": TOKEN_TTL_SECONDS}


@app.post("/token/exchange")
def exchange_token(
    grant_type: Annotated[str, Form()],
    subject_token: Annotated[str, Form()],
    actor_token: Annotated[str, Form()],
    subject_token_type: Annotated[str, Form()] = JWT_TOKEN_TYPE,
    actor_token_type: Annotated[str, Form()] = JWT_TOKEN_TYPE,
) -> dict:
    if grant_type != TOKEN_EXCHANGE_GRANT:
        raise HTTPException(status_code=400, detail="unsupported_grant_type")
    subject = _verify(subject_token)
    actor = _verify(actor_token)

    act = {"sub": actor["sub"], "principal_type": actor.get("principal_type")}
    if "act" in subject:
        # RFC 8693 4.1: the current actor is outermost; prior actors nest inside it.
        # An agent handing work to another agent keeps the whole chain visible.
        act["act"] = subject["act"]

    claims = {
        "sub": subject["sub"],
        "principal_type": subject.get("principal_type"),
        "act": act,
    }
    if "tenant" in subject:
        claims["tenant"] = subject["tenant"]
    return {
        "access_token": _sign(claims),
        "issued_token_type": JWT_TOKEN_TYPE,
        "token_type": "Bearer",
        "expires_in": TOKEN_TTL_SECONDS,
    }


# --- Experimental: IETF agent on-behalf-of draft profile -----------------------------

_auth_codes: dict[str, dict] = {}


def _require_experimental() -> None:
    if not EXPERIMENTAL_AGENT_OBO:
        raise HTTPException(status_code=404, detail="agent on-behalf-of profile is disabled")


@app.get("/oauth/authorize")
def authorize(
    client_id: str,
    requested_actor: str,
    login_hint: Annotated[str, Query(description="the user consenting (mock: no login UI)")],
    code_challenge: str,
    response_type: str = "code",
    code_challenge_method: str = "S256",
    scope: str = "",
    state: str | None = None,
) -> dict:
    _require_experimental()
    if response_type != "code" or code_challenge_method != "S256":
        raise HTTPException(status_code=400, detail="unsupported response_type or PKCE method")
    code = secrets.token_urlsafe(24)
    _auth_codes[code] = {
        "client_id": client_id, "user": login_hint, "actor": requested_actor,
        "challenge": code_challenge, "scope": scope,
        "expires": time.time() + AUTH_CODE_TTL_SECONDS,
    }  # fmt: skip
    return {"code": code, "state": state}


@app.post("/oauth/token")
def authorization_code_token(
    grant_type: Annotated[str, Form()],
    code: Annotated[str, Form()],
    code_verifier: Annotated[str, Form()],
    client_id: Annotated[str, Form()],
    actor_token: Annotated[str, Form()],
) -> dict:
    _require_experimental()
    if grant_type != "authorization_code":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")
    grant = _auth_codes.pop(code, None)
    if not grant or grant["expires"] < time.time() or grant["client_id"] != client_id:
        raise HTTPException(status_code=400, detail="invalid_grant")
    digest = hashlib.sha256(code_verifier.encode()).digest()
    if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant["challenge"]:
        raise HTTPException(status_code=400, detail="invalid_grant: PKCE verification failed")
    actor = _verify(actor_token)
    if actor["sub"] != grant["actor"]:
        raise HTTPException(status_code=400, detail="invalid_grant: actor does not match consent")
    claims = {
        "sub": grant["user"],
        "principal_type": "user",
        "azp": client_id,
        "act": {"sub": actor["sub"], "principal_type": actor.get("principal_type")},
        "scope": grant["scope"],
    }
    return {"access_token": _sign(claims), "token_type": "Bearer", "expires_in": TOKEN_TTL_SECONDS}
