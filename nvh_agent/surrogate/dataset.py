"""Training / hold-out data of the surrogates, read from the DOE run store.

Source: the DuckDB file of the campaign (``runs/nvh.duckdb``, read under its
lock through :class:`~nvh_agent.data.duckdb_registry.DuckDbRegistry`) or a
directory of Parquet exports (``data/exports``, same tables).

One row per finished DOE point (``doe_points.status = 'ok'``) with the 12
parameters and the outputs (:data:`INDEX_OUTPUTS`, label outputs, ``mass``):

- ``f1`` .. ``f6``: frequencies by index (sorted spectrum), Hz;
- by label: the frequency of the first mode with that label (e.g.
  ``lateral_2``), Hz; ``web_mode`` is the first mode whose flexing member is
  the web. Missing (NaN) where the label is not among the 10 computed modes;
- ``mass``: CAD part mass, kg.

Hold-out protection: the **test** set is only returned by
:func:`load_holdout`. :func:`load_training` refuses to load it and checks
that none of its run or design ids is in the training data.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nvh_agent.surrogate.features import PARAM_NAMES

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO / "runs" / "nvh.duckdb"
EXPORTS = REPO / "data" / "exports"

#: DOE sets used for training (``al`` = active-learning runs).
TRAIN_SETS: tuple[str, ...] = ("train", "al")
#: Sets that must never be trained on.
HOLDOUT_SETS: tuple[str, ...] = ("test",)
INDEX_OUTPUTS: tuple[str, ...] = tuple(f"f{i}" for i in range(1, 7))
WEB_MODE = "web_mode"
MASS = "mass"
#: Labels are predicted only if present in at least this share of training designs.
MIN_LABEL_PRESENCE = 0.95
TABLES = ("doe_points", "runs", "run_modes", "designs")


class HoldoutLeakError(RuntimeError):
    """Hold-out data was about to enter training or model selection."""


def default_source() -> Path:
    """The DuckDB run store if present, else the committed Parquet exports."""
    return DEFAULT_DB if DEFAULT_DB.is_file() else EXPORTS


def query(sql: str, source: str | Path | None = None) -> pd.DataFrame:
    """Run a read query against the run store.

    Args:
        sql: SQL over the tables ``doe_points``, ``runs``, ``run_modes``, ``designs``.
        source: ``.duckdb`` file or Parquet export directory (default
            :func:`default_source`).

    Returns:
        The result as a DataFrame.

    """
    src = Path(source) if source is not None else default_source()
    if src.is_dir():
        import duckdb

        con = duckdb.connect()
        try:
            for t in TABLES:
                f = src / f"{t}.parquet"
                con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{f.as_posix()}')")
            return con.execute(sql).df()
        finally:
            con.close()
    from nvh_agent.data.duckdb_registry import DuckDbRegistry

    return DuckDbRegistry(src.parent, db_path=src).query(sql)


def _points(sets: Sequence[str], source: str | Path | None) -> pd.DataFrame:
    """Finished DOE points of the given sets with parameters, ids, f1..f6 and mass."""
    names = ", ".join(f"'{s}'" for s in sets)
    params = ", ".join(f"dp.{p}" for p in PARAM_NAMES)
    freqs = ", ".join(f"r.{f}" for f in INDEX_OUTPUTS)
    df = query(
        f"""
        SELECT dp.id AS point_id, dp.set_name, dp.point_index, dp.run_id, dp.design_id,
               {params}, {freqs}, d.mass_kg AS {MASS}
        FROM doe_points dp
        JOIN runs r ON r.id = dp.run_id
        JOIN designs d ON d.id = dp.design_id
        WHERE dp.status = 'ok' AND dp.set_name IN ({names})
        ORDER BY dp.set_name, dp.point_index
        """,
        source,
    )
    for k in ("rib_count", "hole_count"):
        df[k] = df[k].round().astype(int)
    return df.reset_index(drop=True)


def _modes(run_ids: Sequence[str], source: str | Path | None) -> pd.DataFrame:
    """run_modes rows of the given runs."""
    if not len(run_ids):
        return pd.DataFrame(columns=["run_id", "mode_index", "label", "flexing_member", "freq_hz"])
    ids = ", ".join(f"'{r}'" for r in run_ids)
    return query(
        "SELECT run_id, mode_index, label, flexing_member, freq_hz FROM run_modes "
        f"WHERE run_id IN ({ids}) ORDER BY run_id, mode_index",
        source,
    )


def label_presence(modes: pd.DataFrame, run_ids: Sequence[str]) -> dict[str, float]:
    """Share of runs (0..1) in which each mode label (and ``web_mode``) occurs.

    Args:
        modes: run_modes rows (run_id, label, flexing_member, ...).
        run_ids: The runs to count over.

    Returns:
        Label -> presence, sorted by decreasing presence.

    """
    n = len(set(run_ids))
    if n == 0:
        return {}
    m = modes[modes["run_id"].isin(run_ids)]
    counts = m.groupby("label")["run_id"].nunique().to_dict()
    counts[WEB_MODE] = m.loc[m["flexing_member"] == "web", "run_id"].nunique()
    return dict(sorted(((k, v / n) for k, v in counts.items()), key=lambda kv: (-kv[1], kv[0])))


def add_label_outputs(df: pd.DataFrame, modes: pd.DataFrame, labels: Sequence[str]) -> pd.DataFrame:
    """Add one column per label: frequency of its first occurrence (Hz, NaN if absent)."""
    out = df.copy()
    first = modes.sort_values("mode_index").drop_duplicates(["run_id", "label"])
    web = modes[modes["flexing_member"] == "web"].sort_values("mode_index")
    web = web.drop_duplicates("run_id").set_index("run_id")["freq_hz"]
    for lab in labels:
        if lab == WEB_MODE:
            out[lab] = out["run_id"].map(web)
        else:
            col = first[first["label"] == lab].set_index("run_id")["freq_hz"]
            out[lab] = out["run_id"].map(col)
    return out


def select_labels(
    presence: dict[str, float], min_presence: float = MIN_LABEL_PRESENCE
) -> list[str]:
    """Labels predicted by the surrogate: presence >= ``min_presence``, web_mode last."""
    labs = [k for k, v in presence.items() if v >= min_presence and k != WEB_MODE]
    if presence.get(WEB_MODE, 0.0) >= min_presence:
        labs.append(WEB_MODE)
    return labs


def holdout_ids(source: str | Path | None = None) -> dict[str, set[str]]:
    """Point, run and design ids of every hold-out set (also failed points)."""
    names = ", ".join(f"'{s}'" for s in HOLDOUT_SETS)
    df = query(f"SELECT id, run_id, design_id FROM doe_points WHERE set_name IN ({names})", source)
    return {k: set(df[c].dropna()) for k, c in (("point", "id"), ("run", "run_id"),
                                                  ("design", "design_id"))}  # fmt: skip


def assert_no_holdout(df: pd.DataFrame, source: str | Path | None = None) -> None:
    """Raise :class:`HoldoutLeakError` if any hold-out point, run or design is in ``df``."""
    ids = holdout_ids(source)
    leaks = {
        "point": set(df["point_id"]) & ids["point"],
        "run": set(df["run_id"]) & ids["run"],
        "design": set(df["design_id"]) & ids["design"],
    }
    if any(leaks.values()):
        raise HoldoutLeakError(f"hold-out data in the training frame: {leaks}")


def load_training(
    source: str | Path | None = None,
    sets: Sequence[str] = TRAIN_SETS,
    labels: Sequence[str] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Training frame (parameters + outputs) of the training sets.

    Args:
        source: Run store (default :func:`default_source`).
        sets: DOE sets to load; hold-out sets are refused.
        labels: Label outputs; default: every label present in at least
            :data:`MIN_LABEL_PRESENCE` of the loaded designs (and ``web_mode``).

    Returns:
        ``(frame, info)``; ``info`` holds ``label_presence``, ``labels``,
        ``n_per_set`` and ``data_hash``.

    Raises:
        HoldoutLeakError: If a hold-out set is requested or hold-out ids appear.

    """
    bad = sorted(set(sets) & set(HOLDOUT_SETS))
    if bad:
        raise HoldoutLeakError(f"refusing to train on hold-out set(s) {bad}")
    df = _points(sets, source)
    assert_no_holdout(df, source)
    modes = _modes(list(df["run_id"]), source)
    presence = label_presence(modes, list(df[df["set_name"] == "train"]["run_id"]))
    labs = list(labels) if labels is not None else select_labels(presence)
    df = add_label_outputs(df, modes, labs)
    info = {
        "label_presence": {k: round(v, 4) for k, v in presence.items()},
        "labels": labs,
        "n_per_set": df["set_name"].value_counts().sort_index().to_dict(),
        "data_hash": data_hash(df, output_names(labs)),
    }
    return df, info


