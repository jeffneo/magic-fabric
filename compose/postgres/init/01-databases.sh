#!/usr/bin/env bash
# Postgres runs this once, on first start of an empty volume. The SQL lives in
# 01-databases.psql (an extension the entrypoint skips) so the role passwords can be
# passed from the environment (.env via compose) as psql variables.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v trino_connector_password="$TRINO_CONNECTOR_PASSWORD" \
  -v app_tool_password="$APP_TOOL_PASSWORD" \
  -v datahub_reader_password="$DATAHUB_READER_PASSWORD" \
  -f /docker-entrypoint-initdb.d/01-databases.psql
