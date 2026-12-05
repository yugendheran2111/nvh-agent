"""Parquet export of the DuckDB registry tables (one file per table)."""

from __future__ import annotations

from pathlib import Path

import duckdb

EXPORT_TABLES = ("designs", "meshes", "runs", "run_modes", "doe_points", "reports", "tool_calls")


def export_parquet(
    db_path: str | Path, out_dir: str | Path, strip_root: str | Path | None = None
) -> dict[str, int]:
    """Write every registry table to ``<out_dir>/<table>.parquet``.

    Uses DuckDB's own ``COPY ... (FORMAT parquet)``, so list columns
    (effective mass per mode) and JSON records survive as Parquet lists and
    strings. The database is opened read-only.

    Args:
        db_path: DuckDB file written by
            :class:`nvh_agent.data.duckdb_registry.DuckDbRegistry`.
        out_dir: Target folder (created if missing).
        strip_root: If given, absolute paths under this folder are rewritten
            as relative paths in every exported file (see
            :func:`relativize_paths`), so the export carries no machine paths.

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
    if strip_root is not None:
        for table in counts:
            relativize_paths(out / f"{table}.parquet", strip_root)
    return counts


def _path_forms(root: str | Path) -> list[tuple[str, str]]:
    """Spellings of ``root`` (plain, JSON-escaped, forward slashes) and their replacements."""
    r = str(root).rstrip("\\/")
    esc = r.replace("\\", "\\\\")
    fwd = r.replace("\\", "/")
    return [(esc + "\\\\", ""), (esc, "."), (r + "\\", ""), (r, "."), (fwd + "/", ""), (fwd, ".")]


def relativize_paths(parquet_file: str | Path, root: str | Path) -> bool:
    """Rewrite absolute paths under ``root`` as relative paths in one Parquet file.

    Plain string columns and JSON columns (DuckDB writes JSON records as the
    Arrow ``json`` extension type, with escaped backslashes) are both handled.

    Args:
        parquet_file: File to rewrite in place.
        root: Folder whose absolute spelling is removed (e.g. the repository).

    Returns:
        True if the file was rewritten.

    """
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    forms = _path_forms(root)

    def fix(arr: pa.Array) -> pa.Array:
        for old, new in forms:
            arr = pc.replace_substring(arr, old, new)
        return arr

    def is_text(t: pa.DataType) -> bool:
        return pa.types.is_string(t) or pa.types.is_large_string(t)

    path = Path(parquet_file)
    tab = pq.read_table(path)
    cols, hit = [], False
    for name in tab.column_names:
        col = tab[name].combine_chunks()
        t = col.type
        if isinstance(t, pa.BaseExtensionType) and is_text(t.storage_type):
            new = fix(col.storage)
            if not new.equals(col.storage):
                hit, col = True, pa.ExtensionArray.from_storage(t, new)
        elif is_text(t):
            new = fix(col)
            if not new.equals(col):
                hit, col = True, new
        cols.append(col)
    if hit:
        pq.write_table(pa.Table.from_arrays(cols, schema=tab.schema), path)
    return hit
