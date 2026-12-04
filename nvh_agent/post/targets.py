"""Evaluate NVH targets on a modal run: per-criterion pass/fail and margin.

Supported keys of the ``targets`` dict (frequencies in Hz, mass in kg / %):

``f<n>_min_hz``, ``f<n>_max_hz``
    Bound on mode n (1-based), e.g. ``{"f1_min_hz": 320}``.
``f_min_hz``, ``f_max_hz``
    ``{"mode": <int or label>, "hz": <limit>}`` or a list of those; a label
    such as ``"torsion_z_1"`` is looked up in the run's ``mode_labels``.
``band_avoid_hz``
    ``[lo, hi]``: no mode in the closed band, checked up to mode
    ``up_to_mode`` (default: all computed modes).
``mass_increase_max_pct``
    Mass increase vs ``baseline`` in %; needs a baseline run.
``mass_max_kg``
    Absolute part mass limit.

Limits are inclusive: a value exactly on a min / max limit passes (margin
0; floating-point rounding up to ``REL_TOL`` x limit counts as on the
limit). A mode exactly on a band edge is inside the band and fails. Margin is
positive when the criterion passes; ``margin_pct`` is relative to the limit
(band: to the nearer band edge). Masses use the ccx-integrated part mass
(t, reported as kg = t x 1000), falling back to the CAD mass.
"""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

from nvh_agent.solver.modal import RunResult

_MODE_KEY = re.compile(r"^f(\d+)_(min|max)_hz$")
REL_TOL = 1e-9  # values within this relative distance of a limit count as on it


@dataclass(frozen=True)
class CriterionResult:
    """Result of one target criterion.

    Attributes:
        name: Criterion name, e.g. ``"f1_min_hz"``.
        description: Human-readable statement of the criterion.
        status: ``"pass"``, ``"fail"`` or ``"error"`` (cannot be evaluated).
        value: Measured value (Hz, kg or %), None on error.
        limit: Limit in the same unit (band: ``[lo, hi]``).
        unit: Unit of value, limit and margin.
        margin: Distance to the limit, positive = passing side.
        margin_pct: Margin in % of the limit.
        message: Detail, e.g. the offending mode or the error.

    """

    name: str
    description: str
    status: str
    value: float | None
    limit: float | list[float]
    unit: str
    margin: float | None = None
    margin_pct: float | None = None
    message: str = ""

    @property
    def passed(self) -> bool:
        """True if the criterion passed."""
        return self.status == "pass"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict."""
        return asdict(self)


@dataclass(frozen=True)
class TargetEvaluation:
    """All criteria of one target set.

    Attributes:
        run_id: Evaluated run.
        baseline_run_id: Baseline run, if any.
        criteria: One result per criterion.

    """

    run_id: str
    baseline_run_id: str | None
    criteria: list[CriterionResult]

    @property
    def passed(self) -> bool:
        """True if every criterion passed (errors count as not passed)."""
        return all(c.passed for c in self.criteria)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict."""
        return {
            "run_id": self.run_id,
            "baseline_run_id": self.baseline_run_id,
            "passed": self.passed,
            "criteria": [c.to_dict() for c in self.criteria],
        }


def part_mass_kg(run: RunResult) -> float | None:
    """Part mass in kg (ccx-integrated, else CAD), None if unknown."""
    mass_t = run.mass_ccx_t if run.mass_ccx_t is not None else run.mass_expected_t
    return None if mass_t is None else 1000.0 * mass_t


def _bound(
    name: str, desc: str, value: float, limit: float, is_min: bool, unit: str, message: str = ""
) -> CriterionResult:
    """Min / max criterion with inclusive limit."""
    margin = value - limit if is_min else limit - value
    return CriterionResult(
        name=name,
        description=desc,
        status="pass" if margin >= -REL_TOL * abs(limit) else "fail",
        value=value,
        limit=limit,
        unit=unit,
        margin=margin,
        margin_pct=100.0 * margin / limit if limit else None,
        message=message,
    )


def _error(
    name: str, desc: str, limit: float | list[float], unit: str, message: str
) -> CriterionResult:
    """Criterion that cannot be evaluated."""
    return CriterionResult(
        name=name,
        description=desc,
        status="error",
        value=None,
        limit=limit,
        unit=unit,
        message=message,
    )


def _resolve_mode(run: RunResult, mode: int | str) -> tuple[int | None, str]:
    """Return (1-based mode number, text) for a mode index or label."""
    if isinstance(mode, int):
        ok = 1 <= mode <= len(run.frequencies)
        return (mode if ok else None), f"mode {mode}"
    for lab in run.mode_labels:
        if lab.get("label") == mode:
            return int(lab["mode"]), f"{mode} (mode {lab['mode']})"
    return None, str(mode)


def _frequency(
    run: RunResult, name: str, mode: int | str, limit: float, is_min: bool
) -> CriterionResult:
    """Frequency bound on one mode."""
    word = ">=" if is_min else "<="
    number, text = _resolve_mode(run, mode)
    desc = f"{text} {word} {limit:g} Hz"
    if number is None:
        why = "not computed" if isinstance(mode, int) else "label not found in mode_labels"
        return _error(name, desc, limit, "Hz", f"{text}: {why}")
    return _bound(name, desc, float(run.frequencies[number - 1]), float(limit), is_min, "Hz")


