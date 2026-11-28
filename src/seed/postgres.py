"""Load generated tables into the ops and warehouse Postgres databases."""

from __future__ import annotations

from pathlib import Path

import psycopg
from psycopg import sql

from .generate import Table


def load_database(dsn: str, ddl_file: Path, tables: dict[str, Table]) -> dict[str, int]:
    """Recreate the schemas from ``ddl_file`` and bulk-load ``tables`` in one transaction."""
    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(ddl_file.read_text())
        for name, table in tables.items():
            schema, rel = name.split(".")
            stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier(schema, rel),
                sql.SQL(", ").join(map(sql.Identifier, table.columns)),
            )
            with cur.copy(stmt) as copy:
                for row in table.rows:
                    copy.write_row(row)
            counts[name] = len(table.rows)
        cur.execute("ANALYZE")
    return counts
