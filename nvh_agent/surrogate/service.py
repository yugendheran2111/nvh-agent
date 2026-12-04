"""Library side of the nvh-surrogate MCP server (the server only validates and calls).

Loads the current stored surrogate once per process (schema-checked, see
:mod:`nvh_agent.surrogate.store`) and offers:

- :func:`model_info`: outputs, accuracy, valid ranges, version.
- :func:`predict`: predictions with 95 % intervals and range warnings.
- :func:`suggest_designs`: lightest candidates meeting targets with margin.
- :func:`pareto_front`: mass vs an output, compact.
- :func:`exact_mass`: the exact CAD mass (FreeCAD build, cached by design id).
- :func:`accuracy_text`: plain-words hold-out accuracy for the agent.

Errors the agent can fix raise :class:`nvh_agent.pipeline.InvalidInputError`.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping
from typing import Any

from nvh_agent.cad.params import PARAM_RANGES
from nvh_agent.data.doe import DISCRETE, doe_problems
from nvh_agent.pipeline import InvalidInputError
from nvh_agent.surrogate import search, store
from nvh_agent.surrogate.dataset import INDEX_OUTPUTS, MASS, output_unit
from nvh_agent.surrogate.features import PARAM_NAMES, SCALE, full_params
from nvh_agent.surrogate.surrogate import Surrogate

#: MAPE thresholds (hold-out) for the plain-words trust levels, %.
TRUST_LEVELS = ((3.0, "high: fine for screening and ranking"),
                (8.0, "medium: use for direction and screening, confirm with FE"),
                (float("inf"), "low: do not rely on it, run FE"))  # fmt: skip


@functools.lru_cache(maxsize=1)
def get_surrogate() -> Surrogate:
    """The current stored surrogate (loaded once per process)."""
    try:
        return store.load_surrogate()
    except store.ModelNotFoundError as exc:
        raise InvalidInputError(
            f"no surrogate model available ({exc}); train one with scripts/train_surrogate.py"
        ) from None


def warm_up() -> None:
    """Load the model and pre-compute the packaging-envelope candidates (cache).

    Called once when the MCP server starts (before serving), so the first
    tool call does not pay for the model load, the torch import and the
    envelope predictions. Errors are ignored here: the tools report them.
    """
    try:
        search.predicted_candidates(get_surrogate(), search.ENVELOPE_FIXED)
    except Exception:  # noqa: BLE001 - best effort
        pass


def _params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate names and numeric types, fill defaults."""
    params = dict(params or {})
    try:
        search.check_fixed(params)
        return full_params(params)
    except (search.SearchInputError, KeyError) as exc:
        raise InvalidInputError(str(exc).strip('"')) from None


def valid_ranges() -> dict[str, Any]:
    """Training (DOE) range of every parameter, with units."""
    out = {}
    for k in PARAM_NAMES:
        lo, hi = SCALE[k]
        if k in DISCRETE:
            out[k] = {"levels": list(DISCRETE[k]), "unit": "count"}
        elif k == "flange_width":
            out[k] = {"range": [lo, hi], "unit": "mm", "note": "0 = no lip, else 8-30 mm"}
        else:
            out[k] = {"range": [lo, hi], "unit": "-" if k == "rib_height_ratio" else "mm"}
    return out


def trust_level(mape_pct: float) -> str:
    """Plain-words trust level of an output from its hold-out MAPE."""
    return next(text for limit, text in TRUST_LEVELS if mape_pct <= limit)


def model_info() -> dict[str, Any]:
    """Version, outputs (unit, model family, CV and hold-out accuracy) and valid ranges."""
    sur = get_surrogate()
    meta = sur.meta
    hold = (meta.get("holdout") or {}).get("metrics", {})
    outputs = []
    for o in sur.outputs:
        cv = meta["cv"]["metrics"][sur.chosen[o]][o]
        row = {
            "name": o,
            "unit": output_unit(o),
            "kind": "index" if o in INDEX_OUTPUTS else ("mass" if o == MASS else "label"),
            "model": sur.chosen[o],
            "cv_mape_pct": round(cv["mape_pct"], 2),
        }
        if o in hold:
            row["holdout_mape_pct"] = round(hold[o]["mape_pct"], 2)
            row["holdout_coverage95"] = round(hold[o]["coverage95"], 2)
            row["trust"] = trust_level(hold[o]["mape_pct"])
        outputs.append(row)
    return {
        "model_version": meta.get("name"),
        "created": meta.get("created"),
        "git_commit": meta.get("git_commit"),
        "data_hash": meta.get("data_hash"),
        "n_training_designs": meta.get("n_per_set"),
        "feature_schema_hash": meta.get("feature_schema_hash"),
        "outputs": outputs,
        "output_notes": {
            "f1..f6": "sorted spectrum by index (use for band checks)",
            "fore_aft_1 ...": "first mode with that label (mode order switches between designs)",
            "web_mode": "first mode whose deformation sits mostly in the web",
            "mass": "CAD part mass in kg; exact_mass gives the exact value in ~3 s",
        },
        "valid_ranges": valid_ranges(),
        "packaging_envelope_fixed": search.ENVELOPE_FIXED,
        "interval": "95 % interval, calibrated on 5-fold CV of the training set",
    }


