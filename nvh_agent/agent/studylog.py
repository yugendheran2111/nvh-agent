"""Study log in DuckDB: one row per agent study (table ``studies``).

The table lives in the same database as the run registry (``runs/nvh.duckdb``
by default, ``$NVH_DUCKDB_PATH`` otherwise) and is written under the same
cross-process lock (``<db>.lock``), after the MCP servers of the study have
stopped.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from nvh_agent.filelock import FileLock

LOCK_TIMEOUT_S = 60.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS studies (
    study_id VARCHAR PRIMARY KEY, created TIMESTAMP, git_commit VARCHAR,
    request VARCHAR, model VARCHAR, effort VARCHAR, auth VARCHAR, dry_run BOOLEAN,
    solver_budget INTEGER, status VARCHAR, verified_status VARCHAR,
    turns INTEGER, tool_calls INTEGER, denied_calls INTEGER, solver_runs INTEGER,
    new_solves INTEGER, input_tokens BIGINT, output_tokens BIGINT,
    cache_read_tokens BIGINT, cache_creation_tokens BIGINT, cost_usd DOUBLE,
    wall_time_s DOUBLE, chosen_run_id VARCHAR, baseline_run_id VARCHAR,
    targets JSON, fixed_params JSON, claim JSON, verification JSON,
    study_dir VARCHAR, transcript_path VARCHAR, report_path VARCHAR, error VARCHAR)
"""
#: Columns added after the first schema (step 10); added to old tables on open.
#: ``total_input_tokens`` = input + cache read + cache write of the main model,
#: i.e. the whole context the model processed (``input_tokens`` alone is only
#: the uncached tail). ``model_usage`` keeps the per-model usage of the SDK
#: (includes the CLI's auxiliary Haiku call).
MIGRATIONS = (
    ("total_input_tokens", "BIGINT"),
    ("model_usage", "JSON"),
)
COLUMNS = (
    "study_id", "created", "git_commit", "request", "model", "effort", "auth", "dry_run",
    "solver_budget", "status", "verified_status", "turns", "tool_calls", "denied_calls",
    "solver_runs", "new_solves", "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_creation_tokens", "cost_usd", "wall_time_s", "chosen_run_id", "baseline_run_id",
    "targets", "fixed_params", "claim", "verification", "study_dir", "transcript_path",
    "report_path", "error", "total_input_tokens", "model_usage",
)  # fmt: skip
JSON_COLUMNS = ("targets", "fixed_params", "claim", "verification", "model_usage")
TOKEN_PARTS = ("input_tokens", "cache_read_tokens", "cache_creation_tokens")


def _ensure_schema(con: Any) -> None:  # noqa: ANN401 - duckdb connection
    """Create the table and add columns introduced after the first schema.

    Rows written before a column existed get it filled where it can be
    derived (``total_input_tokens`` from the three token parts).
    """
    con.execute(SCHEMA)
    have = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns "
                                      "WHERE table_name = 'studies'").fetchall()}  # fmt: skip
    for name, typ in MIGRATIONS:
        if name not in have:
            con.execute(f"ALTER TABLE studies ADD COLUMN {name} {typ}")
    con.execute("UPDATE studies SET total_input_tokens = coalesce(input_tokens, 0) + "
                "coalesce(cache_read_tokens, 0) + coalesce(cache_creation_tokens, 0) "
                "WHERE total_input_tokens IS NULL AND input_tokens IS NOT NULL")  # fmt: skip


def default_db_path() -> Path:
    """The registry database of the default MCP workspace."""
    from nvh_agent.data.duckdb_registry import default_db_path as _db
    from nvh_agent.registry import default_root

    return _db(default_root())


def log_study(row: dict[str, Any], db_path: str | Path | None = None) -> Path:
    """Insert (or replace) one study row.

    Args:
        row: Values keyed by :data:`COLUMNS` (missing ones are NULL; JSON
            columns take any JSON-serialisable value).
        db_path: DuckDB file (default :func:`default_db_path`).

    Returns:
        The database path.

    """
    db = Path(db_path) if db_path else default_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    unknown = set(row) - set(COLUMNS)
    if unknown:
        raise KeyError(f"unknown study columns {sorted(unknown)}")
    row = dict(row)
    if row.get("total_input_tokens") is None and row.get("input_tokens") is not None:
        row["total_input_tokens"] = sum(int(row.get(k) or 0) for k in TOKEN_PARTS)
    values = []
    for c in COLUMNS:
        v = row.get(c)
        if c in JSON_COLUMNS and v is not None:
            v = json.dumps(v, default=str)
        if c == "created" and v is None:
            v = datetime.now(UTC).replace(tzinfo=None)
        values.append(v)
    with FileLock(db.with_name(db.name + ".lock"), LOCK_TIMEOUT_S):
        con = duckdb.connect(str(db))
        try:
            _ensure_schema(con)
            con.execute("DELETE FROM studies WHERE study_id = ?", [row["study_id"]])
            con.execute(f"INSERT INTO studies ({', '.join(COLUMNS)}) VALUES "
                        f"({', '.join('?' * len(COLUMNS))})", values)  # fmt: skip
        finally:
            con.close()
    return db


def read_studies(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """All study rows, newest first (JSON columns parsed)."""
    db = Path(db_path) if db_path else default_db_path()
    with FileLock(db.with_name(db.name + ".lock"), LOCK_TIMEOUT_S):
        con = duckdb.connect(str(db))
        try:
            _ensure_schema(con)
            cur = con.execute("SELECT * FROM studies ORDER BY created DESC")
            names = [d[0] for d in cur.description]
            rows = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
        finally:
            con.close()
    for r in rows:
        for c in JSON_COLUMNS:
            if isinstance(r.get(c), str):
                r[c] = json.loads(r[c])
    return rows
