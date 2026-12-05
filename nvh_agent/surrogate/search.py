"""Design search on the surrogate: candidates, target checks, Pareto fronts, suggestions.

- :data:`ENVELOPE_FIXED`: the packaging envelope of the benchmark. base_length,
  base_width, web_height and the bolt pattern (hole_count, hole_diameter)
  stay at the default bracket; base_thickness, web_thickness, rib_count,
  rib_thickness, rib_height_ratio, flange_width and fillet_radius are free.
- :func:`candidates`: dense Latin Hypercube over the free parameters within
  their DOE ranges, filtered by the DOE constraints
  (:func:`nvh_agent.data.doe.doe_problems`), so every candidate is a design
  the campaign could have built and meshed.
- :func:`check_targets`: evaluates targets on predictions, conservatively:
  lower limits against the lower 95 % bound, upper limits and mass against
  the upper bound, a band must not overlap any mode's 95 % interval.
- :func:`pareto_front`: non-dominated candidates for (min mass, max objective).
- :func:`suggest_designs`: lightest candidates meeting all targets with that
  safety margin, spread out in parameter space.

Units: Hz, kg, mm.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from nvh_agent.cad.params import BracketParams
from nvh_agent.data.doe import DISCRETE, DOE_RANGES, _decode, doe_problems
from nvh_agent.surrogate.dataset import INDEX_OUTPUTS, MASS
from nvh_agent.surrogate.features import PARAM_NAMES, encode
from nvh_agent.surrogate.surrogate import Prediction, Surrogate

DEFAULTS: dict[str, Any] = BracketParams().to_dict()
#: Packaging envelope of the benchmark: these stay at the default bracket.
ENVELOPE_FIXED: dict[str, Any] = {
    k: DEFAULTS[k]
    for k in ("base_length", "base_width", "web_height", "hole_count", "hole_diameter")
}
ENVELOPE_FREE: tuple[str, ...] = tuple(k for k in PARAM_NAMES if k not in ENVELOPE_FIXED)
#: Measured CAD mass of the default bracket, kg (step 4 / ref-000).
DEFAULT_MASS_KG = 0.42159
#: LHS samples behind the MCP tools (about 69 % pass the design rules in the envelope).
N_CANDIDATES = 10000
#: Cached (candidates, predictions) per model, fixed parameters, size and seed.
_PRED_CACHE: dict[tuple, tuple[list[dict[str, Any]], Prediction]] = {}
_PRED_CACHE_SIZE = 8
SEED = 20261205

TARGET_KEYS = (
    "f<n>_min_hz / f<n>_max_hz (n = 1..6, by index)",
    'f_min_hz / f_max_hz: {"mode": <1..6 or a predicted label>, "hz": x} or a list of them',
    "band_avoid_hz: [lo, hi] with optional up_to_mode (<= 6, default 6)",
    "mass_max_kg",
    "mass_increase_max_pct (vs the default bracket, 0.42159 kg, or baseline_mass_kg)",
)


class SearchInputError(ValueError):
    """Invalid targets or fixed parameters (message says what to change)."""


def check_fixed(fixed: Mapping[str, Any]) -> dict[str, Any]:
    """Validate fixed parameter names and numeric values.

    Raises:
        SearchInputError: Unknown name or non-numeric value.

    """
    out = {}
    for k, v in fixed.items():
        if k not in PARAM_NAMES:
            raise SearchInputError(f"unknown parameter {k!r}; valid: {list(PARAM_NAMES)}")
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise SearchInputError(f"{k} must be a number, got {v!r}")
        out[k] = int(v) if k in DISCRETE else float(v)
    return out


@functools.lru_cache(maxsize=16)
def _candidates_cached(fixed_json: str, n: int, seed: int) -> tuple[dict[str, Any], ...]:
    fixed = json.loads(fixed_json)
    rng = np.random.default_rng(seed)
    from scipy.stats import qmc

    u = qmc.LatinHypercube(d=len(DOE_RANGES) + len(DISCRETE), seed=rng).random(n)
    out = []
    for row in u:
        p = {**_decode(row), **fixed}
        if not doe_problems(p):
            out.append(p)
    return tuple(out)


def candidates(
    fixed: Mapping[str, Any] | None = None, n: int = N_CANDIDATES, seed: int = SEED
) -> list[dict[str, Any]]:
    """Valid candidate designs with ``fixed`` parameters held (cached per input).

    Args:
        fixed: Parameter -> value held constant; the rest is sampled over its
            DOE range (``rib_count`` / ``hole_count`` over their levels,
            ``flange_width`` 0 or 8-30 mm).
        n: LHS samples before the constraint filter.
        seed: LHS seed.

    Returns:
        Parameter dicts passing every DOE constraint.

    """
    key = json.dumps(check_fixed(fixed or {}), sort_keys=True)
    return list(_candidates_cached(key, n, seed))


def predicted_candidates(
    surrogate: Surrogate,
    fixed: Mapping[str, Any] | None = None,
    n: int = N_CANDIDATES,
    seed: int = SEED,
) -> tuple[list[dict[str, Any]], Prediction]:
    """Valid candidates and their predictions, cached per model and inputs.

    The GP predictive variances dominate the cost (about 1-2 s for 10k
    candidates), so repeated searches with the same fixed parameters are
    answered from the cache.
    """
    fixed_key = json.dumps(check_fixed(fixed or {}), sort_keys=True)
    key = (id(surrogate), surrogate.meta.get("name"), fixed_key, n, seed)
    if key not in _PRED_CACHE:
        cands = candidates(json.loads(fixed_key), n, seed)
        pred = surrogate.predict(cands) if cands else None
        if len(_PRED_CACHE) >= _PRED_CACHE_SIZE:
            _PRED_CACHE.pop(next(iter(_PRED_CACHE)))
        _PRED_CACHE[key] = (cands, pred)
    return _PRED_CACHE[key]


def _mode_column(pred: Prediction, mode: Any) -> str:  # noqa: ANN401 - int or label
    """Output column of a mode reference (1-based index up to 6, or a label)."""
    if isinstance(mode, bool):
        raise SearchInputError(f"mode must be 1..6 or a label, got {mode!r}")
    if isinstance(mode, int):
        if not 1 <= mode <= len(INDEX_OUTPUTS):
            raise SearchInputError(f"mode index {mode} not predicted; use 1..{len(INDEX_OUTPUTS)}")
        return f"f{mode}"
    if mode in pred.outputs and mode != MASS:
        return str(mode)
    labels = [o for o in pred.outputs if o not in INDEX_OUTPUTS and o != MASS]
    raise SearchInputError(f"mode {mode!r} is not predicted; predicted labels: {labels}")


def _criteria(
    targets: Mapping[str, Any], pred: Prediction, baseline_mass_kg: float
) -> list[tuple[str, str, np.ndarray, np.ndarray, float]]:
    """Targets -> list of (name, kind, conservative value, median, limit)."""
    out = []
    j = pred.col
    for key, val in targets.items():
        if key in ("up_to_mode",):
            continue
        if key.startswith("f") and key[1:].split("_")[0].isdigit():
            n = int(key[1:].split("_")[0])
            kind = key.split("_", 1)[1]
            if kind not in ("min_hz", "max_hz"):
                raise SearchInputError(f"unknown target {key!r}; supported: {TARGET_KEYS}")
            col = _mode_column(pred, n)
            val = {"mode": n, "hz": val}
            key = f"f_{kind}"
            items = [val]
        elif key in ("f_min_hz", "f_max_hz"):
            items = val if isinstance(val, list) else [val]
        elif key == "band_avoid_hz":
            lo, hi = sorted(float(x) for x in val)
            up = int(targets.get("up_to_mode", len(INDEX_OUTPUTS)))
            if not 1 <= up <= len(INDEX_OUTPUTS):
                raise SearchInputError(f"up_to_mode must be 1..{len(INDEX_OUTPUTS)}")
            for n in range(1, up + 1):
                c = j(f"f{n}")
                # distance of the 95 % interval to the band (> 0 = clear of it)
                cons = np.maximum(lo - pred.hi[:, c], pred.lo[:, c] - hi)
                med = np.maximum(lo - pred.median[:, c], pred.median[:, c] - hi)
                out.append((f"band_avoid f{n} [{lo:g}, {hi:g}] Hz", "clear", cons, med, 0.0))
            continue
        elif key == "mass_max_kg":
            c = j(MASS)
            out.append(("mass_max_kg", "max", pred.hi[:, c], pred.median[:, c], float(val)))
            continue
        elif key == "mass_increase_max_pct":
            c = j(MASS)
            limit = baseline_mass_kg * (1 + float(val) / 100)
            out.append((f"mass_increase <= {val} %", "max", pred.hi[:, c], pred.median[:, c],
                        limit))  # fmt: skip
            continue
        else:
            raise SearchInputError(f"unknown target {key!r}; supported: {TARGET_KEYS}")
        for item in items:
            if not isinstance(item, Mapping) or "mode" not in item or "hz" not in item:
                raise SearchInputError(f'{key} needs {{"mode": ..., "hz": x}}, got {item!r}')
            col = _mode_column(pred, item["mode"])
            c = j(col)
            if key == "f_min_hz":
                out.append((f"{col} >= {item['hz']} Hz", "min", pred.lo[:, c],
                            pred.median[:, c], float(item["hz"])))  # fmt: skip
            else:
                out.append((f"{col} <= {item['hz']} Hz", "max", pred.hi[:, c],
                            pred.median[:, c], float(item["hz"])))  # fmt: skip
    if not out:
        raise SearchInputError(f"no targets given; supported: {TARGET_KEYS}")
    return out


def check_targets(
    targets: Mapping[str, Any], pred: Prediction, baseline_mass_kg: float = DEFAULT_MASS_KG
) -> dict[str, Any]:
    """Evaluate targets on predictions for ``m`` designs.

    Args:
        targets: Target dict (keys :data:`TARGET_KEYS`).
        pred: Surrogate predictions.
        baseline_mass_kg: Mass for ``mass_increase_max_pct``, kg.

    Returns:
        ``names``; ``safe`` ``[m]`` (all met with the 95 % margin); ``median_ok``
        ``[m]`` (all met by the median prediction); ``margin`` ``[m, c]``
        relative conservative margins (> 0 = met with margin); ``worst`` ``[m]``
        smallest relative conservative margin.

    """
    crit = _criteria(targets, pred, baseline_mass_kg)
    cons_m, med_m = [], []
    for _name, kind, cons, med, limit in crit:
        if kind == "min":
            cons_m.append((cons - limit) / limit)
            med_m.append((med - limit) / limit)
        elif kind == "max":
            cons_m.append((limit - cons) / limit)
            med_m.append((limit - med) / limit)
        else:  # clear of a band: distance in Hz relative to 1 kHz scale of the band
            scale = 1000.0
            cons_m.append(cons / scale)
            med_m.append(med / scale)
    cm, mm = np.column_stack(cons_m), np.column_stack(med_m)
    return {
        "names": [c[0] for c in crit],
        "safe": (cm >= 0).all(axis=1),
        "median_ok": (mm >= 0).all(axis=1),
        "margin": cm,
        "worst": cm.min(axis=1),
    }


def non_dominated(cost: np.ndarray, gain: np.ndarray) -> np.ndarray:
    """Indices of the Pareto set for (min cost, max gain), sorted by cost."""
    order = np.lexsort((-gain, cost))
    keep, best = [], -np.inf
    for i in order:
        if gain[i] > best:
            keep.append(int(i))
            best = gain[i]
    return np.array(keep, dtype=int)


def _free_distance_matrix(points: Sequence[Mapping[str, Any]]) -> np.ndarray:
    """Scaled feature rows (for diversity between suggestions)."""
    return encode(points)


def _spread_pick(order: Sequence[int], feats: np.ndarray, n: int, min_dist: float) -> list[int]:
    """Walk ``order`` and keep points at least ``min_dist`` from those kept."""
    keep: list[int] = []
    for i in order:
        if all(np.linalg.norm(feats[i] - feats[k]) >= min_dist for k in keep):
            keep.append(int(i))
        if len(keep) == n:
            break
    return keep


def _design_row(
    p: Mapping[str, Any],
    pred: Prediction,
    i: int,
    outputs: Sequence[str],
    fixed: Mapping[str, Any] | None = None,
) -> dict:
    """Compact JSON row: parameters + selected predictions with intervals.

    Free lengths are rounded to 0.01 mm; fixed parameters keep their exact
    value, so a suggested design stays inside a fixed envelope with unrounded
    dimensions (e.g. a DOE design used as the start point).
    """
    row = pred.row(i)
    fixed = fixed or {}

    def val(k: str, v: Any) -> Any:  # noqa: ANN401
        if k in DISCRETE:
            return int(v)
        return float(fixed[k]) if k in fixed else round(float(v), 2)

    return {
        "params": {k: val(k, v) for k, v in p.items()},
        "predicted": {o: row[o] for o in outputs},
    }


def pareto_front(
    surrogate: Surrogate,
    objective: str = "f1",
    fixed: Mapping[str, Any] | None = None,
    n_points: int | None = 15,
    n_candidates: int = N_CANDIDATES,
    seed: int = SEED,
) -> dict[str, Any]:
    """Predicted Pareto front of mass (min) vs an output (max).

    Args:
        surrogate: Fitted surrogate.
        objective: Output to maximise (e.g. ``f1``, ``web_mode``, ``lateral_1``).
        fixed: Parameters held constant (default: the packaging envelope;
            ``{}`` = the whole DOE space).
        n_points: Thin the front to about this many points evenly spaced in
            mass (None = all non-dominated points).
        n_candidates: LHS candidates before filtering.
        seed: Candidate seed.

    Returns:
        ``objective``, ``fixed``, ``n_candidates_valid``, ``n_front`` (before
        thinning) and ``points`` sorted by mass: params, predicted objective
        and mass with 95 % intervals, ``mass_increase_pct`` vs the default.

    """
    if objective not in surrogate.outputs or objective == MASS:
        others = [o for o in surrogate.outputs if o != MASS]
        raise SearchInputError(f"objective {objective!r} not predicted; choose from {others}")
    fixed = ENVELOPE_FIXED if fixed is None else check_fixed(fixed)
    cands, pred = predicted_candidates(surrogate, fixed, n_candidates, seed)
    if not cands:
        raise SearchInputError(f"no valid design with fixed parameters {fixed}")
    m, f = pred.median[:, pred.col(MASS)], pred.median[:, pred.col(objective)]
    front = non_dominated(m, f)
    sel = front
    if n_points and len(front) > n_points:
        targets_m = np.linspace(m[front[0]], m[front[-1]], n_points)
        near = {int(front[np.argmin(np.abs(m[front] - t))]) for t in targets_m}
        sel = np.array(sorted(near, key=lambda i: m[i]), dtype=int)
    points = []
    for i in sel:
        row = _design_row(cands[i], pred, int(i), [objective, MASS], fixed)
        row["mass_increase_pct"] = round(100 * (m[i] / DEFAULT_MASS_KG - 1), 2)
        points.append(row)
    return {
        "objective": objective,
        "fixed": fixed,
        "n_candidates_valid": len(cands),
        "n_front": len(front),
        "points": points,
    }


def suggest_designs(
    surrogate: Surrogate,
    targets: Mapping[str, Any],
    fixed: Mapping[str, Any] | None = None,
    n: int = 5,
    baseline_mass_kg: float = DEFAULT_MASS_KG,
    n_candidates: int = N_CANDIDATES,
    seed: int = SEED,
    min_distance: float = 0.15,
) -> dict[str, Any]:
    """Lightest candidates predicted to meet every target with the 95 % margin.

    Args:
        surrogate: Fitted surrogate.
        targets: Target dict (:data:`TARGET_KEYS`).
        fixed: Parameters held constant (default none: the whole DOE space;
            pass :data:`ENVELOPE_FIXED` for the packaging envelope).
        n: Number of suggestions.
        baseline_mass_kg: Reference for ``mass_increase_max_pct``.
        n_candidates: LHS candidates before filtering.
        seed: Candidate seed.
        min_distance: Minimum distance between suggestions in scaled feature space.

    Returns:
        ``feasible`` (some candidate meets all targets with margin),
        ``n_candidates_valid``, ``n_safe``, ``n_median_ok``, ``criteria``, and
        ``designs`` (lightest first): params, predictions with 95 % intervals,
        ``worst_margin_pct``. If none meets the targets with margin, the
        designs are the closest ones (largest worst margin) and ``message``
        says so.

    """
    fixed = check_fixed(fixed or {})
    cands, pred = predicted_candidates(surrogate, fixed, n_candidates, seed)
    if not cands:
        raise SearchInputError(f"no valid design with fixed parameters {fixed}")
    res = check_targets(targets, pred, baseline_mass_kg)
    mass = pred.median[:, pred.col(MASS)]
    feats = _free_distance_matrix(cands)
    if res["safe"].any():
        idx = np.flatnonzero(res["safe"])
        order = idx[np.argsort(mass[idx])]
        message = "candidates meet every target with the 95 % margin; lightest first"
    else:
        order = np.argsort(-res["worst"])
        message = (
            "no candidate meets every target with the 95 % margin "
            f"({int(res['median_ok'].sum())} meet them by the median prediction); "
            "these are the closest. The targets may be infeasible with these fixed "
            "parameters: relax a target or free a parameter, and confirm with FE."
        )
    keep = _spread_pick(order, feats, n, min_distance)
    shown = [o for o in surrogate.outputs if o.startswith("f") and o[1:].isdigit()]
    shown += [o for o in surrogate.outputs if o not in shown]
    designs = []
    for i in keep:
        row = _design_row(cands[i], pred, i, shown, fixed)
        row["worst_margin_pct"] = round(100 * float(res["worst"][i]), 2)
        row["meets_with_margin"] = bool(res["safe"][i])
        row["mass_increase_pct"] = round(100 * (mass[i] / baseline_mass_kg - 1), 2)
        designs.append(row)
    return {
        "feasible": bool(res["safe"].any()),
        "message": message,
        "criteria": res["names"],
        "fixed": fixed,
        "n_candidates_valid": len(cands),
        "n_safe": int(res["safe"].sum()),
        "n_median_ok": int(res["median_ok"].sum()),
        "designs": designs,
    }
