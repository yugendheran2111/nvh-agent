"""Feature pipeline of the surrogates: bracket parameters -> scaled feature vector.

Features (order :data:`FEATURES`), every one scaled to [0, 1]:

- the 12 :class:`~nvh_agent.cad.params.BracketParams` parameters, scaled
  over their DOE ranges (:data:`nvh_agent.data.doe.DOE_RANGES`), with
  ``rib_count`` (0..6) and ``hole_count`` (2..4) as numeric features. The
  strictly positive continuous parameters (:data:`LOG_PARAMS`) are scaled on
  a log axis, ``(ln v - ln lo) / (ln hi - ln lo)``: frequencies and mass
  follow power laws in them (step-7 log-log fits, R^2 0.75-0.96), and in
  5-fold CV this lowered the GP error of every output checked (f1 MAPE 4.60
  -> 4.34 %, mass 1.27 -> 1.03 %);
- ``flange_width`` is zero-inflated: 0 means "no lip", otherwise 8..30 mm.
  It stays a numeric feature over [0, 30] mm and gets a ``lip_present``
  indicator (0 / 1) so the models can separate "no lip" from "short lip".

Values outside the DOE ranges are scaled linearly (they fall outside
[0, 1]); :func:`range_warnings` names them.

The feature schema (:func:`feature_schema`) records the parameter names of
the current CAD model, the feature list and the scaling ranges. A saved
model stores it and :mod:`nvh_agent.surrogate.store` refuses to load a model
whose schema differs from the current one (e.g. after a parameter split).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import fields
from typing import Any

import numpy as np

from nvh_agent.cad.params import BracketParams
from nvh_agent.data.doe import DISCRETE, DOE_RANGES, LIP_THRESHOLD

FEATURE_SCHEMA_VERSION = "features-v1"

#: Parameters scaled on a log axis (all strictly positive in the DOE ranges).
LOG_PARAMS: frozenset[str] = frozenset(
    {
        "base_length",
        "base_width",
        "web_height",
        "base_thickness",
        "web_thickness",
        "rib_thickness",
        "rib_height_ratio",
        "hole_diameter",
        "fillet_radius",
    }
)

#: Scaling range of every parameter feature (DOE range; discrete: first..last level).
SCALE: dict[str, tuple[float, float]] = {
    **DOE_RANGES,
    **{k: (float(v[0]), float(v[-1])) for k, v in DISCRETE.items()},
}
#: Parameter names of the CAD model, in dataclass order.
PARAM_NAMES: tuple[str, ...] = tuple(f.name for f in fields(BracketParams))
#: Feature names, in column order.
FEATURES: tuple[str, ...] = (*PARAM_NAMES, "lip_present")


def feature_schema() -> dict[str, Any]:
    """The current feature schema (JSON-ready).

    Returns:
        ``version``, ``params`` (CAD parameter names), ``features`` (names in
        column order), ``scale`` (name -> [lo, hi]), ``lip_threshold_mm``.

    """
    return {
        "version": FEATURE_SCHEMA_VERSION,
        "params": list(PARAM_NAMES),
        "features": list(FEATURES),
        "scale": {k: list(SCALE[k]) for k in PARAM_NAMES},
        "log_scaled": sorted(LOG_PARAMS),
        "lip_threshold_mm": LIP_THRESHOLD,
    }


def schema_hash(schema: Mapping[str, Any]) -> str:
    """Short SHA-256 of a feature schema (canonical JSON)."""
    blob = json.dumps(schema, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def schema_differences(stored: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """Human-readable differences between two feature schemas (empty = equal)."""
    out = []
    for key in sorted(set(stored) | set(current)):
        a, b = stored.get(key), current.get(key)
        if a == b:
            continue
        if isinstance(a, list) and isinstance(b, list):
            gone, new = (
                sorted(set(map(str, a)) - set(map(str, b))),
                sorted(set(map(str, b)) - set(map(str, a))),
            )
            out.append(f"{key}: model has {gone or 'same'} not in current, current adds {new}")
        else:
            out.append(f"{key}: model {a!r} != current {b!r}")
    return out


def full_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """Fill missing parameters with the CAD defaults (no validation).

    Raises:
        KeyError: If ``params`` has a name that is not a bracket parameter.

    """
    unknown = sorted(set(params) - set(PARAM_NAMES))
    if unknown:
        raise KeyError(f"unknown parameter(s) {unknown}; valid: {list(PARAM_NAMES)}")
    return {**_defaults(), **params}


def _defaults() -> dict[str, Any]:
    """Default parameter values of the CAD model."""
    return {f.name: f.default for f in fields(BracketParams)}


def scale_value(name: str, value: float) -> float:
    """One parameter value (mm, count or ratio) -> its scaled feature value.

    On the log axis, values below half the range minimum (e.g. fillet_radius
    0) are clamped there; :func:`range_warnings` reports them as untrained.
    """
    lo, hi = SCALE[name]
    if name in LOG_PARAMS:
        value = max(value, 0.5 * lo)
        return (np.log(value) - np.log(lo)) / (np.log(hi) - np.log(lo))
    return (value - lo) / (hi - lo)


def encode(params: Sequence[Mapping[str, Any]] | Mapping[str, Any]) -> np.ndarray:
    """Parameter dict(s) -> feature matrix ``[n, len(FEATURES)]``, scaled to [0, 1].

    Args:
        params: One parameter dict or a sequence of them (lengths in mm);
            missing names take the CAD defaults.

    Returns:
        Float64 array, one row per design.

    """
    rows = [params] if isinstance(params, Mapping) else list(params)
    out = np.empty((len(rows), len(FEATURES)))
    for i, raw in enumerate(rows):
        p = full_params(raw)
        for j, name in enumerate(PARAM_NAMES):
            out[i, j] = scale_value(name, float(p[name]))
        out[i, -1] = 1.0 if float(p["flange_width"]) > 0 else 0.0
    return out


def encode_frame(df: Any) -> np.ndarray:  # noqa: ANN401 - pandas DataFrame
    """Feature matrix of a DataFrame with one column per parameter."""
    return encode(df[list(PARAM_NAMES)].to_dict("records"))


def range_warnings(params: Mapping[str, Any]) -> list[str]:
    """Parameters outside the training (DOE) ranges, as messages.

    A lip shorter than the DOE lip threshold (0 < flange_width < 8 mm) is
    also outside the training data.
    """
    p = full_params(params)
    out = []
    for name in PARAM_NAMES:
        lo, hi = SCALE[name]
        v = float(p[name])
        if not lo - 1e-9 <= v <= hi + 1e-9:
            out.append(f"{name}={v:g} outside the training range [{lo:g}, {hi:g}]")
    fw = float(p["flange_width"])
    if 0 < fw < LIP_THRESHOLD:
        out.append(f"flange_width={fw:g}: lips shorter than {LIP_THRESHOLD:g} mm were not trained")
    return out
