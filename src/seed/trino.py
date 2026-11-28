"""Minimal Trino client over the HTTP statement protocol (no extra dependency).

Every request carries the caller's own JWT: Trino authenticates it and the OPA
plugin authorizes the query against that identity. There is no shared account.
"""

from __future__ import annotations

import os
import re
import ssl
from pathlib import Path

import httpx

from .scenario import REPO_ROOT

TRINO_URL = os.environ.get("TRINO_URL", "https://localhost:8443")
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:8002")
# The stack's self-signed dev cert, exported by `docker compose` into data/certs.
TRINO_CA = Path(os.environ.get("TRINO_CA", REPO_ROOT / "data" / "certs" / "trino-cert.pem"))


class TrinoError(RuntimeError):
    pass


def issue_token(sub: str, principal_type: str = "service", **extra) -> str:
    """Get a token for a principal from the mock identity service."""
    body = {"sub": sub, "principal_type": principal_type, "extra": extra}
    r = httpx.post(f"{IDENTITY_URL}/token", json=body, timeout=10)
    r.raise_for_status()
    return r.json()["access_token"]


def run(statement: str, token: str, url: str = TRINO_URL, timeout: float = 120) -> list[list]:
    headers = {"Authorization": f"Bearer {token}"}
    verify: ssl.SSLContext | bool = (
        ssl.create_default_context(cafile=str(TRINO_CA)) if TRINO_CA.exists() else False
    )
    with httpx.Client(timeout=timeout, verify=verify) as client:
        r = client.post(f"{url}/v1/statement", content=statement, headers=headers)
        if r.status_code != 200:
            raise TrinoError(f"HTTP {r.status_code}: {r.text[:300]}")
        body = r.json()
        rows: list[list] = []
        while True:
            if "error" in body:
                raise TrinoError(f"{body['error'].get('message')}\n--- statement ---\n{statement}")
            rows += body.get("data", [])
            if "nextUri" not in body:
                return rows
            body = client.get(body["nextUri"], headers=headers).json()


def split_statements(text: str) -> list[str]:
    """Split a SQL file on ``;`` at end of line, dropping ``--`` comment lines."""
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    return [s.strip() for s in re.split(r";\s*$", text, flags=re.M) if s.strip()]


def apply_file(path: Path, token: str, params: dict[str, str] | None = None) -> int:
    text = path.read_text()
    for k, v in (params or {}).items():
        text = text.replace("{{" + k + "}}", v)
    statements = split_statements(text)
    for s in statements:
        run(s, token)
    return len(statements)
