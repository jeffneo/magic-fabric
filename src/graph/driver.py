"""Neo4j driver setup."""

from __future__ import annotations

import os

from neo4j import Driver, GraphDatabase

from seamenv import require

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_DATABASE = os.environ.get("NEO4J_DATABASE", "neo4j")


def driver() -> Driver:
    # Optional governance properties (deprecatedBy, supersedes...) are often absent
    # from the whole database; the server's "unknown property key" notices are noise.
    return GraphDatabase.driver(
        NEO4J_URI,
        auth=(NEO4J_USER, require("NEO4J_PASSWORD")),  # from .env or compose
        notifications_disabled_classifications=["UNRECOGNIZED"],
    )
