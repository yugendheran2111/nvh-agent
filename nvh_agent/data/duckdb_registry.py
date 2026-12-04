"""DuckDB backend of the artifact registry, with typed tables for analysis.

Implements :class:`nvh_agent.registry.Registry` on one DuckDB file (default
``<repo>/runs/nvh.duckdb`` for the default workspace, ``<root>/nvh.duckdb``
otherwise, override with ``$NVH_DUCKDB_PATH``). Select it with
``NVH_REGISTRY_BACKEND=duckdb``; MCP servers and :mod:`nvh_agent.pipeline`
only see the abstract interface.

Every artifact table keeps the full merged record as JSON in ``record``
(this is what :meth:`get` returns, identical to the JSON backend) next to
typed columns extracted from it at write time:

- ``designs``: all parameters, mass_kg, volume_mm3, CoG, cad_time_s.
- ``meshes``: element size, counts, quality metrics, mesh_time_s, pass/fail.
- ``runs``: status and failure reason, f1..f10, label_1..label_10,
  effective mass x/y/z per mode (``DOUBLE[]``, % of part mass), stage wall
  times (cad, mesh, solve = ccx, post, total) in s.
- ``run_modes``: long format, one row per (run_id, mode_index), because the
  mode order switches between designs.
- ``reports``, ``doe_points`` (one row per DOE sample: set, index, params,
  ids, status, failure stage / reason, stage times).
- ``tool_calls``: the audit trail.

Every row carries ``git_commit`` (short hash of the code that wrote it) and
``created`` / ``updated`` timestamps (UTC).

DuckDB allows one writing process per file, and MCP servers and DOE workers
run in parallel processes, so every operation opens a short-lived
connection under a cross-process :class:`~nvh_agent.filelock.FileLock`.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from nvh_agent.cad.params import PARAM_RANGES
from nvh_agent.filelock import FileLock
from nvh_agent.registry import (
    KINDS,
    LOCK_TIMEOUT_S,
    ArtifactNotFoundError,
    Kind,
    Registry,
    _check_kind,
    _now,
    default_root,
)

DB_ENV_VAR = "NVH_DUCKDB_PATH"
DB_NAME = "nvh.duckdb"
N_MODE_COLUMNS = 10
REPO = Path(__file__).resolve().parents[2]

TABLES: dict[str, str] = {
    "design": "designs",
    "mesh": "meshes",
    "run": "runs",
    "report": "reports",
    "doe_point": "doe_points",
}

_PARAM_COLS = ", ".join(f"{name} DOUBLE" for name in PARAM_RANGES)
_FREQ_COLS = ", ".join(f"f{i} DOUBLE" for i in range(1, N_MODE_COLUMNS + 1))
_LABEL_COLS = ", ".join(f"label_{i} VARCHAR" for i in range(1, N_MODE_COLUMNS + 1))
_COMMON = "id VARCHAR PRIMARY KEY, git_commit VARCHAR, created TIMESTAMP, updated TIMESTAMP"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS designs ({_COMMON}, name VARCHAR, {_PARAM_COLS},
    mass_kg DOUBLE, volume_mm3 DOUBLE, cog_x_mm DOUBLE, cog_y_mm DOUBLE, cog_z_mm DOUBLE,
    n_bolt_hole_faces INTEGER, cad_time_s DOUBLE, step_path VARCHAR, record JSON);
CREATE TABLE IF NOT EXISTS meshes ({_COMMON}, design_id VARCHAR, element_size_mm DOUBLE,
    passed BOOLEAN, n_elements INTEGER, n_nodes INTEGER, n_fixed_nodes INTEGER,
    min_scaled_jacobian DOUBLE, mean_scaled_jacobian DOUBLE, min_gamma DOUBLE,
    max_edge_ratio DOUBLE, pct_poor DOUBLE, mesh_volume_mm3 DOUBLE, mesh_time_s DOUBLE,
    problems VARCHAR, suggestion VARCHAR, deck_path VARCHAR, record JSON);
CREATE TABLE IF NOT EXISTS runs ({_COMMON}, mesh_id VARCHAR, design_id VARCHAR,
    status VARCHAR, failure_stage VARCHAR, failure_reason VARCHAR, n_modes INTEGER,
    n_nodes INTEGER, element_size_mm DOUBLE, mass_kg DOUBLE, {_FREQ_COLS}, {_LABEL_COLS},
    eff_mass_x_pct DOUBLE[], eff_mass_y_pct DOUBLE[], eff_mass_z_pct DOUBLE[],
    cad_time_s DOUBLE, mesh_time_s DOUBLE, solve_time_s DOUBLE, post_time_s DOUBLE,
    total_time_s DOUBLE, threads INTEGER, run_dir VARCHAR, record JSON);
CREATE TABLE IF NOT EXISTS run_modes (run_id VARCHAR, mode_index INTEGER, label VARCHAR,
    family VARCHAR, flexing_member VARCHAR, freq_hz DOUBLE, eff_mass_x_pct DOUBLE,
    eff_mass_y_pct DOUBLE, eff_mass_z_pct DOUBLE, PRIMARY KEY (run_id, mode_index));
CREATE TABLE IF NOT EXISTS reports ({_COMMON}, record JSON);
CREATE TABLE IF NOT EXISTS doe_points ({_COMMON}, set_name VARCHAR, point_index INTEGER,
    {_PARAM_COLS}, design_id VARCHAR, mesh_id VARCHAR, run_id VARCHAR, status VARCHAR,
    failure_stage VARCHAR, failure_reason VARCHAR, cad_time_s DOUBLE, mesh_time_s DOUBLE,
    solve_time_s DOUBLE, total_time_s DOUBLE, worker VARCHAR, record JSON);
CREATE SEQUENCE IF NOT EXISTS tool_call_seq;
CREATE TABLE IF NOT EXISTS tool_calls (seq BIGINT DEFAULT nextval('tool_call_seq'),
    time TIMESTAMP, tool VARCHAR, arguments JSON, duration_s DOUBLE, status VARCHAR,
    error VARCHAR, pid INTEGER, git_commit VARCHAR);
"""


