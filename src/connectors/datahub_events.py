"""Keep the DataHub mirror current by consuming DataHub's metadata change log.

DataHub publishes every aspect change to the MetadataChangeLog Kafka topic (Avro,
Confluent wire format, schemas served by GMS's built-in registry). For each changed
dataset this re-fetches the entity by GraphQL and re-applies its mirror, scoped to that
dataset, rather than decoding every aspect type.
"""

from __future__ import annotations

import io
import os
import struct
import time
from collections.abc import Callable

import fastavro
import httpx
from confluent_kafka import Consumer

from .datahub import DataHubConnector

BOOTSTRAP = os.environ.get("DATAHUB_KAFKA", "localhost:9092")
TOPIC = os.environ.get("DATAHUB_MCL_TOPIC", "MetadataChangeLog_Versioned_v1")
REGISTRY = os.environ.get("DATAHUB_SCHEMA_REGISTRY",
                          "http://localhost:8085/schema-registry/api")  # fmt: skip
GROUP = os.environ.get("DATAHUB_MCL_GROUP", "seam-graph-mirror")

_schemas: dict[int, dict] = {}


def decode(value: bytes) -> dict:
    magic, schema_id = struct.unpack(">bI", value[:5])
    if magic != 0:
        raise ValueError("not Confluent wire format")
    if schema_id not in _schemas:
        r = httpx.get(f"{REGISTRY}/schemas/ids/{schema_id}", timeout=10).raise_for_status()
        _schemas[schema_id] = fastavro.parse_schema(__import__("json").loads(r.json()["schema"]))
    return fastavro.schemaless_reader(io.BytesIO(value[5:]), _schemas[schema_id])


def watch(
    on_batch: Callable[[list[str]], None],
    *,
    seconds: float | None = None,
    from_beginning: bool = False,
    window: float = 2.0,
) -> int:
    """Consume change-log events; call ``on_batch(dataset_urns)`` every ``window`` s."""
    consumer = Consumer({
        "bootstrap.servers": BOOTSTRAP, "group.id": GROUP,
        "auto.offset.reset": "earliest" if from_beginning else "latest",
        "enable.auto.commit": True,
    })  # fmt: skip
    consumer.subscribe([TOPIC])
    deadline = time.monotonic() + seconds if seconds else None
    handled = 0
    pending: set[str] = set()
    flush_at = time.monotonic() + window
    try:
        while deadline is None or time.monotonic() < deadline:
            msg = consumer.poll(0.5)
            if msg is not None and not msg.error() and msg.value():
                event = decode(msg.value())
                if event.get("entityType") == "dataset" and event.get("entityUrn"):
                    pending.add(event["entityUrn"])
            if pending and time.monotonic() >= flush_at:
                on_batch(sorted(pending))
                handled += len(pending)
                pending.clear()
            if time.monotonic() >= flush_at:
                flush_at = time.monotonic() + window
        if pending:
            on_batch(sorted(pending))
            handled += len(pending)
    finally:
        consumer.close()
    return handled


def mirror_batch(driver, database: str) -> Callable[[list[str]], None]:
    from graph.sync import apply

    connector = DataHubConnector()

    def handle(urns: list[str]) -> None:
        snap, scope = connector.extract_datasets(urns)
        print(apply(driver, connector, snap, database=database, scope=scope),
              f"[{len(urns)} dataset(s) changed]", flush=True)  # fmt: skip

    return handle
