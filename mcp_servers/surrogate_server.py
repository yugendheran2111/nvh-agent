"""surrogate-mcp: fast predictions of bracket frequencies and mass, stdio transport.

Run: ``python -m mcp_servers.surrogate_server`` (or this file by path).
"""

from typing import Any

from nvh_agent.mcp_support import add_tool, create_server
from nvh_agent.surrogate import service

server = create_server(
    "nvh-surrogate",
    instructions=(
        "Instant predictions (GP / MLP surrogates trained on FE runs) of the bracket's "
        "f1-f6, label-based modes and mass, with 95 % intervals. Use it to screen and rank "
        "designs and to judge whether targets are reachable, then confirm with FE "
        "(nvh-post evaluate_design). Read nvh://surrogate/accuracy to know when to trust it. "
        "Units: Hz, kg, mm."
    ),
)


def model_info() -> dict[str, Any]:
    """Describe the current surrogate: outputs, accuracy, valid ranges, version. Instant.

    Returns:
        model_version, created, git_commit, data_hash, n_training_designs (per DOE
        set), feature_schema_hash, outputs [{name, unit (Hz / kg), kind (index =
        sorted spectrum f1..f6, label = first mode with that label, e.g.
        lateral_1 or web_mode, mass), model (gp / mlp / hgb), cv_mape_pct,
        holdout_mape_pct, holdout_coverage95, trust}], output_notes,
        valid_ranges (training range per parameter: outside them predictions
        extrapolate), packaging_envelope_fixed (parameters held at default in the
        benchmark envelope), interval (how the 95 % interval is calibrated).
    """
    return service.model_info()


def predict(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Predict frequencies and mass of one bracket design with 95 % intervals. Instant.

    Args:
        params: Any subset of the 12 bracket parameters (names as in nvh-cad
            get_parameter_schema, lengths in mm); missing ones take the defaults.
            {} = default bracket.

    Returns:
        predictions {output: {value, lo95, hi95, unit, rel_unc_pct}} for f1..f6
        (sorted spectrum, Hz), the label outputs (e.g. fore_aft_1, lateral_1,
        web_mode, Hz) and mass (kg); mass_increase_pct_vs_default (default
        bracket 0.42159 kg); params (filled); warnings (parameters outside the
        training ranges or violating the trained design rules: the prediction is
        then an extrapolation); model_version.
    """
    return service.predict(params)


def suggest_designs(
    targets: dict[str, Any],
    fixed_params: dict[str, Any] | None = None,
    n: int = 5,
    baseline_mass_kg: float | None = None,
) -> dict[str, Any]:
    """Suggest the lightest designs predicted to meet targets with a safety margin. < 5 s.

    Searches 20000 valid candidates (Latin Hypercube over the free parameters
    within the training ranges, filtered by the design rules). A target counts
    as met only if the whole 95 % interval meets it: lower bound for minimum
    frequencies, upper bound for maximum frequencies and mass, interval clear of
    an avoided band.

    Args:
        targets: e.g. {"f1_min_hz": 320, "mass_increase_max_pct": 15}. Keys:
            f<n>_min_hz / f<n>_max_hz (n = 1..6, sorted spectrum),
            f_min_hz / f_max_hz with {"mode": <1..6 or label such as "lateral_1"
            or "web_mode">, "hz": x} (or a list), band_avoid_hz [lo, hi] with
            optional up_to_mode (<= 6), mass_max_kg, mass_increase_max_pct
            (vs the default bracket 0.42159 kg or baseline_mass_kg).
        fixed_params: Parameters held constant, e.g. the packaging envelope
            {"base_length": 80, "base_width": 80, "web_height": 70, "hole_count": 2,
            "hole_diameter": 8.5}; the rest is searched. Must lie in the training
            ranges (see model_info).
        n: Number of suggestions, 1..20 (default 5), spread out in parameter space.
        baseline_mass_kg: Reference mass for mass_increase_max_pct (kg).

    Returns:
        feasible (some candidate meets all targets with margin), message,
        criteria, fixed, n_candidates_valid, n_safe (meet with margin),
        n_median_ok (meet by median), designs [{params, predicted {output:
        {value, lo95, hi95, unit, rel_unc_pct}}, worst_margin_pct,
        meets_with_margin, mass_increase_pct}] lightest first (if infeasible: the
        closest designs), note. Confirm a suggestion with evaluate_design.
    """
    return service.suggest_designs(targets, fixed_params, n, baseline_mass_kg)


def pareto_front(
    objective: str = "f1", fixed_params: dict[str, Any] | None = None, n_points: int = 12
) -> dict[str, Any]:
    """Predicted Pareto front: minimum mass vs maximum of one frequency output. ~1-3 s.

    Args:
        objective: Output to maximise: f1..f6 or a label output (e.g. "web_mode",
            "lateral_1"); see model_info.
        fixed_params: Parameters held constant. None (default) = the packaging
            envelope (base_length, base_width, web_height, hole_count,
            hole_diameter at the default bracket); {} = the whole design space.
        n_points: Points returned, 3..40 (evenly spaced in mass), default 12.

    Returns:
        objective, fixed, n_candidates_valid, n_front, points [{params, predicted
        {objective, mass with value / lo95 / hi95}, mass_increase_pct}] sorted by
        mass. Points are predictions: confirm with evaluate_design.
    """
    return service.pareto_front(objective, fixed_params, n_points)


def exact_mass(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Exact CAD mass of a design (FreeCAD build), next to the surrogate's mass.

    Args:
        params: Any subset of the bracket parameters (defaults fill the rest).

    Returns:
        design_id, mass_kg (exact, steel), surrogate_mass_kg, surrogate_error_pct,
        mass_increase_pct_vs_default, cached, time_s.

    Cost: about 3 s for a new design (first call of the server process adds the
    FreeCAD import), about 0.1 s if the design was built before.
    """
    return service.exact_mass(params)


for _fn in (model_info, predict, suggest_designs, pareto_front, exact_mass):
    add_tool(server, _fn)


@server.resource(
    "nvh://surrogate/accuracy",
    name="surrogate_accuracy",
    mime_type="text/markdown",
    description="Hold-out accuracy of the surrogate in plain words: when to trust it.",
)
def accuracy() -> str:
    """Surrogate accuracy note."""
    return service.accuracy_text()


if __name__ == "__main__":
    # load the model and cache the envelope candidates before serving, so that
    # every tool call answers within its budget (start-up takes a few s longer)
    service.warm_up()
    server.run()
