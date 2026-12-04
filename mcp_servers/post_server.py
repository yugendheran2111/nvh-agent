"""post-mcp: targets, MAC comparison, HTML reports, one-call design evaluation, knowledge.

Run: ``python -m mcp_servers.post_server`` (or this file by path).
"""

import json
from typing import Any

from nvh_agent import knowledge, pipeline
from nvh_agent.mcp_support import add_tool, create_server

server = create_server(
    "nvh-post",
    instructions=(
        "Evaluates NVH targets on modal runs, compares designs by MAC mode tracking, "
        "writes HTML reports, and offers evaluate_design: CAD -> mesh -> solve -> targets "
        "in one call (preferred for design iteration). Read nvh://results/baseline and "
        "nvh://notes/parameter_sensitivity before proposing design changes. Units: Hz, kg, mm."
    ),
)


def evaluate_design(
    params: dict[str, Any] | None = None,
    targets: dict[str, Any] | None = None,
    baseline_run_id: str | None = None,
    name: str | None = None,
    element_size_mm: float = 3.0,
    n_modes: int = 10,
    timeout_s: float = 300.0,
) -> dict[str, Any]:
    """Build, mesh, solve and evaluate one bracket design in a single call.

    Preferred tool for design iteration. Inputs are validated before any work;
    every stage reuses cached results with the same content hash, so repeating
    a design is nearly free.

    Args:
        params: Any subset of the bracket parameters (see nvh-cad
            get_parameter_schema); missing names take defaults. {} = default bracket.
        targets: Target dict, e.g. {"f1_min_hz": 320, "mass_increase_max_pct": 15}.
            Keys: f<n>_min_hz, f<n>_max_hz, f_min_hz / f_max_hz with
            {"mode": <int or label>, "hz": x}, band_avoid_hz [lo, hi] (+ up_to_mode),
            mass_increase_max_pct (needs baseline_run_id), mass_max_kg.
            Limits are inclusive. See resource nvh://targets/examples.
        baseline_run_id: Run to compare against ("modal-<12 hex>"); enables
            mass_increase_max_pct and a MAC mode-tracking comparison.
        name: Optional human-readable design name.
        element_size_mm: Mesh size in mm, [1.0, 10.0], default 3.0 (verified).
        n_modes: Modes to compute, [1, 30], default 10.
        timeout_s: Solver timeout in s (default 300).

    Returns:
        design_id, mesh_id, run_id, name, passed (all targets met; None without
        targets), mass_kg, frequencies_hz, mode_labels, evaluation {passed,
        criteria [{name, status pass/fail/error, value, limit, unit, margin,
        margin_pct, message}]}, comparison (with baseline: tracked mode pairs
        with MAC and frequency shift %, switched_modes, unmatched_baseline_modes,
        mass delta, changed_params), mesh {n_nodes, n_elements}, solver
        {wall_time_s, threads, lock_wait_s}, cached {design, mesh, run},
        time_s {cad, mesh, solve, post, total}, preview_png, run_dir.

    Cost: about 16-20 s for a new design at 3 mm (CAD 0.3-3 s, mesh ~3 s,
    solve 9-15 s); about 0.1 s if everything is cached.
    Errors name the parameter / stage and what to change (e.g. mesh quality
    failure with a suggested element size or fillet radius).
    """
    return pipeline.evaluate_design(
        params, targets, baseline_run_id, name, element_size_mm, n_modes, timeout_s
    )


def evaluate_targets(
    run_id: str, targets: dict[str, Any], baseline_run_id: str | None = None
) -> dict[str, Any]:
    """Evaluate NVH targets on an existing run. Instant.

    Args:
        run_id: Run from run_modal or evaluate_design.
        targets: Same keys as in evaluate_design (see nvh://targets/examples).
        baseline_run_id: Needed for mass_increase_max_pct; without it that
            criterion has status "error" (never "pass").

    Returns:
        run_id, baseline_run_id, passed, criteria [{name, description, status,
        value, limit, unit, margin (positive = passing side), margin_pct (% of
        the limit), message}]. A label target (e.g. "torsion_z_1") resolves
        through the run's mode labels.
    """
    return pipeline.evaluate_targets(run_id, targets, baseline_run_id)


def compare_runs(baseline_run_id: str, run_id: str, n_modes: int = 6) -> dict[str, Any]:
    """Compare a run with a baseline by MAC mode tracking (different designs allowed).

    Mode shapes are interpolated at 96 virtual sensors on the base and web
    mid-surfaces (same normalised positions on every design), MAC is computed
    and modes are paired one-to-one by maximum total MAC.

    Args:
        baseline_run_id: Reference run.
        run_id: Run to compare.
        n_modes: Modes compared, default 6 (limited by both runs).

    Returns:
        pairs [{baseline_mode, mode, baseline_label, label, mac, baseline_hz, hz,
        shift_pct, good (MAC >= 0.7), switched (frequency order changed)}],
        switched_modes, unmatched_baseline_modes, mac (n x n, rounded),
        mass_kg {baseline, run, delta_pct}, changed_params {name: [baseline, run]}.

    Cost: about 1 s.
    """
    return pipeline.compare_runs(baseline_run_id, run_id, n_modes)


def generate_report(
    run_ids: list[str], targets: dict[str, Any] | None = None, animate: bool = False
) -> dict[str, Any]:
    """Write self-contained HTML reports (images embedded) comparing runs.

    Args:
        run_ids: Baseline run first; one report per further run against it
            (a single id gives a report of that run alone).
        targets: Optional targets evaluated on each compared run.
        animate: Also embed an animated GIF of the baseline's mode 1 (+ ~5 s).

    Returns:
        reports [{report_id, path (absolute path of report.html, open in a
        browser), baseline_run_id, run_id, passed (None without targets)}].

    Cost: about 6 s per report (12 mode-shape renders, MAC heatmap, charts).
    """
    return pipeline.generate_report(run_ids, targets, animate=animate)


for _fn in (evaluate_design, evaluate_targets, compare_runs, generate_report):
    add_tool(server, _fn)


@server.resource(
    "nvh://notes/parameter_sensitivity",
    name="parameter_sensitivity",
    mime_type="text/markdown",
    description="Which parameters move which modes and their mass cost (measured, 300-design DOE).",
)
def parameter_sensitivity() -> str:
    """Parameter sensitivity note."""
    return knowledge.read_text(knowledge.SENSITIVITY_NOTE)


@server.resource(
    "nvh://docs/insights",
    name="insights",
    mime_type="text/markdown",
    description="Why ribs change f3 but not f1/f2; mode switching between variants.",
)
def insights() -> str:
    """Engineering insights page."""
    return knowledge.read_text(knowledge.INSIGHTS)


@server.resource(
    "nvh://targets/examples",
    name="target_examples",
    mime_type="application/json",
    description="Supported target keys and realistic target sets for the bracket.",
)
def target_examples() -> str:
    """Target examples as JSON."""
    return json.dumps(knowledge.target_examples(), indent=1)


@server.resource(
    "nvh://results/baseline",
    name="baseline",
    mime_type="application/json",
    description="Measured default bracket: params, mass, f1-f10 with mode labels.",
)
def baseline() -> str:
    """Baseline results as JSON."""
    return json.dumps(knowledge.baseline(), indent=1)


if __name__ == "__main__":
    server.run()