def git_commit(repo: Path = REPO) -> str | None:
    """Short hash of HEAD (``+dirty`` appended if tracked files changed), or None."""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{head}+dirty" if dirty else head


def default_db_path(root: str | Path) -> Path:
    """DuckDB file: ``$NVH_DUCKDB_PATH``, ``runs/nvh.duckdb`` or ``<root>/nvh.duckdb``.

    The default workspace (``<repo>/runs/mcp``) keeps its database one level up,
    at ``<repo>/runs/nvh.duckdb``; any other root keeps it inside the root.
    """
    env = os.environ.get(DB_ENV_VAR)
    if env:
        return Path(env)
    root = Path(root).resolve()
    repo_default = (REPO / "runs" / "mcp").resolve()
    return root.parent / DB_NAME if root == repo_default else root / DB_NAME


def _ts(value: str | None) -> datetime | None:
    """ISO 8601 string -> naive UTC datetime (DuckDB TIMESTAMP)."""
    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=None)


def _num(value: Any) -> float | None:  # noqa: ANN401 - any JSON value
    """Float or None (bools and non-numbers become None)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _params(record: dict[str, Any]) -> list[float | None]:
    """Parameter values in PARAM_RANGES order."""
    params = record.get("params") or {}
    return [_num(params.get(name)) for name in PARAM_RANGES]


def _padded(values: list[Any] | None, n: int = N_MODE_COLUMNS) -> list[Any]:
    """First ``n`` values, padded with None."""
    values = list(values or [])[:n]
    return values + [None] * (n - len(values))


class DuckDbRegistry(Registry):
    """Registry stored in a DuckDB file with typed analysis tables."""

    def __init__(self, root: str | Path, db_path: str | Path | None = None) -> None:
        """Open (and create if needed) the database of a workspace.

        Args:
            root: Workspace root (artifact folders live there).
            db_path: DuckDB file (default :func:`default_db_path`).

        """
        self.root = Path(root)
        self.db_path = Path(db_path) if db_path else default_db_path(self.root)
        self._lock_path = self.db_path.with_name(self.db_path.name + ".lock")
        self._commit = git_commit()
        with self._connect() as con:
            con.execute(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Short-lived connection under the cross-process lock."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(self._lock_path, LOCK_TIMEOUT_S):
            con = duckdb.connect(str(self.db_path))
            try:
                yield con
            finally:
                con.close()

    # ---------------------------------------------------------------- interface

    def register(self, kind: Kind, artifact_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """See :meth:`Registry.register`."""
        _check_kind(kind)
        table = TABLES[kind]
        with self._connect() as con:
            row = con.execute(f"SELECT record FROM {table} WHERE id = ?", [artifact_id]).fetchone()
            old = json.loads(row[0]) if row else {}
            now = _now()
            new = {**old, **record, "id": artifact_id, "kind": kind}
            new["created"] = old.get("created", now)
            new["updated"] = now
            new = json.loads(json.dumps(new, default=str))  # same types as after a JSON round trip
            con.execute("BEGIN TRANSACTION")
            con.execute(f"DELETE FROM {table} WHERE id = ?", [artifact_id])
            self._insert(con, kind, new)
            con.execute("COMMIT")
        return new

    def get(self, kind: Kind, artifact_id: str) -> dict[str, Any]:
        """See :meth:`Registry.get`."""
        _check_kind(kind)
        table = TABLES[kind]
        with self._connect() as con:
            row = con.execute(f"SELECT record FROM {table} WHERE id = ?", [artifact_id]).fetchone()
            if row is None:
                recent = con.execute(
                    f"SELECT id FROM {table} ORDER BY updated DESC LIMIT 5"
                ).fetchall()
        if row is None:
            ids = [r[0] for r in recent]
            hint = f"recent {kind} ids: {ids}" if ids else f"no {kind} registered yet"
            raise ArtifactNotFoundError(f"unknown {kind} id {artifact_id!r}; {hint}")
        return json.loads(row[0])

    def list(self, kind: Kind, limit: int | None = None) -> list[dict[str, Any]]:
        """See :meth:`Registry.list`."""
        _check_kind(kind)
        sql = f"SELECT record FROM {TABLES[kind]} ORDER BY updated DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        with self._connect() as con:
            return [json.loads(r[0]) for r in con.execute(sql).fetchall()]

    def log_call(
        self,
        tool: str,
        arguments: dict[str, Any],
        duration_s: float,
        status: str,
        error: str | None = None,
    ) -> None:
        """See :meth:`Registry.log_call`."""
        with self._connect() as con:
            con.execute(
                "INSERT INTO tool_calls (time, tool, arguments, duration_s, status, error, pid, "
                "git_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    _ts(_now()),
                    tool,
                    json.dumps(arguments, default=str),
                    round(duration_s, 3),
                    status,
                    error,
                    os.getpid(),
                    self._commit,
                ],
            )

    def calls(self, limit: int | None = None) -> list[dict[str, Any]]:
        """See :meth:`Registry.calls`."""
        sql = (
            "SELECT time, tool, arguments, duration_s, status, error, pid FROM tool_calls "
            "ORDER BY seq"
        )
        with self._connect() as con:
            rows = con.execute(sql).fetchall()
        out = [
            {
                "time": t.isoformat(timespec="seconds") + "+00:00",
                "tool": tool,
                "arguments": json.loads(args),
                "duration_s": dur,
                "status": status,
                "error": err,
                "pid": pid,
            }
            for t, tool, args, dur, status, err, pid in rows
        ]
        return out[-limit:] if limit is not None else out

    # ---------------------------------------------------------------- analysis

    def query(self, sql: str, params: list[Any] | None = None) -> Any:  # noqa: ANN401 - DataFrame
        """Run a read query and return a pandas DataFrame."""
        with self._connect() as con:
            return con.execute(sql, params or []).df()

    def _stage_times(
        self, con: duckdb.DuckDBPyConnection, record: dict[str, Any]
    ) -> tuple[float | None, float | None]:
        """CAD and mesh times of a run's design and mesh (s), if registered."""
        cad = con.execute(
            "SELECT cad_time_s FROM designs WHERE id = ?", [record.get("design_id")]
        ).fetchone()
        mesh = con.execute(
            "SELECT mesh_time_s FROM meshes WHERE id = ?", [record.get("mesh_id")]
        ).fetchone()
        return (cad[0] if cad else None), (mesh[0] if mesh else None)

    def _insert(self, con: duckdb.DuckDBPyConnection, kind: str, rec: dict[str, Any]) -> None:
        """Insert one record into its typed table (and run_modes for runs)."""
        common = [rec["id"], self._commit, _ts(rec["created"]), _ts(rec["updated"])]
        blob = json.dumps(rec)
        if kind == "design":
            cog = _padded(rec.get("cog_mm"), 3)
            values = [
                *common,
                rec.get("name"),
                *_params(rec),
                _num(rec.get("mass_kg")),
                _num(rec.get("volume_mm3")),
                *(_num(c) for c in cog),
                rec.get("n_bolt_hole_faces"),
                _num(rec.get("build_time_s")),
                rec.get("step_path"),
                blob,
            ]
        elif kind == "mesh":
            q = rec.get("quality") or {}
            values = [
                *common,
                rec.get("design_id"),
                _num(rec.get("element_size_mm")),
                rec.get("passed"),
                rec.get("n_elements"),
                rec.get("n_nodes"),
                rec.get("n_fixed_nodes"),
                *(
                    _num(q.get(k))
                    for k in (
                        "min_scaled_jacobian",
                        "mean_scaled_jacobian",
                        "min_gamma",
                        "max_edge_ratio",
                        "pct_poor",
                        "mesh_volume_mm3",
                    )
                ),
                _num(rec.get("mesh_time_s")),
                "; ".join(rec.get("problems") or []) or None,
                rec.get("suggestion"),
                rec.get("deck_path"),
                blob,
            ]
        elif kind == "run":
            values = self._run_values(con, rec, common, blob)
        elif kind == "doe_point":
            t = rec.get("time_s") or {}
            values = [
                *common,
                rec.get("set_name"),
                rec.get("point_index"),
                *_params(rec),
                rec.get("design_id"),
                rec.get("mesh_id"),
                rec.get("run_id"),
                rec.get("status"),
                rec.get("failure_stage"),
                rec.get("failure_reason"),
                *(_num(t.get(k)) for k in ("cad", "mesh", "solve", "total")),
                rec.get("worker"),
                blob,
            ]
        else:
            values = [*common, blob]
        marks = ", ".join("?" * len(values))
        con.execute(f"INSERT INTO {TABLES[kind]} VALUES ({marks})", values)

    def _run_values(
        self,
        con: duckdb.DuckDBPyConnection,
        rec: dict[str, Any],
        common: list[Any],
        blob: str,
    ) -> list[Any]:
        """Typed columns of a run; also rewrites its run_modes rows."""
        freqs = [_num(f) for f in rec.get("frequencies_hz") or []]
        labels = list(rec.get("mode_labels") or [])
        eff = [list(e) for e in rec.get("eff_mass_pct") or []]
        members = list(rec.get("flexing_member") or [])
        cad_s, mesh_s = self._stage_times(con, rec)
        solve_s = _num(rec.get("wall_time_s"))
        post_s = _num(rec.get("post_time_s"))
        parts = [cad_s, mesh_s, solve_s, post_s]
        total = sum(parts) if all(p is not None for p in parts) else None
        con.execute("DELETE FROM run_modes WHERE run_id = ?", [rec["id"]])
        for i, f in enumerate(freqs):
            label = labels[i] if i < len(labels) else None
            e = eff[i] if i < len(eff) else [None, None, None]
            con.execute(
                "INSERT INTO run_modes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    rec["id"],
                    i + 1,
                    label,
                    label.rsplit("_", 1)[0] if label else None,
                    members[i] if i < len(members) else None,
                    f,
                    *(_num(v) for v in e),
                ],
            )
        status = rec.get("status") or ("ok" if freqs else None)
        return [
            *common,
            rec.get("mesh_id"),
            rec.get("design_id"),
            status,
            rec.get("failure_stage"),
            rec.get("failure_reason"),
            rec.get("n_modes"),
            rec.get("n_nodes"),
            _num(rec.get("element_size_mm")),
            _num(rec.get("mass_kg")),
            *_padded(freqs),
            *_padded(labels),
            *([_num(e[k]) for e in eff] if eff else None for k in range(3)),
            cad_s,
            mesh_s,
            solve_s,
            post_s,
            total,
            rec.get("threads"),
            rec.get("run_dir"),
            blob,
        ]


