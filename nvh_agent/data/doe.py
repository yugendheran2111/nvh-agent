"""Design-of-experiments sampling over the bracket parameters.

Both sets (**train**, 300 points, and the hold-out **test** set, 60 points,
different seed) are built the same way (:func:`sample_set`):

1. **Candidates:** a Latin Hypercube (scipy ``qmc``) of about
   :data:`CANDIDATE_FACTOR` x n points over the 10 continuous parameters plus
   ``hole_count`` and ``rib_count`` (both binned from their LHS column, so
   every discrete level gets an equal share of candidates).
2. **Filter:** every candidate must pass :func:`doe_problems` (the CAD
   constraints of :class:`nvh_agent.cad.params.BracketParams` plus stricter
   DOE constraints for manufacturable geometry that meshes at 3 mm). If a
   rib stratum has fewer than :data:`MIN_STRATUM_FACTOR` x its quota of valid
   candidates, further LHS batches are added.
3. **Select:** greedy maximin in the normalised parameter space (every
   parameter scaled to [0, 1] over its DOE range): start from a seeded random
   valid candidate, then repeatedly add the candidate with the largest
   distance to its nearest selected point, considering only rib strata whose
   quota (n / 7, remainder to the lowest levels) is not yet full. This keeps
   ``rib_count`` exactly stratified and spreads the points.

``flange_width`` is sampled over [0, 30] mm and values below
:data:`LIP_THRESHOLD` become 0 (no lip). The filter statistics (candidates,
valid, filtered per reason) are part of the returned :class:`DoeSample`.
Lengths in mm.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.stats import qmc

from nvh_agent.cad.params import BracketParams, rib_x_available

#: DOE ranges (mm or ratio) of the continuous parameters: brackets around the default.
DOE_RANGES: dict[str, tuple[float, float]] = {
    "base_length": (50.0, 120.0),
    "base_width": (50.0, 120.0),
    "web_height": (45.0, 110.0),
    "base_thickness": (2.0, 8.0),
    "web_thickness": (2.0, 7.0),
    "rib_thickness": (2.0, 6.0),
    "rib_height_ratio": (0.3, 0.9),
    "flange_width": (0.0, 30.0),
    "hole_diameter": (6.0, 12.0),
    "fillet_radius": (1.0, 8.0),
}
#: Discrete parameters and their levels.
RIB_LEVELS = tuple(range(7))
HOLE_LEVELS = (2, 3, 4)
DISCRETE = {"hole_count": HOLE_LEVELS, "rib_count": RIB_LEVELS}
#: All sampled parameters, in the order of the normalised design matrix.
DOE_PARAMS = (*DOE_RANGES, *DISCRETE)
#: flange_width below this becomes 0 (no lip), mm.
LIP_THRESHOLD = 8.0
#: Production element size of the campaign, mm (step-4 convergence study).
ELEMENT_SIZE = 3.0
#: Smallest fillet that is modelled, mm.
MIN_FILLET = 1.0
#: Smallest base length between the web and the bolt-hole keep-out, mm.
MIN_RIB_FOOT = 10.0
#: LHS candidates per requested point.
CANDIDATE_FACTOR = 3
#: Valid candidates required per rib stratum, as a multiple of its quota.
MIN_STRATUM_FACTOR = 1.5

TRAIN_SEED = 20261204
TEST_SEED = 99173

CONSTRAINT_TEXT = (
    "CAD constraints of BracketParams (base_thickness and web_thickness <= dims / 3, "
    "lip > web_thickness, hole pitch >= 2 d, room between web and holes, "
    "rib_count x rib_thickness <= width / 2, fillet fits)",
    f"{MIN_FILLET} <= fillet_radius <= 2 x min(base_thickness, web_thickness)",
    "clear gap between neighbouring ribs (and rib to side edge) >= "
    f"max(2 x rib_thickness, 2 x element size = {2 * ELEMENT_SIZE} mm)",
    f"base length free between web and bolt-hole keep-out >= {MIN_RIB_FOOT} mm",
    "holes fully inside the flange: ligament from hole edge to side edge (half the hole "
    f"pitch minus the radius) >= max(hole_diameter / 2, {ELEMENT_SIZE} mm); the free-edge "
    "ligament is d by construction (centres at 1.5 d)",
    f"lip (if any) >= {LIP_THRESHOLD} mm and <= base_length / 2",
)


def doe_problems(params: dict[str, Any]) -> list[str]:
    """Geometric validity problems of one DOE point (empty list = valid).

    Args:
        params: Full parameter dict (lengths in mm).

    Returns:
        Reason keys with values, e.g. ``"rib_gap: 4.1 < 6.0"``.

    """
    try:
        p = BracketParams(**params)
    except ValueError as exc:
        return [f"cad: {exc}"]
    out = []
    t_min, r = min(p.base_thickness, p.web_thickness), p.fillet_radius
    if r != 0 and not MIN_FILLET <= r <= 2 * t_min:
        out.append(f"fillet_vs_wall: r={r:.2f} not in [{MIN_FILLET}, {2 * t_min:.2f}]")
    if p.rib_count > 0:
        gap = p.base_width / (p.rib_count + 1) - p.rib_thickness
        need = max(2 * p.rib_thickness, 2 * ELEMENT_SIZE)
        if gap < need:
            out.append(f"rib_gap: {gap:.2f} < {need:.2f}")
    foot = rib_x_available(p)
    if foot < MIN_RIB_FOOT:
        out.append(f"rib_foot: {foot:.2f} < {MIN_RIB_FOOT}")
    # hole centres sit 1.5 d from the free base edge (CAD model), so the
    # free-edge ligament is always d; check the ligament between holes and to
    # the side edges, which must also hold at least one element
    ligament = p.base_width / p.hole_count / 2 - p.hole_diameter / 2
    need = max(p.hole_diameter / 2, ELEMENT_SIZE)
    if ligament < need - 1e-9:
        out.append(f"holes_outside_flange: side ligament {ligament:.2f} < {need:.2f}")
    if p.flange_width != 0 and not LIP_THRESHOLD <= p.flange_width <= p.base_length / 2:
        out.append(f"lip_size: {p.flange_width:.2f}")
    return out


def reason_key(problem: str) -> str:
    """Reason category of a problem string (text before the first colon)."""
    return problem.split(":", 1)[0]


def normalize(params: dict[str, Any]) -> np.ndarray:
    """Parameter dict -> point in [0, 1]^d (order :data:`DOE_PARAMS`)."""
    out = [(params[k] - lo) / (hi - lo) for k, (lo, hi) in DOE_RANGES.items()]
    for k, levels in DISCRETE.items():
        out.append((params[k] - levels[0]) / (levels[-1] - levels[0]))
    return np.array(out, dtype=float)


@dataclass
class DoeSample:
    """A sampled set of valid, maximin-selected points.

    Attributes:
        name: ``train`` or ``test``.
        method: Sampling method description.
        seed: RNG seed.
        points: Selected parameter dicts, in selection order.
        n_candidates: LHS candidates generated.
        n_valid: Candidates passing every constraint.
        filtered: Invalid candidates per reason key (a candidate with several
            problems counts once per reason).
        min_distance: Smallest pairwise distance of the selected points in
            the normalised space.

    """

    name: str
    method: str
    seed: int
    points: list[dict[str, Any]]
    n_candidates: int = 0
    n_valid: int = 0
    filtered: dict[str, int] = field(default_factory=dict)
    min_distance: float = 0.0

    @property
    def rejection_rate(self) -> float:
        """Filtered / generated candidates (0..1)."""
        return 1 - self.n_valid / self.n_candidates if self.n_candidates else 0.0

    def summary(self) -> dict[str, Any]:
        """JSON-ready summary (no points)."""
        return {
            "name": self.name,
            "method": self.method,
            "seed": self.seed,
            "n_points": len(self.points),
            "n_candidates": self.n_candidates,
            "n_valid": self.n_valid,
            "rejection_rate": round(self.rejection_rate, 4),
            "filtered_by_reason": dict(sorted(self.filtered.items())),
            "min_normalized_distance": round(self.min_distance, 4),
            "rib_count_levels": dict(sorted(Counter(p["rib_count"] for p in self.points).items())),
        }


_CONT = list(DOE_RANGES)


def _decode(u: np.ndarray) -> dict[str, Any]:
    """Unit-cube row -> parameter dict (continuous scaled, discrete binned)."""
    params: dict[str, Any] = {}
    for k, name in enumerate(_CONT):
        lo, hi = DOE_RANGES[name]
        params[name] = round(float(lo + u[k] * (hi - lo)), 3)
    if params["flange_width"] < LIP_THRESHOLD:
        params["flange_width"] = 0.0
    for j, (name, levels) in enumerate(DISCRETE.items()):
        x = u[len(_CONT) + j]
        params[name] = int(levels[min(int(x * len(levels)), len(levels) - 1)])
    return params


def rib_quotas(n: int) -> dict[int, int]:
    """Points per rib_count level: n / 7, remainder to the lowest levels."""
    base, extra = divmod(n, len(RIB_LEVELS))
    return {lvl: base + (i < extra) for i, lvl in enumerate(RIB_LEVELS)}


def maximin_select(
    x: np.ndarray, strata: np.ndarray, quotas: dict[int, int], rng: np.random.Generator
) -> list[int]:
    """Greedy maximin selection with per-stratum quotas.

    Args:
        x: ``[m, d]`` normalised candidates.
        strata: ``[m]`` stratum (rib_count) of each candidate.
        quotas: Stratum -> number of points to select.
        rng: Generator for the random start point.

    Returns:
        Indices of the selected candidates, in selection order.

    Raises:
        ValueError: If a stratum has fewer candidates than its quota.

    """
    for s, q in quotas.items():
        if (strata == s).sum() < q:
            raise ValueError(f"stratum {s}: {(strata == s).sum()} candidates < quota {q}")
    left = dict(quotas)
    open_mask = np.array([left.get(int(s), 0) > 0 for s in strata])
    first = int(rng.choice(np.flatnonzero(open_mask)))
    chosen = [first]
    left[int(strata[first])] -= 1
    dist = np.linalg.norm(x - x[first], axis=1)
    dist[first] = -1.0
    total = sum(quotas.values())
    while len(chosen) < total:
        allowed = np.array([left.get(int(s), 0) > 0 for s in strata]) & (dist >= 0)
        k = int(np.flatnonzero(allowed)[np.argmax(dist[allowed])])
        chosen.append(k)
        left[int(strata[k])] -= 1
        dist = np.minimum(dist, np.linalg.norm(x - x[k], axis=1))
        dist[chosen] = -1.0
    return chosen


def sample_set(
    name: str, n: int, seed: int, factor: int = CANDIDATE_FACTOR, max_batches: int = 50
) -> DoeSample:
    """LHS candidates -> constraint filter -> stratified greedy maximin selection.

    Args:
        name: Set name (``train`` / ``test``).
        n: Number of points to select.
        seed: Seed of the LHS and the start point.
        factor: Candidates per point in each LHS batch.
        max_batches: Safety limit on candidate batches.

    Returns:
        The sample with filter statistics.

    Raises:
        RuntimeError: If ``max_batches`` batches leave a rib stratum short.

    """
    rng = np.random.default_rng(seed)
    quotas = rib_quotas(n)
    valid: list[dict[str, Any]] = []
    filtered: Counter[str] = Counter()
    n_cand = 0
    for _batch in range(max_batches):
        lhs = qmc.LatinHypercube(d=len(DOE_PARAMS), seed=rng)
        for u in lhs.random(factor * n):
            params = _decode(u)
            n_cand += 1
            problems = doe_problems(params)
            if problems:
                filtered.update({reason_key(p) for p in problems})
            else:
                valid.append(params)
        have = Counter(p["rib_count"] for p in valid)
        if all(have[s] >= MIN_STRATUM_FACTOR * q for s, q in quotas.items()):
            break
    else:
        raise RuntimeError(f"{name}: rib strata still short after {max_batches} batches")
    x = np.array([normalize(p) for p in valid])
    strata = np.array([p["rib_count"] for p in valid])
    idx = maximin_select(x, strata, quotas, rng)
    sel = x[idx]
    d = np.linalg.norm(sel[:, None, :] - sel[None, :, :], axis=2)
    np.fill_diagonal(d, np.inf)
    return DoeSample(
        name=name,
        method=f"lhs_{factor}x_candidates+constraint_filter+stratified_greedy_maximin",
        seed=seed,
        points=[valid[i] for i in idx],
        n_candidates=n_cand,
        n_valid=len(valid),
        filtered=dict(filtered),
        min_distance=float(d.min()),
    )


def sample_train(n: int = 300, seed: int = TRAIN_SEED) -> DoeSample:
    """Training set: :func:`sample_set` with the training seed."""
    return sample_set("train", n, seed)


def sample_test(n: int = 60, seed: int = TEST_SEED) -> DoeSample:
    """Hold-out set: :func:`sample_set` with an independent seed."""
    return sample_set("test", n, seed)


def default_position(params: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Where a design (default: the default bracket) sits in the DOE ranges.

    Args:
        params: Design to check (default: :class:`BracketParams` defaults).

    Returns:
        Parameter -> ``{"value", "range", "normalized", "on_bound"}``.

    """
    p = params or BracketParams().to_dict()
    ranges = {**DOE_RANGES, **{k: (v[0], v[-1]) for k, v in DISCRETE.items()}}
    out = {}
    for k, (lo, hi) in ranges.items():
        z = (p[k] - lo) / (hi - lo)
        out[k] = {
            "value": p[k],
            "range": [lo, hi],
            "normalized": round(z, 3),
            "on_bound": bool(z <= 0 or z >= 1),
        }
    return out


def point_id(set_name: str, index: int) -> str:
    """DOE point id, e.g. ``train-007``."""
    return f"{set_name}-{index:03d}"
