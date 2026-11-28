"""Local configuration for host-side code: dev credentials come from the environment,
filled from the repo's .env (copy .env.example). Values already in the environment
win, so containers keep exactly what compose gives them (there is no .env in the
image). Every package imports this first, so module-level settings see the values.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = Path(os.environ.get("SEAM_ENV_FILE", REPO_ROOT / ".env"))
load_dotenv(ENV_FILE, override=False)

# Postgres roles -> (user variable or fixed name, password variable).
_PG_ROLES = {
    "admin": ("POSTGRES_USER", "POSTGRES_PASSWORD"),
    "app_tool": ("app_tool", "APP_TOOL_PASSWORD"),
    "trino_connector": ("trino_connector", "TRINO_CONNECTOR_PASSWORD"),
    "datahub_reader": ("datahub_reader", "DATAHUB_READER_PASSWORD"),
}


def require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set: copy .env.example to .env at the repo "
                           "root (or export it)")  # fmt: skip
    return value


def postgres_dsn(role: str = "admin", db: str = "ops", host: str = "localhost:5432") -> str:
    user_var, password_var = _PG_ROLES[role]
    user = require(user_var) if user_var.isupper() else user_var
    return f"postgresql://{user}:{require(password_var)}@{host}/{db}"


def polaris_credential() -> str:
    """client_id:client_secret for Polaris (POLARIS_CREDENTIAL if set, as in compose)."""
    return os.environ.get("POLARIS_CREDENTIAL") or (
        f"{require('POLARIS_CLIENT_ID')}:{require('POLARIS_CLIENT_SECRET')}"
    )