def load_holdout(labels: Sequence[str], source: str | Path | None = None) -> pd.DataFrame:
    """The hold-out frame, for the final test only (never for selection or tuning)."""
    df = _points(HOLDOUT_SETS, source)
    return add_label_outputs(df, _modes(list(df["run_id"]), source), labels)


def load_set(
    set_name: str, labels: Sequence[str], source: str | Path | None = None
) -> pd.DataFrame:
    """Frame of one non-hold-out set (e.g. the FE-verified Pareto points)."""
    if set_name in HOLDOUT_SETS:
        raise HoldoutLeakError("use load_holdout for the hold-out set")
    df = _points([set_name], source)
    return add_label_outputs(df, _modes(list(df["run_id"]), source), labels)


def output_names(labels: Sequence[str]) -> list[str]:
    """All outputs in model order: f1..f6, the labels, mass."""
    return [*INDEX_OUTPUTS, *labels, MASS]


def output_unit(name: str) -> str:
    """Unit of an output (Hz or kg)."""
    return "kg" if name == MASS else "Hz"


def data_hash(df: pd.DataFrame, outputs: Sequence[str]) -> str:
    """SHA-256 over run ids, parameters and outputs of a training frame (16 hex)."""
    cols = ["run_id", *PARAM_NAMES, *outputs]
    rows = df[cols].sort_values("run_id").to_numpy().tolist()
    blob = json.dumps(
        [
            [round(v, 9) if isinstance(v, float) and np.isfinite(v) else str(v) for v in r]
            for r in rows
        ]
    ).encode()
    return hashlib.sha256(blob).hexdigest()[:16]
