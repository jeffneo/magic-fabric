"""Experimental IETF agent on-behalf-of profile in the mock identity service. No stack needed."""

from __future__ import annotations

import base64
import hashlib
import importlib
import secrets

import jwt
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def identity(tmp_path, monkeypatch):
    monkeypatch.setenv("IDENTITY_KEY_FILE", str(tmp_path / "key.pem"))
    monkeypatch.setenv("IDENTITY_EXPERIMENTAL_AGENT_OBO", "true")
    import identity.app as app_module

    module = importlib.reload(app_module)
    yield module, TestClient(module.app)
    monkeypatch.setenv("IDENTITY_EXPERIMENTAL_AGENT_OBO", "false")
    importlib.reload(app_module)


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.rstrip(b"=").decode()


def _agent_token(client: TestClient, sub: str) -> str:
    body = {"sub": sub, "principal_type": "agent"}
    return client.post("/token", json=body).json()["access_token"]


def _code(client: TestClient, actor: str, challenge: str) -> str:
    params = {"client_id": "demo-client", "requested_actor": actor,
              "login_hint": "u_pm_jordan", "code_challenge": challenge}  # fmt: skip
    return client.get("/oauth/authorize", params=params).json()["code"]


def test_obo_token_carries_user_subject_and_agent_actor(identity):
    module, client = identity
    verifier, challenge = _pkce()
    code = _code(client, "a_portfolio_analyst", challenge)
    r = client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
        "client_id": "demo-client", "actor_token": _agent_token(client, "a_portfolio_analyst"),
    })  # fmt: skip
    assert r.status_code == 200, r.text
    claims = jwt.decode(
        r.json()["access_token"], module._private_key.public_key(),
        algorithms=["RS256"], audience="seam-graph",
    )  # fmt: skip
    assert claims["sub"] == "u_pm_jordan"
    assert claims["azp"] == "demo-client"
    assert claims["act"]["sub"] == "a_portfolio_analyst"


def test_obo_rejects_an_actor_the_user_did_not_consent_to(identity):
    _, client = identity
    verifier, challenge = _pkce()
    code = _code(client, "a_portfolio_analyst", challenge)
    r = client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
        "client_id": "demo-client", "actor_token": _agent_token(client, "a_settlement_ops"),
    })  # fmt: skip
    assert r.status_code == 400


def test_obo_rejects_a_bad_pkce_verifier(identity):
    _, client = identity
    _, challenge = _pkce()
    code = _code(client, "a_portfolio_analyst", challenge)
    r = client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "code_verifier": "wrong",
        "client_id": "demo-client", "actor_token": _agent_token(client, "a_portfolio_analyst"),
    })  # fmt: skip
    assert r.status_code == 400
