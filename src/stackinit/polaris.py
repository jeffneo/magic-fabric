"""Create the Polaris catalogs on MinIO, once (idempotent).

- ``estate``  : Iceberg tables, namespaces ``warehouse`` and ``archive``
- ``virtual`` : Iceberg views only, the virtualization layer's logical views

No STS: Polaris and every engine use their own S3 credentials for MinIO.
Usage: python -m stackinit.polaris
"""

from __future__ import annotations

import os
import sys
import time

import httpx

from seamenv import polaris_credential

POLARIS = os.environ.get("POLARIS_URL", "http://polaris:8181")
CREDENTIAL = polaris_credential()
BUCKET = os.environ.get("S3_BUCKET", "warehouse")
# `endpoint` is what clients outside compose see; Polaris itself uses endpointInternal.
S3_ENDPOINT = os.environ.get("S3_ENDPOINT", "http://localhost:9000")
S3_ENDPOINT_INTERNAL = os.environ.get("S3_ENDPOINT_INTERNAL", "http://minio:9000")
CATALOGS = ("estate", "virtual")
# Trino drops tables with purge; Polaris refuses purge unless the catalog allows it.
CATALOG_PROPERTIES = {"polaris.config.drop-with-purge.enabled": "true"}


def token(client: httpx.Client) -> str:
    cid, secret = CREDENTIAL.split(":", 1)
    for attempt in range(30):
        try:
            r = client.post(
                f"{POLARIS}/api/catalog/v1/oauth/tokens",
                data={"grant_type": "client_credentials", "client_id": cid,
                      "client_secret": secret, "scope": "PRINCIPAL_ROLE:ALL"},
            )  # fmt: skip
            r.raise_for_status()
            return r.json()["access_token"]
        except httpx.HTTPError as exc:
            print(f"waiting for polaris ({exc.__class__.__name__}), attempt {attempt + 1}")
            time.sleep(2)
    sys.exit("polaris did not become ready")


def ensure_catalog(client: httpx.Client, name: str) -> None:
    base = f"{POLARIS}/api/management/v1/catalogs"
    existing = client.get(f"{base}/{name}")
    if existing.status_code == 200:
        cat = existing.json()
        props = cat.get("properties", {})
        if any(props.get(k) != v for k, v in CATALOG_PROPERTIES.items()):
            client.put(
                f"{base}/{name}",
                json={"currentEntityVersion": cat["entityVersion"],
                      "properties": props | CATALOG_PROPERTIES},
            ).raise_for_status()  # fmt: skip
            print(f"catalog {name} exists; updated properties")
        else:
            print(f"catalog {name} exists")
    else:
        location = f"s3://{BUCKET}/{name}"
        body = {"catalog": {
            "name": name, "type": "INTERNAL", "readOnly": False,
            "properties": {"default-base-location": location} | CATALOG_PROPERTIES,
            "storageConfigInfo": {
                "storageType": "S3", "allowedLocations": [location],
                "endpoint": S3_ENDPOINT, "endpointInternal": S3_ENDPOINT_INTERNAL,
                "pathStyleAccess": True, "stsUnavailable": True, "region": "us-east-1",
            },
        }}  # fmt: skip
        client.post(base, json=body).raise_for_status()
        print(f"created catalog {name} at {location}")
    # catalog_admin (held by root via service_admin) also needs content rights.
    client.put(
        f"{base}/{name}/catalog-roles/catalog_admin/grants",
        json={"grant": {"type": "catalog", "privilege": "CATALOG_MANAGE_CONTENT"}},
    ).raise_for_status()


def main() -> None:
    with httpx.Client(timeout=30) as client:
        client.headers["Authorization"] = f"Bearer {token(client)}"
        for name in CATALOGS:
            ensure_catalog(client, name)


if __name__ == "__main__":
    main()
