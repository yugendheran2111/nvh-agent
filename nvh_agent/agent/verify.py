"""Independent verification of the agent's claim against the run registry.

The harness never trusts the agent's text. After the session it loads the
claimed run from the registry, re-evaluates the targets it parsed itself, and
checks every claimed number and the claimed status:

- ``success`` needs the chosen run to pass every target on FE, inside the envelope;
- ``infeasible`` / ``budget_exhausted`` / ``error`` need that no FE run of the
  study passed (otherwise a success was missed or hidden);
- ``budget_exhausted`` also needs the budget to be used;
- the claimed f1..f6, mass and mass change must match the registry
  (0.5 % on frequencies and mass, 0.3 points on the mass change);
- the chosen run must come from this study (or be the baseline).

Verified status: ``verified`` (every check holds), ``claim_mismatch`` (any
check fails) or ``unverifiable`` (no structured answer).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from nvh_agent.agent.guards import envelope_violations, wall_violations
from nvh_agent.agent.output import FinalAnswer

FREQ_REL_TOL = 0.005
MASS_REL_TOL = 0.005
MASS_PCT_ABS_TOL = 0.3

#: run id -> registry run record (raises KeyError if unknown).
GetRun = Callable[[str], "dict[str, Any]"]
#: (run id, targets, baseline run id) -> pipeline.evaluate_targets output.
Evaluate = Callable[[str, "dict[str, Any]", "str | None"], "dict[str, Any]"]
#: design id -> parameter dict.
GetParams = Callable[[str], "dict[str, Any]"]


@dataclass
class Verification:
    """Outcome of the independent check."""

    status: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    targets: dict[str, Any] = field(default_factory=dict)
    targets_source: str = "harness"
    chosen_passed: bool | None = None
    chosen_evaluation: dict[str, Any] | None = None
    passing_runs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (for JSON)."""
        return asdict(self)


def open_study_workspace(root: str | Path | None = None) -> Any:  # noqa: ANN401 - Workspace
    """The MCP workspace with the DuckDB registry (where the study's runs land)."""
    from nvh_agent.pipeline import Workspace
    from nvh_agent.registry import default_root, open_registry

    ws_root = Path(root) if root else default_root()
    return Workspace(root=ws_root, registry=open_registry(ws_root, backend="duckdb"))


def registry_access(ws: Any = None) -> tuple[GetRun, Evaluate, GetParams]:  # noqa: ANN401
    """Registry-backed callables for :func:`verify_claim`."""
    from nvh_agent import pipeline

    ws = ws or open_study_workspace()

    def get_run(rid: str) -> dict[str, Any]:
        return ws.registry.get("run", rid)

    def evaluate(rid: str, targets: dict[str, Any], base: str | None) -> dict[str, Any]:
        return pipeline.evaluate_targets(rid, targets, base, ws=ws)

    def get_params(did: str) -> dict[str, Any]:
        return ws.registry.get("design", did).get("params", {})

    return get_run, evaluate, get_params


#: The default bracket baseline, known without a registry lookup.
DEFAULT_BASELINE = {"run_id": "modal-0bb46087782c", "mass_kg": 0.42159,
                    "frequencies_hz": [261.54, 479.47, 1297.32, 1574.43, 3472.90, 4323.93],
                    "params": None, "name": "default bracket"}  # fmt: skip


def baseline_info(run_id: str, ws: Any = None) -> dict[str, Any]:  # noqa: ANN401 - Workspace
    """Run id, design name, parameters, mass (kg) and f1..f6 (Hz) of a baseline run.

    The default bracket is answered without the registry (``params`` None =
    default parameters).
    """
    if run_id == DEFAULT_BASELINE["run_id"]:
        return dict(DEFAULT_BASELINE)
    ws = ws or open_study_workspace()
    run = ws.registry.get("run", run_id)
    design = ws.registry.get("design", run["design_id"])
    freqs = run["frequencies_hz"]
    freqs = json.loads(freqs) if isinstance(freqs, str) else freqs
    return {
        "run_id": run_id,
        "mass_kg": round(float(run["mass_kg"]), 5),
        "frequencies_hz": [round(float(f), 2) for f in freqs[:6]],
        "params": dict(design["params"]),
        "name": design.get("name") or run["design_id"],
    }


def _close(a: float, b: float, rel: float) -> bool:
    """Relative closeness."""
    return abs(a - b) <= rel * max(abs(b), 1e-12)