def migrate_json(root: str | Path, db_path: str | Path | None = None) -> dict[str, int]:
    """Copy a JSON registry (``<root>/registry``) into the DuckDB backend.

    Records keep their ids, fields and ``created`` / ``updated`` stamps; audit
    entries keep their order and timestamps. Already present ids are merged
    (the migration can be repeated); audit entries are only copied into an
    empty ``tool_calls`` table.

    Args:
        root: Workspace root of the JSON registry.
        db_path: Target DuckDB file (default :func:`default_db_path`).

    Returns:
        Number of migrated rows per kind and ``tool_calls``.

    """
    from nvh_agent.registry import JsonRegistry

    src = JsonRegistry(root)
    dst = DuckDbRegistry(root, db_path)
    counts: dict[str, int] = {}
    data = src._read()
    with dst._connect() as con:
        # designs and meshes first: run rows look up their cad / mesh times
        for kind in ("design", "mesh", "run", "report"):
            rows = sorted(data.get(kind, {}).values(), key=lambda r: r.get("updated", ""))
            for rec in rows:
                rec = {**rec, "kind": kind}
                con.execute(f"DELETE FROM {TABLES[kind]} WHERE id = ?", [rec["id"]])
                dst._insert(con, kind, rec)
            counts[kind] = len(rows)
        n_calls = con.execute("SELECT count(*) FROM tool_calls").fetchone()[0]
        calls = src.calls() if n_calls == 0 else []
        for c in calls:
            con.execute(
                "INSERT INTO tool_calls (time, tool, arguments, duration_s, status, error, pid, "
                "git_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    _ts(c.get("time")),
                    c.get("tool"),
                    json.dumps(c.get("arguments"), default=str),
                    c.get("duration_s"),
                    c.get("status"),
                    c.get("error"),
                    c.get("pid"),
                    None,
                ],
            )
        counts["tool_calls"] = len(calls)
    return counts


__all__ = [
    "KINDS",
    "TABLES",
    "DuckDbRegistry",
    "default_db_path",
    "default_root",
    "git_commit",
    "migrate_json",
]