def _band(run: RunResult, band: Sequence[float], up_to: int | None) -> CriterionResult:
    """No mode inside the closed band [lo, hi]."""
    lo, hi = (float(v) for v in band)
    if not lo < hi:
        raise ValueError(f"band_avoid_hz needs lo < hi, got {band}")
    n = len(run.frequencies) if up_to is None else int(up_to)
    desc = f"no mode in [{lo:g}, {hi:g}] Hz up to mode {n}"
    if n > len(run.frequencies):
        return _error(
            "band_avoid_hz", desc, [lo, hi], "Hz", f"only {len(run.frequencies)} modes computed"
        )
    freqs = [float(f) for f in run.frequencies[:n]]
    # signed distance to the band: > 0 outside, <= 0 inside (0 on an edge)
    dist = [max(lo - f, f - hi) if (f < lo or f > hi) else -min(f - lo, hi - f) for f in freqs]
    k = min(range(n), key=lambda i: dist[i])
    inside = [i + 1 for i in range(n) if lo <= freqs[i] <= hi]
    edge = lo if abs(freqs[k] - lo) <= abs(freqs[k] - hi) else hi
    return CriterionResult(
        name="band_avoid_hz",
        description=desc,
        status="fail" if inside else "pass",
        value=freqs[k],
        limit=[lo, hi],
        unit="Hz",
        margin=dist[k],
        margin_pct=100.0 * dist[k] / edge,
        message=(f"modes inside: {inside}" if inside else f"closest: mode {k + 1}"),
    )


SUPPORTED_TARGETS = (
    "f<n>_min_hz",
    "f<n>_max_hz",
    "f_min_hz",
    "f_max_hz",
    "band_avoid_hz",
    "up_to_mode",
    "mass_increase_max_pct",
    "mass_max_kg",
)


def validate_targets(targets: dict[str, Any]) -> None:
    """Check target keys and value shapes without a run (cheap, before solving).

    Args:
        targets: Target dict, see the module docstring.

    Raises:
        ValueError: Naming the offending key and the supported keys.

    """
    if not isinstance(targets, dict):
        raise ValueError(f"targets must be a dict, got {type(targets).__name__}")
    for key, val in targets.items():
        where = f"target {key!r}"
        if _MODE_KEY.match(key) or key in ("mass_increase_max_pct", "mass_max_kg"):
            if isinstance(val, bool) or not isinstance(val, int | float):
                raise ValueError(f"{where} needs a number, got {val!r}")
            if _MODE_KEY.match(key) and int(_MODE_KEY.match(key).group(1)) < 1:
                raise ValueError(f"{where}: mode numbers start at 1")
        elif key in ("f_min_hz", "f_max_hz"):
            items = val if isinstance(val, list) else [val]
            for item in items:
                if not isinstance(item, dict) or not {"mode", "hz"} <= set(item):
                    raise ValueError(
                        f'{where} needs {{"mode": <int or label>, "hz": <number>}} '
                        f"or a list of those, got {item!r}"
                    )
        elif key == "band_avoid_hz":
            if not (isinstance(val, list | tuple) and len(val) == 2) or not val[0] < val[1]:
                raise ValueError(f"{where} needs [lo, hi] in Hz with lo < hi, got {val!r}")
        elif key == "up_to_mode":
            if "band_avoid_hz" not in targets:
                raise ValueError("up_to_mode is only valid together with band_avoid_hz")
            if not isinstance(val, int) or val < 1:
                raise ValueError(f"{where} needs a mode number >= 1, got {val!r}")
        else:
            raise ValueError(f"unknown target {key!r}; supported: {list(SUPPORTED_TARGETS)}")


def evaluate_targets(
    run: RunResult, targets: dict[str, Any], baseline: RunResult | None = None
) -> TargetEvaluation:
    """Evaluate a target set on a run.

    Args:
        run: Run to evaluate (labels needed only for label-based targets).
        targets: Target dict, see the module docstring.
        baseline: Reference run for relative targets.

    Returns:
        Per-criterion results in the order of ``targets``.

    Raises:
        ValueError: On an unknown key or a malformed value.

    """
    out: list[CriterionResult] = []
    for key, val in targets.items():
        m = _MODE_KEY.match(key)
        if m:
            out.append(_frequency(run, key, int(m.group(1)), float(val), m.group(2) == "min"))
        elif key in ("f_min_hz", "f_max_hz"):
            for item in val if isinstance(val, list) else [val]:
                out.append(_frequency(run, key, item["mode"], float(item["hz"]), "min" in key))
        elif key == "band_avoid_hz":
            out.append(_band(run, val, targets.get("up_to_mode")))
        elif key == "up_to_mode":
            if "band_avoid_hz" not in targets:
                raise ValueError("up_to_mode is only valid together with band_avoid_hz")
        elif key == "mass_max_kg":
            mass = part_mass_kg(run)
            desc = f"mass <= {float(val):g} kg"
            out.append(
                _error(key, desc, float(val), "kg", "part mass unknown")
                if mass is None
                else _bound(key, desc, mass, float(val), False, "kg")
            )
        elif key == "mass_increase_max_pct":
            out.append(_mass_increase(run, baseline, float(val)))
        else:
            raise ValueError(f"unknown target {key!r}; supported: {list(SUPPORTED_TARGETS)}")
    return TargetEvaluation(
        run_id=run.run_id, baseline_run_id=baseline.run_id if baseline else None, criteria=out
    )


def _mass_increase(run: RunResult, baseline: RunResult | None, limit: float) -> CriterionResult:
    """Mass increase vs baseline in %, inclusive limit."""
    name, desc = "mass_increase_max_pct", f"mass increase vs baseline <= {limit:g} %"
    if baseline is None:
        return _error(name, desc, limit, "%", "needs a baseline run")
    m, m0 = part_mass_kg(run), part_mass_kg(baseline)
    if m is None or not m0:
        return _error(name, desc, limit, "%", "part mass unknown")
    increase = 100.0 * (m - m0) / m0
    return _bound(name, desc, increase, limit, False, "%", message=f"{m0:.4f} kg -> {m:.4f} kg")
