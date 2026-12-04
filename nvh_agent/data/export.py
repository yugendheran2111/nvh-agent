"""Parquet export of the DuckDB registry tables (one file per table)."""

from __future__ import annotations

from pathlib import Path

import duckdb

EXPORT_TABLES = ("designs", "meshes", "runs", "run_modes", "doe_points", "reports", "tool_calls")


def export_parquet(db_path: str | Path, out_dir: str | Path) -> dict[str, int]:
    """Write every registry table to ``<out_dir>/<table>.parquet``.

    Uses DuckDB's own ``COPY ... (FORMAT parquet)``, so list columns
    (effective mass per mode) and JSON records survive as Parquet lists and
    strings. The database is opened read-only.

    Args:
        db_path: DuckDB file written by
            :class:`nvh_agent.data.duckdb_registry.DuckDbRegistry`.
        out_dir: Target folder (created if missing).

    Returns:
        Row count per exported table.

    Raises:
        FileNotFoundError: If the database does not exist.

    """
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(f"no DuckDB registry at {db_path}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        existing = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        for table in EXPORT_TABLES:
            if table not in existing:
                continue
            target = (out / f"{table}.parquet").as_posix().replace("'", "''")
            con.execute(f"COPY (SELECT * FROM {table}) TO '{target}' (FORMAT parquet)")
            counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        con.close()
    return counts