def predict(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Predictions with 95 % intervals for one design, plus warnings."""
    sur = get_surrogate()
    p = _params(params)
    out = sur.predict_one(p)
    try:
        problems = doe_problems(p)
    except Exception as exc:  # noqa: BLE001 - report, do not fail the prediction
        problems = [f"cad: {exc}"]
    out["warnings"] += [f"outside the trained design rules: {x}" for x in problems]
    out["params"] = p
    out["mass_increase_pct_vs_default"] = round(
        100 * (out["predictions"][MASS]["value"] / search.DEFAULT_MASS_KG - 1), 2
    )
    out["model_version"] = sur.meta.get("name")
    if out["warnings"]:
        out["note"] = "extrapolation: treat the prediction as a rough guess and confirm with FE"
    return out


def suggest_designs(
    targets: Mapping[str, Any],
    fixed_params: Mapping[str, Any] | None = None,
    n: int = 5,
    baseline_mass_kg: float | None = None,
) -> dict[str, Any]:
    """Ranked candidates meeting the targets with the 95 % margin (see :mod:`search`)."""
    if not 1 <= n <= 20:
        raise InvalidInputError(f"n={n} out of range [1, 20]")
    if not isinstance(targets, Mapping) or not targets:
        raise InvalidInputError(f"targets must be a non-empty dict; keys: {search.TARGET_KEYS}")
    fixed = dict(fixed_params or {})
    for k, v in fixed.items():
        if k in PARAM_RANGES and isinstance(v, int | float) and not isinstance(v, bool):
            lo, hi = SCALE[k]
            if not lo <= v <= hi:
                raise InvalidInputError(
                    f"fixed {k}={v} is outside the surrogate's training range [{lo:g}, {hi:g}]; "
                    "use FE (evaluate_design) for designs outside it"
                )
    try:
        out = search.suggest_designs(
            get_surrogate(), targets, fixed, n,
            baseline_mass_kg or search.DEFAULT_MASS_KG,
        )  # fmt: skip
    except search.SearchInputError as exc:
        raise InvalidInputError(str(exc)) from None
    out["note"] = (
        "Predictions, not results: confirm the chosen design with evaluate_design (FE). "
        "Margins use the 95 % interval (lower bound for minimum targets, upper bound for "
        "maximum targets and mass, whole interval clear of a band)."
    )
    return out


def pareto_front(objective: str = "f1", fixed_params: Mapping[str, Any] | None = None,
                 n_points: int = 12) -> dict[str, Any]:  # fmt: skip
    """Predicted mass vs objective Pareto front (default: packaging envelope)."""
    if not 3 <= n_points <= 40:
        raise InvalidInputError(f"n_points={n_points} out of range [3, 40]")
    try:
        return search.pareto_front(get_surrogate(), objective, fixed_params, n_points)
    except search.SearchInputError as exc:
        raise InvalidInputError(str(exc)) from None


def exact_mass(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Exact CAD mass of a design (FreeCAD build; cached by design id) next to the prediction."""
    from nvh_agent import pipeline

    design = pipeline.build_design(dict(params or {}))
    pred = get_surrogate().predict(design["params"])
    j = pred.col(MASS)
    return {
        "design_id": design["design_id"],
        "mass_kg": design["mass_kg"],
        "surrogate_mass_kg": round(float(pred.median[0, j]), 5),
        "surrogate_error_pct": round(100 * (float(pred.median[0, j]) / design["mass_kg"] - 1), 2),
        "mass_increase_pct_vs_default": round(
            100 * (design["mass_kg"] / search.DEFAULT_MASS_KG - 1), 2
        ),
        "cached": design["cached"],
        "time_s": design.get("time_s"),
    }


def accuracy_text() -> str:
    """Hold-out accuracy in plain words (Markdown) for the agent."""
    sur = get_surrogate()
    meta = sur.meta
    hold = meta.get("holdout")
    lines = [
        f"# Surrogate accuracy ({meta.get('name')})",
        "",
        f"Trained on {meta.get('n_per_set')} FE designs (C3D10 at 3 mm, steel, 10 modes). "
        "Accuracy below is measured on held-out FE designs never used for training or "
        "model selection. MAPE = mean absolute percentage error.",
        "",
    ]
    if not hold:
        lines.append("Hold-out metrics are not available for this model: treat it as unverified.")
        return "\n".join(lines)
    lines += [
        f"Hold-out set: {hold['n']} designs spread over the whole design space.",
        "",
        "| output | hold-out MAPE | worst error | inside 95 % interval | trust |",
        "|---|---|---|---|---|",
    ]
    for o in sur.outputs:
        m = hold["metrics"][o]
        lines.append(
            f"| {o} | {m['mape_pct']:.1f} % | {m['max_ape_pct']:.0f} % | "
            f"{100 * m['coverage95']:.0f} % | {trust_level(m['mape_pct']).split(':')[0]} |"
        )
    env = meta.get("envelope_verification")
    if env:
        lines += ["", env.get("summary", "")]
    lines += [
        "",
        "How to use it:",
        "- Use the surrogate to screen and rank designs and to judge whether a target is "
        "reachable; never report a surrogate number as a result. Confirm the final design "
        "(and any design near a limit) with evaluate_design.",
        "- Trust levels: high = hold-out MAPE <= 3 %, medium <= 8 %, low above. Low-trust "
        "outputs (label-based higher modes) can be off by tens of percent because the "
        "mode labels switch between designs.",
        "- A design outside the training ranges (predict returns warnings) is an "
        "extrapolation: run FE.",
        "- suggest_designs already applies the 95 % interval as a safety margin; a target "
        "met only by the median prediction is uncertain.",
    ]
    return "\n".join(lines)
