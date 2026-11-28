"""OpenFGA Check, returning the decision together with what was asked.

The graph never decides: it works out the context (which user, which object) and
OpenFGA answers. The returned Decision is recorded wherever the answer was used.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import cache

import httpx

OPENFGA_URL = os.environ.get("OPENFGA_URL", "http://localhost:8080")
STORE_NAME = os.environ.get("OPENFGA_STORE", "seam-graph")


@dataclass(frozen=True)
class Decision:
    allowed: bool
    engine: str
    user: str
    relation: str
    object: str
    model_id: str
    decided_at: str

    @property
    def ref(self) -> str:
        """Compact, recordable reference: what was checked and the answer."""
        verdict = "allow" if self.allowed else "deny"
        return f"{self.engine}:{self.user}#{self.relation}@{self.object}={verdict}"

    def as_dict(self) -> dict:
        return asdict(self)


@cache
def _store() -> tuple[str, str]:
    with httpx.Client(base_url=OPENFGA_URL, timeout=10) as c:
        stores = c.get("/stores").raise_for_status().json().get("stores", [])
        store = next(s["id"] for s in stores if s["name"] == STORE_NAME)
        models = c.get(f"/stores/{store}/authorization-models",
                       params={"page_size": 1}).raise_for_status().json()  # fmt: skip
        return store, models["authorization_models"][0]["id"]


def check(user: str, relation: str, obj: str) -> Decision:
    store, model_id = _store()
    body = {"authorization_model_id": model_id,
            "tuple_key": {"user": user, "relation": relation, "object": obj}}  # fmt: skip
    r = httpx.post(f"{OPENFGA_URL}/stores/{store}/check", json=body, timeout=10)
    r.raise_for_status()
    return Decision(
        allowed=bool(r.json().get("allowed")), engine="openfga", user=user,
        relation=relation, object=obj, model_id=model_id,
        decided_at=datetime.now(UTC).isoformat(),
    )  # fmt: skip


def reset_cache() -> None:
    """Forget the cached store and model (after re-seeding OpenFGA)."""
    _store.cache_clear()