def verify_claim(
    answer: FinalAnswer | None,
    targets: dict[str, Any],
    fixed: dict[str, float],
    baseline_run_id: str,
    study_runs: Sequence[str],
    fe_calls: int,
    budget: int,
    get_run: GetRun,
    evaluate: Evaluate,
    get_params: GetParams,
    min_wall_mm: float | None = None,
) -> Verification:
    """Check the agent's claim against the registry (see module docstring).

    Args:
        answer: Parsed final answer, or None if there was none.
        targets: Harness targets (empty: the agent's targets are used, and noted).
        fixed: Fixed parameters of the study.
        baseline_run_id: Baseline run of the study.
        study_runs: Run ids returned by FE tools during the study.
        fe_calls: FE calls the harness allowed.
        budget: Solver budget.
        get_run: Registry run lookup.
        evaluate: Target evaluation on a registered run.
        get_params: Design parameter lookup.
        min_wall_mm: Minimum wall thickness in mm (None: no rule); the chosen
            design must respect it.

    Returns:
        The verification.

    """
    if answer is None:
        return Verification("unverifiable", [{"check": "final_answer", "ok": False,
                                              "detail": "no structured final answer"}],
                            targets=dict(targets))  # fmt: skip
    v = Verification("verified", targets=dict(targets or answer.targets),
                     targets_source="harness" if targets else "agent")  # fmt: skip
    checks = v.checks

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if targets and answer.targets != targets:
        checks.append({"check": "targets_echo", "ok": True,
                       "detail": f"agent stated {answer.targets}, verified against the "
                                 f"harness targets {targets}"})  # fmt: skip
    check("baseline", answer.baseline_run_id == baseline_run_id,
          f"claimed {answer.baseline_run_id}, study baseline {baseline_run_id}")  # fmt: skip

    # every FE run of the study: which ones pass the targets?
    for rid in dict.fromkeys(study_runs):
        try:
            if evaluate(rid, v.targets, baseline_run_id).get("passed"):
                v.passing_runs.append(rid)
        except Exception as exc:  # noqa: BLE001 - a broken run does not pass
            checks.append({"check": f"evaluate {rid}", "ok": True, "detail": f"skipped: {exc}"})

    rid = answer.chosen_run_id
    if rid:
        try:
            rec = get_run(rid)
        except KeyError:
            check("chosen_run_exists", False, f"{rid} is not in the registry")
            rec = None
        if rec is not None:
            check("chosen_run_exists", rec.get("status") == "ok",
                  f"{rid} status {rec.get('status')}")  # fmt: skip
            check("chosen_run_from_study", rid in study_runs or rid == baseline_run_id,
                  f"{rid} {'was' if rid in study_runs else 'was not'} returned by an FE tool "
                  "in this study")  # fmt: skip
            ev = evaluate(rid, v.targets, baseline_run_id)
            v.chosen_evaluation = ev
            v.chosen_passed = ev.get("passed")
            if answer.passed is not None:
                check(
                    "claimed_passed",
                    answer.passed == v.chosen_passed,
                    f"claimed passed={answer.passed}, registry passed={v.chosen_passed}",
                )
            freqs = [float(f) for f in rec.get("frequencies_hz") or []]
            if answer.frequencies_hz:
                n = min(len(answer.frequencies_hz), len(freqs))
                bad = [
                    (i + 1, answer.frequencies_hz[i], round(freqs[i], 2))
                    for i in range(n)
                    if not _close(answer.frequencies_hz[i], freqs[i], FREQ_REL_TOL)
                ]
                check("claimed_frequencies", n > 0 and not bad,
                      f"(mode, claimed, registry) off by > 0.5 %: {bad}" if bad
                      else f"f1..f{n} match the registry within 0.5 %")  # fmt: skip
            mass = rec.get("mass_kg")
            if answer.mass_kg is not None and mass is not None:
                check(
                    "claimed_mass",
                    _close(answer.mass_kg, mass, MASS_REL_TOL),
                    f"claimed {answer.mass_kg} kg, registry {mass:.5f} kg",
                )
            if answer.mass_increase_pct is not None and mass is not None:
                base_mass = get_run(baseline_run_id).get("mass_kg")
                pct = 100 * (mass / base_mass - 1)
                check(
                    "claimed_mass_increase",
                    abs(answer.mass_increase_pct - pct) <= MASS_PCT_ABS_TOL,
                    f"claimed {answer.mass_increase_pct:+.2f} %, registry {pct:+.2f} %",
                )
            params = get_params(rec.get("design_id", ""))
            bad_env = envelope_violations(params, fixed)
            check("chosen_in_envelope", not bad_env, "; ".join(bad_env) or "fixed params kept")
            if min_wall_mm:
                bad_wall = wall_violations(params, min_wall_mm)
                check("chosen_min_wall", not bad_wall,
                      "; ".join(bad_wall) or f"walls >= {min_wall_mm:g} mm")  # fmt: skip
    elif answer.status == "success":
        check("chosen_run_exists", False, "status success without a chosen run id")

    if answer.status == "success":
        check(
            "success_passes_fe",
            v.chosen_passed is True,
            f"chosen run passes the targets on FE: {v.chosen_passed}",
        )
    else:
        check(
            "no_missed_pass",
            not v.passing_runs,
            f"status {answer.status} but these study runs pass every target: {v.passing_runs}"
            if v.passing_runs
            else "no FE run of the study passes",
        )
        if answer.status == "budget_exhausted":
            check("budget_used", fe_calls >= budget, f"{fe_calls} of {budget} FE calls used")
    if answer.status == "error":
        v.status = "claim_mismatch" if v.passing_runs else "unverifiable"
    if any(not c["ok"] for c in checks):
        v.status = "claim_mismatch"
    return v
