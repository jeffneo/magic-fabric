"""Smoke tests for the core compose stack. Skipped when the stack is not running.

Start it with:  docker compose up -d --build --wait
"""

from __future__ import annotations

import httpx
import jwt
import psycopg
import pytest

from seamenv import polaris_credential, postgres_dsn
from seed import trino

pytestmark = pytest.mark.stack


POLARIS = "http://localhost:8182"


def _up(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).is_success
    except httpx.HTTPError:
        return False


@pytest.fixture(scope="module", autouse=True)
def require_stack():
    if not _up("http://localhost:8002/health"):
        pytest.skip("compose stack is not running")


@pytest.mark.parametrize("db", ["ops", "openfga", "polaris"])
def test_postgres_databases(db):
    with psycopg.connect(postgres_dsn("admin", db=db), connect_timeout=3) as conn:
        assert conn.execute("select current_database()").fetchone()[0] == db


def test_postgres_roles_do_not_bypass_rls():
    with psycopg.connect(postgres_dsn("admin")) as conn:
        rows = conn.execute(
            "select rolname, rolbypassrls from pg_roles "
            "where rolname in ('trino_connector', 'app_tool', 'datahub_reader')"
        ).fetchall()
    assert dict(rows) == {"trino_connector": False, "app_tool": False, "datahub_reader": False}


def test_polaris_catalogs_on_minio():
    client_id, client_secret = polaris_credential().split(":", 1)
    tok = httpx.post(
        f"{POLARIS}/api/catalog/v1/oauth/tokens",
        data={"grant_type": "client_credentials", "client_id": client_id,
              "client_secret": client_secret, "scope": "PRINCIPAL_ROLE:ALL"},
    ).json()["access_token"]  # fmt: skip
    cats = httpx.get(
        f"{POLARIS}/api/management/v1/catalogs", headers={"Authorization": f"Bearer {tok}"}
    ).json()["catalogs"]
    by_name = {c["name"]: c for c in cats}
    assert {"estate", "virtual"} <= by_name.keys()
    for name in ("estate", "virtual"):
        storage = by_name[name]["storageConfigInfo"]
        assert storage["storageType"] == "S3"
        assert storage["stsUnavailable"] is True


def test_trino_requires_a_token():
    r = httpx.post(
        "https://localhost:8443/v1/statement",
        content="SELECT 1",
        headers={"X-Trino-User": "anyone"},
        verify=False,
    )
    assert r.status_code == 401


def test_trino_catalogs_exclude_any_lake_shortcut():
    catalogs = {r[0] for r in trino.run("SHOW CATALOGS", trino.issue_token("svc_seed"))}
    assert {"ops", "lakehouse", "virtual"} <= catalogs


def test_opa_trino_policy_decides_per_caller():
    def decide(user: str, operation: str, catalog: str) -> bool:
        body = {"input": {
            "context": {"identity": {"user": user, "groups": []}},
            "action": {"operation": operation, "resource": {"catalog": {"name": catalog}}},
        }}  # fmt: skip
        return httpx.post("http://localhost:8181/v1/data/trino/allow", json=body).json()["result"]

    assert decide("svc_seed", "CreateSchema", "lakehouse")
    assert decide("u_pm_jordan", "AccessCatalog", "virtual")
    assert not decide("u_pm_jordan", "AccessCatalog", "ops")
    assert not decide("u_pm_jordan", "CreateSchema", "lakehouse")


def test_openfga_and_opa():
    assert _up("http://localhost:8080/healthz")
    r = httpx.post("http://localhost:8181/v1/data/seam/authz/allow", json={"input": {}})
    assert r.json() == {"result": False}


def test_python_services_healthy():
    # analytics-api, authzen (which also checks the graph), planner, agents
    for port in (8000, 8001, 8003, 9100):
        body = httpx.get(f"http://localhost:{port}/health").json()
        assert body["status"] == "ok", body


def test_authzen_denies_an_unknown_resource():
    req = {
        "subject": {"type": "agent", "id": "a_portfolio_analyst"},
        "action": {"name": "read"},
        "resource": {"type": "concept", "id": "no_such_concept"},
    }
    body = httpx.post("http://localhost:8001/access/v1/evaluation", json=req).json()
    assert body["decision"] is False
    assert body["context"]["reason"] == "unknown concept 'no_such_concept'"


def test_token_exchange_records_act_chain():
    base = "http://localhost:8002"
    user = httpx.post(
        f"{base}/token", json={"sub": "u_pm_jordan", "principal_type": "user", "tenant": "t1"}
    ).json()["access_token"]
    agent = trino.issue_token("a_portfolio_analyst", "agent")
    delegated = httpx.post(
        f"{base}/token/exchange",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": user,
            "actor_token": agent,
        },
    ).json()["access_token"]
    jwk = httpx.get(f"{base}/.well-known/jwks.json").json()["keys"][0]
    claims = jwt.decode(delegated, jwt.PyJWK(jwk).key, algorithms=["RS256"], audience="seam-graph")
    assert claims["sub"] == "u_pm_jordan"
    assert claims["act"]["sub"] == "a_portfolio_analyst"


def test_experimental_agent_obo_profile_gives_the_same_claims_as_token_exchange():
    from agent import client

    obo = jwt.decode(client.obo_token("a_portfolio_analyst", "u_pm_jordan"),
                     options={"verify_signature": False})  # fmt: skip
    exchanged = jwt.decode(client.acting_token("a_portfolio_analyst", "u_pm_jordan"),
                           options={"verify_signature": False})  # fmt: skip
    assert (obo["sub"], obo["act"]["sub"]) == (exchanged["sub"], exchanged["act"]["sub"])
    assert obo["azp"] == "seam-demo"


def test_otel_collector_accepts_otlp():
    r = httpx.post("http://localhost:4318/v1/traces", json={"resourceSpans": []})
    assert r.is_success


def test_agent_cards_follow_a2a():
    card = httpx.get("http://localhost:9100/a_portfolio_analyst/.well-known/agent-card.json").json()
    for field in ("name", "description", "version", "supportedInterfaces", "capabilities",
                  "defaultInputModes", "defaultOutputModes", "skills"):  # fmt: skip
        assert field in card, field
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"
