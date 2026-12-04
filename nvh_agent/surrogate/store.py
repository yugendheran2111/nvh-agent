"""Versioned storage of surrogates under ``models/``.

Layout::

    models/<name>/model.joblib   the fitted Surrogate (joblib, compressed)
    models/<name>/meta.json      metadata, readable without unpickling
    models/current.json          {"name": "<name>"}: the model the MCP server serves

``meta.json`` holds the version name, creation time, git commit, training
data hash, number of training points per set, the feature schema and its
hash, the outputs with the chosen family each, CV metrics of every family,
GP length scales, hold-out metrics (once evaluated) and the active-learning
history.

:func:`load_surrogate` refuses a model whose feature schema differs from the
current CAD parameter model (:class:`SchemaMismatchError`, naming the
differences), e.g. a model trained before a parameter was split or added.
Override the directory with ``$NVH_MODELS_DIR``.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nvh_agent.surrogate.features import feature_schema, schema_differences, schema_hash
from nvh_agent.surrogate.surrogate import Surrogate

REPO = Path(__file__).resolve().parents[2]
MODELS_ENV_VAR = "NVH_MODELS_DIR"
MODEL_FILE = "model.joblib"
META_FILE = "meta.json"
CURRENT_FILE = "current.json"


class SchemaMismatchError(RuntimeError):
    """The model's feature schema does not match the current CAD parameter model."""


class ModelNotFoundError(FileNotFoundError):
    """No stored model with that name (or no current model)."""


def models_dir() -> Path:
    """``$NVH_MODELS_DIR`` or ``<repo>/models``."""
    env = os.environ.get(MODELS_ENV_VAR)
    return Path(env) if env else REPO / "models"


def save_surrogate(
    surrogate: Surrogate,
    name: str,
    root: Path | None = None,
    extra_meta: dict[str, Any] | None = None,
    make_current: bool = False,
) -> Path:
    """Write ``model.joblib`` and ``meta.json`` to ``<root>/<name>/``.

    Args:
        surrogate: Fitted surrogate (its ``meta`` is extended and saved).
        name: Version name, e.g. ``surrogate-v1``.
        root: Models directory (default :func:`models_dir`).
        extra_meta: Additional metadata (data hash, label presence, ...).
        make_current: Point ``current.json`` at this model.

    Returns:
        The model directory.

    """
    import joblib

    from nvh_agent.data.duckdb_registry import git_commit

    root = root or models_dir()
    out = root / name
    out.mkdir(parents=True, exist_ok=True)
    schema = feature_schema()
    surrogate.meta.update(extra_meta or {})
    surrogate.meta.update(
        {
            "name": name,
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
            "git_commit": git_commit(),
            "feature_schema": schema,
            "feature_schema_hash": schema_hash(schema),
        }
    )
    surrogate.meta.setdefault("holdout", None)
    joblib.dump(surrogate, out / MODEL_FILE, compress=3)
    write_meta(out, surrogate.meta)
    if make_current:
        set_current(name, root)
    return out


def write_meta(model_dir: Path, meta: dict[str, Any]) -> None:
    """Write ``meta.json`` (sorted keys off: keeps the logical order)."""
    (model_dir / META_FILE).write_text(json.dumps(meta, indent=1), encoding="utf-8")


def read_meta(name: str | None = None, root: Path | None = None) -> dict[str, Any]:
    """Metadata of a stored model (default: the current one), without unpickling."""
    root = root or models_dir()
    path = root / (name or current_name(root)) / META_FILE
    if not path.is_file():
        raise ModelNotFoundError(f"no model metadata at {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def current_name(root: Path | None = None) -> str:
    """Name of the current model (``current.json``)."""
    root = root or models_dir()
    path = root / CURRENT_FILE
    if not path.is_file():
        raise ModelNotFoundError(f"no current model: {path} missing")
    return json.loads(path.read_text())["name"]


def set_current(name: str, root: Path | None = None) -> None:
    """Make ``name`` the current model."""
    root = root or models_dir()
    (root / CURRENT_FILE).write_text(json.dumps({"name": name}) + "\n")


def check_schema(meta: dict[str, Any]) -> None:
    """Raise :class:`SchemaMismatchError` if ``meta`` was trained on another schema."""
    stored = meta.get("feature_schema")
    current = feature_schema()
    if stored != current:
        diffs = schema_differences(stored or {}, current)
        raise SchemaMismatchError(
            f"model {meta.get('name')!r} was trained on feature schema "
            f"{meta.get('feature_schema_hash')} but the current CAD parameter model gives "
            f"{schema_hash(current)}: {'; '.join(diffs)}. Retrain the surrogate "
            "(scripts/train_surrogate.py)."
        )


def load_surrogate(name: str | None = None, root: Path | None = None) -> Surrogate:
    """Load a stored surrogate after checking its feature schema.

    Args:
        name: Version name (default: the current model).
        root: Models directory (default :func:`models_dir`).

    Returns:
        The surrogate, with ``meta`` read from ``meta.json`` (so hold-out
        metrics added after saving are included).

    Raises:
        ModelNotFoundError: If the model does not exist.
        SchemaMismatchError: If the feature schema differs from the current one.

    """
    import joblib

    root = root or models_dir()
    name = name or current_name(root)
    meta = read_meta(name, root)
    check_schema(meta)
    surrogate = joblib.load(root / name / MODEL_FILE)
    surrogate.meta = meta
    return surrogate
