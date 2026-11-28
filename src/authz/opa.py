"""OPA evaluation for the data-class package, reporting which rules fired."""

from __future__ import annotations

import os

import httpx

OPA_URL = os.environ.get("OPA_URL", "http://localhost:8181")
PACKAGE = "seam.dataclass"


def evaluate(opa_input: dict) -> dict:
    """{allowed, fired: [rule...], ref} for data.seam.dataclass with ``opa_input``."""
    r = httpx.post(f"{OPA_URL}/v1/data/{PACKAGE.replace('.', '/')}",
                   json={"input": opa_input}, timeout=10)  # fmt: skip
    r.raise_for_status()
    doc = r.json().get("result", {})
    fired = sorted(k for k, v in doc.items() if k.startswith("deny_") and v is True)
    return {"allowed": bool(doc.get("allow")), "fired": fired}
