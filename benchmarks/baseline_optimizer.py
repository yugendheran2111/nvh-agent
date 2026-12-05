"""Non-LLM baseline: a scripted surrogate-then-FE optimiser for the benchmark tasks.

Strategy (deterministic, no request understanding):

1. If the baseline run already passes the targets (registry, no FE), answer
   ``success`` with the baseline.
2. ``suggest_designs(targets, envelope, n=3, baseline mass)`` on the
   surrogate. Targets the surrogate cannot predict (e.g. a ``torsion_z_1``
   guard) are dropped from the screening only; FE still checks them.
3. FE-verify the suggestions in order (``evaluate_design``); stop at the first
   pass.
4. Local search on the strongest levers (``base_thickness``,
   ``web_thickness``, ``rib_count``): from the best FE design so far, try
   every single move, rank the moves by the surrogate's worst target margin
   (shifted by the current FE-vs-surrogate error), FE-verify the best one;
   repeat until a pass or the solver budget is used. Steps halve when a move
   does not improve the FE worst margin.
5. No pass: ``infeasible`` if the surrogate found no candidate meeting the
   targets with its 95 % margin, else ``budget_exhausted``. The reported
   design is the FE run with the highest objective among those meeting every
   other target (fallback: best worst margin).

It cannot do group f (it does not read the request). Every dependency is
injectable (:class:`Tools`), so the tests run it on a mocked surrogate and FE.
Lengths mm, masses kg, frequencies Hz.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

LEVERS: dict[str, float] = {"base_thickness": 0.4, "web_thickness": 0.3, "rib_count": 1}
MIN_STEP = {"base_thickness": 0.1, "web_thickness": 0.1, "rib_count": 1}
#: The optimiser claims no numbers: the checker reads every value from the registry.
NO_CLAIMS = {"passed": None, "frequencies_hz": [], "mass_kg": None, "mass_increase_pct": None}
SURROGATE_LABELS = ("fore_aft_1", "fore_aft_2", "lateral_1", "lateral_2", "web_mode")


@dataclass
class Tools:
    """What the optimiser calls.

    Attributes:
        suggest: (targets, fixed, n, baseline mass kg) -> suggest_designs result dict.
        worst_margin: (designs, targets, baseline mass kg) -> predicted worst margin per design.
        evaluate_design: (params, targets, baseline run id) -> pipeline.evaluate_design result.
        evaluate_run: (run id, targets, baseline run id) -> pipeline.evaluate_targets result.
        baseline_params: baseline run id -> full parameter dict.
        baseline_mass: baseline run id -> mass, kg.
        valid: params -> design passes the design rules.
    """

    suggest: Callable[..., dict[str, Any]]
    worst_margin: Callable[..., Sequence[float]]
    evaluate_design: Callable[..., dict[str, Any]]
    evaluate_run: Callable[..., dict[str, Any]]
    baseline_params: Callable[[str], dict[str, Any]]
    baseline_mass: Callable[[str], float]
    valid: Callable[[Mapping[str, Any]], bool]


@dataclass
class OptimiserResult:
    """Outcome in the same shape the checker reads from agent studies."""

    answer: dict[str, Any] | None
    study_runs: list[str] = field(default_factory=list)
    fe_calls: int = 0
    log: list[str] = field(default_factory=list)
    wall_time_s: float = 0.0
    error: str | None = None


def screening_targets(targets: Mapping[str, Any]) -> dict[str, Any]:
    """Targets the surrogate can predict (mode-label bounds it does not predict are dropped)."""
    out = {}
    for k, v in targets.items():
        if k in ("f_min_hz", "f_max_hz"):
            items = v if isinstance(v, list) else [v]
            keep = [i for i in items if isinstance(i.get("mode"), int) or
                    i.get("mode") in SURROGATE_LABELS]  # fmt: skip
            if keep:
                out[k] = keep
        else:
            out[k] = v
    return out


def worst_fe_margin(evaluation: Mapping[str, Any] | None) -> float:
    """Smallest relative margin over the FE criteria (> 0: all met)."""
    if not evaluation:
        return float("-inf")
    vals = [float(c["margin_pct"]) / 100 for c in evaluation.get("criteria", [])
            if c.get("margin_pct") is not None]  # fmt: skip
    return min(vals) if vals else float("-inf")


def _moves(p: Mapping[str, Any], fixed: Mapping[str, Any], steps: Mapping[str, float]) -> list:
    out = []
    for k, s in steps.items():
        if k in fixed:
            continue
        for sign in (-1, 1):
            q = dict(p)
            q[k] = int(q[k] + sign * s) if k == "rib_count" else round(float(q[k]) + sign * s, 2)
            out.append(q)
    return out


def _report_choice(
    task: Mapping[str, Any], evals: Mapping[str, dict[str, Any]], objective: str | None
) -> str | None:
    """FE run to report when nothing passed (see module docstring, step 5)."""
    if not evals:
        return None
    key = f"{objective}_min_hz" if objective else None

    def others_ok(ev: dict[str, Any]) -> bool:
        return all(c["status"] == "pass" for c in ev.get("criteria", []) if c["name"] != key)

    def value(ev: dict[str, Any]) -> float:
        for c in ev.get("criteria", []):
            if c["name"] == key and c.get("value") is not None:
                return float(c["value"])
        return float("-inf")

    ok = [r for r, ev in evals.items() if key and others_ok(ev)]
    if ok:
        return max(ok, key=lambda r: value(evals[r]))
    return max(evals, key=lambda r: worst_fe_margin(evals[r]))


def optimise(task: Mapping[str, Any], tools: Tools) -> OptimiserResult:
    """Run the scripted strategy on one task (see module docstring)."""
    t0 = time.perf_counter()
    targets = dict(task["targets"])
    fixed = dict(task["envelope"])
    base = task["baseline_run_id"]
    budget = int(task["solver_budget"])
    base_mass = tools.baseline_mass(base)
    res = OptimiserResult(answer=None)
    say = res.log.append

    def answer(status: str, rid: str | None, summary: str) -> dict[str, Any]:
        return {"status": status, "chosen_run_id": rid, "baseline_run_id": base,
                "targets_json": __import__("json").dumps(targets), "claimed_results": NO_CLAIMS,
                "report_path": None, "summary_markdown": summary}  # fmt: skip

    base_ev = tools.evaluate_run(base, targets, base)
    if base_ev.get("passed"):
        say("baseline already passes the targets: no FE")
        res.answer = answer("success", base, "The baseline already meets every target.")
        res.wall_time_s = round(time.perf_counter() - t0, 1)
        return res

    evals: dict[str, dict[str, Any]] = {}
    params_of: dict[str, dict[str, Any]] = {}
    tried_failed: list[dict[str, Any]] = []

    def fe(params: dict[str, Any]) -> dict[str, Any] | None:
        if res.fe_calls >= budget:
            return None
        res.fe_calls += 1
        try:
            out = tools.evaluate_design(params, targets, base)
        except Exception as exc:  # noqa: BLE001 - a failed design costs the call, then go on
            say(f"FE {res.fe_calls}: failed: {exc}"[:200])
            tried_failed.append(dict(params))
            return {"passed": False, "run_id": None, "evaluation": None}
        rid = out["run_id"]
        res.study_runs.append(rid)
        evals[rid] = out["evaluation"]
        params_of[rid] = dict(params)
        say(f"FE {res.fe_calls}: {rid} passed={out['passed']} "
            f"worst={worst_fe_margin(out['evaluation']):+.3f}")  # fmt: skip
        return out

    screen = screening_targets(targets)
    sug = tools.suggest(screen, fixed, 3, base_mass)
    surrogate_feasible = bool(sug.get("feasible"))
    say(f"suggest_designs: feasible={surrogate_feasible}, {len(sug.get('designs', []))} designs")
    for d in sug.get("designs", [])[:3]:
        out = fe(dict(d["params"]))
        if out is None:
            break
        if out["passed"] and out["run_id"]:
            res.answer = answer("success", out["run_id"], "Suggested design passes on FE.")
            res.wall_time_s = round(time.perf_counter() - t0, 1)
            return res

    steps = dict(LEVERS)
    while res.fe_calls < budget and evals:
        cur = max(evals, key=lambda r: worst_fe_margin(evals[r]))
        cur_m = worst_fe_margin(evals[cur])
        tried = {tuple(sorted(p.items())) for p in [*params_of.values(), *tried_failed]}
        moves = [q for q in _moves(params_of[cur], fixed, steps)
                 if tools.valid(q) and tuple(sorted(q.items())) not in tried]  # fmt: skip
        if not moves:
            if all(steps[k] <= MIN_STEP[k] for k in steps):
                break
            steps = {k: max(MIN_STEP[k], s / 2) if k != "rib_count" else s
                     for k, s in steps.items()}  # fmt: skip
            continue
        pred = list(tools.worst_margin([params_of[cur], *moves], screen, base_mass))
        shift = cur_m - pred[0]  # FE - surrogate at the current point
        best_i = max(range(len(moves)), key=lambda i: pred[i + 1])
        out = fe(moves[best_i])
        if out is None:
            break
        if out["passed"] and out["run_id"]:
            res.answer = answer("success", out["run_id"], "Local search design passes on FE.")
            break
        if worst_fe_margin(out["evaluation"]) <= cur_m:
            steps = {k: max(MIN_STEP[k], s / 2) if k != "rib_count" else s
                     for k, s in steps.items()}  # fmt: skip
        say(f"move {best_i}: predicted {pred[best_i + 1] + shift:+.3f}")
    if res.answer is None:
        rid = _report_choice(task, evals, task.get("objective"))
        status = "infeasible" if not surrogate_feasible else "budget_exhausted"
        res.answer = answer(status, rid, f"No FE run passed in {res.fe_calls} FE calls; "
                                         f"best design {rid}.")  # fmt: skip
    res.wall_time_s = round(time.perf_counter() - t0, 1)
    return res


def registry_tools(ws: Any = None) -> Tools:  # noqa: ANN401 - Workspace
    """Tools backed by the real surrogate, pipeline and DuckDB registry."""
    from nvh_agent import pipeline
    from nvh_agent.agent.verify import open_study_workspace
    from nvh_agent.data.doe import doe_problems
    from nvh_agent.surrogate import search, service

    ws = ws or open_study_workspace()

    def suggest(targets: dict, fixed: dict, n: int, base_mass: float) -> dict[str, Any]:
        try:
            return service.suggest_designs(targets, fixed, n, base_mass)
        except pipeline.InvalidInputError as exc:
            return {"feasible": False, "designs": [], "message": str(exc)}

    def worst_margin(designs: list, targets: dict, base_mass: float) -> list[float]:
        pred = service.get_surrogate().predict(list(designs))
        return list(search.check_targets(targets, pred, base_mass)["worst"])

    def evaluate_design(params: dict, targets: dict, base: str) -> dict[str, Any]:
        return pipeline.evaluate_design(params, targets, base, ws=ws)

    def evaluate_run(rid: str, targets: dict, base: str) -> dict[str, Any]:
        return pipeline.evaluate_targets(rid, targets, base, ws=ws)

    def baseline_params(rid: str) -> dict[str, Any]:
        return dict(ws.registry.get("design", ws.registry.get("run", rid)["design_id"])["params"])

    def baseline_mass(rid: str) -> float:
        return float(ws.registry.get("run", rid)["mass_kg"])

    def valid(p: Mapping[str, Any]) -> bool:
        from benchmarks.ground_truth import valid as gt_valid

        try:
            return gt_valid(p)
        except (KeyError, TypeError):
            return not doe_problems(dict(p))

    return Tools(suggest, worst_margin, evaluate_design, evaluate_run, baseline_params,
                 baseline_mass, valid)  # fmt: skip
