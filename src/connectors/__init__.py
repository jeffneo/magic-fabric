"""Sync connectors: one per home system, idempotent upserts of mirror identities."""

import seamenv  # noqa: F401  (loads .env before any module reads settings)
