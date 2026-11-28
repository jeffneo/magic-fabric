"""Append generated rows to Iceberg tables through the Polaris REST catalog.

Tables are created by ``iceberg.sql`` through Trino first; this module only writes
data, converting each row to the table's own Arrow schema.
"""

from __future__ import annotations

import os
from decimal import Decimal

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.catalog.rest import RestCatalog

from seamenv import polaris_credential, require

from .generate import Table


def catalog() -> RestCatalog:
    """The ``estate`` catalog (warehouse and archive namespaces)."""
    return catalog_named(os.environ.get("POLARIS_CATALOG", "estate"))


def catalog_named(name: str) -> RestCatalog:
    uri = os.environ.get("POLARIS_URI", "http://localhost:8182/api/catalog")
    return load_catalog(
        f"polaris-{name}",
        type="rest",
        uri=uri,
        warehouse=name,
        credential=polaris_credential(),
        scope="PRINCIPAL_ROLE:ALL",
        **{
            # The catalogs are configured without STS, so ask for no credential vending
            # (pyiceberg asks for vended credentials unless this header is set).
            "header.X-Iceberg-Access-Delegation": "",
            "oauth2-server-uri": f"{uri}/v1/oauth/tokens",
            "s3.endpoint": os.environ.get("S3_ENDPOINT", "http://localhost:9000"),
            "s3.access-key-id": os.environ.get("S3_ACCESS_KEY") or require("MINIO_ROOT_USER"),
            "s3.secret-access-key": (
                os.environ.get("S3_SECRET_KEY") or require("MINIO_ROOT_PASSWORD")
            ),
            "s3.region": os.environ.get("S3_REGION", "us-east-1"),
            "s3.path-style-access": "true",
        },
    )


def _coerce(value, arrow_type: pa.DataType):
    if value is None:
        return None
    if pa.types.is_decimal(arrow_type):
        return Decimal(str(round(float(value), arrow_type.scale)))
    if pa.types.is_floating(arrow_type):
        return float(value)
    if pa.types.is_integer(arrow_type):
        return int(value)
    return value


def append(cat: RestCatalog, namespace: str, tables: dict[str, Table]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, table in tables.items():
        ice = cat.load_table(f"{namespace}.{name}")
        schema = ice.schema().as_arrow()
        types = [schema.field(c).type for c in table.columns]
        columns = {
            c: pa.array([_coerce(r[i], types[i]) for r in table.rows], type=types[i])
            for i, c in enumerate(table.columns)
        }
        ice.append(pa.table(columns, schema=pa.schema([schema.field(c) for c in table.columns])))
        counts[f"{namespace}.{name}"] = len(table.rows)
    return counts


def set_namespace_properties(cat: RestCatalog, namespace: str, props: dict[str, str]) -> None:
    cat.update_namespace_properties(namespace, updates=props)
