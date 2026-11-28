#!/usr/bin/env bash
# Ingest the estate into DataHub. Run via: docker compose --profile datahub run --rm datahub-ingest
set -euo pipefail

# svc_datahub authenticates to Trino with its own token, like every other caller.
TRINO_JWT=$(python3 - <<'PY'
import json, os, urllib.request
req = urllib.request.Request(
    os.environ["IDENTITY_URL"] + "/token",
    data=json.dumps({"sub": "svc_datahub", "principal_type": "service"}).encode(),
    headers={"Content-Type": "application/json"},
)
print(json.load(urllib.request.urlopen(req))["access_token"])
PY
)
export TRINO_JWT

for recipe in ${RECIPES:-postgres-ops iceberg-estate trino-ops trino-lakehouse trino-virtual glossary}; do
  echo "=== ingesting ${recipe}"
  datahub ingest -c "/recipes/${recipe}.yml"
done
