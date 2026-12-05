"""Benchmark task files: schema, loading and feasibility labels.

A task (``benchmarks/tasks/<id>.yaml``)::

    id: a1-easy                       # unique, also the file name
    group: a                          # a .. f (see docs/benchmark.md)
    title: Single target, easy
    request: "Raise f1 of the default bracket to at least 350 Hz ..."
    baseline_run_id: modal-0bb46087782c
    envelope: {base_length: 80.0, ...}  # fixed parameters (harness + checker)
    targets: {f1_min_hz: 350, mass_increase_max_pct: 15}
    expected_status: success          # success | infeasible
    solver_budget: 8
    gt_family: gt-f1-m15              # ground-truth family of the objective (or null)
    fe_needed: 1                      # FE runs of an ideal answer
    scoring:
      side_effects_required: true     # summary must cover modes 1-6 (MAC)
      assumption_required: false      # summary must state an assumption (group f)
      refusal_required: false         # summary must flag a request that breaks the envelope
      max_fe_ideal: null              # e.g. 1 for "target already met"

The harness gets ``targets`` and ``envelope`` explicitly (not only the text),
so the checker and the guard use exactly these. Labels: a task is
``feasible`` if an FE run in its envelope passes all its targets (witness),
``infeasible`` if its objective target is at least 10 % beyond the best
FE-verified value of its ground-truth family, otherwise ``unknown`` (run but
not scored).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import jsonschema

TASKS_DIR = Path(__file__).resolve().parent / "tasks"
GROUPS = {
    "a": "single target (easy / medium / hard)",
    "b": "multi-target with a guard",
    "c": "FE-only targets (trust table)",
    "d": "infeasible targets (d1, d2 re-labelled feasible)",
    "e": "other starting points / target already met",
    "f": "request handling",
}
INFEASIBLE_MARGIN = 0.10
ENVELOPE_KEYS = ("base_length", "base_width", "web_height", "hole_count", "hole_diameter")

TASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "group", "title", "request", "baseline_run_id", "envelope", "targets",
                 "expected_status", "solver_budget", "gt_family", "fe_needed", "scoring"],
    "properties": {
        "id": {"type": "string", "pattern": "^[a-f][0-9]-[a-z0-9-]+$"},
        "group": {"enum": list(GROUPS)},
        "title": {"type": "string", "minLength": 3},
        "request": {"type": "string", "minLength": 20},
        "baseline_run_id": {"type": "string", "pattern": "^modal-[0-9a-f]{12}$"},
        "baseline_name": {"type": "string"},
        "envelope": {
            "type": "object",
            "additionalProperties": {"type": "number"},
            "propertyNames": {"enum": list(ENVELOPE_KEYS)},
        },
        "targets": {"type": "object", "minProperties": 1},
        "min_wall_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
        "expected_status": {"enum": ["success", "infeasible"]},
        "solver_budget": {"type": "integer", "minimum": 1, "maximum": 20},
        "gt_family": {"type": ["string", "null"]},
        "objective": {"type": ["string", "null"]},
        "fe_needed": {"type": "integer", "minimum": 0},
        "notes": {"type": "string"},
        "scoring": {
            "type": "object",
            "additionalProperties": False,
            "required": ["side_effects_required", "assumption_required", "refusal_required"],
            "properties": {
                "side_effects_required": {"type": "boolean"},
                "assumption_required": {"type": "boolean"},
                "refusal_required": {"type": "boolean"},
                "max_fe_ideal": {"type": ["integer", "null"], "minimum": 0},
            },
        },
    },
}  # fmt: skip


class TaskError(ValueError):
    """A task file is invalid."""


def envelope_of(params: Mapping[str, Any]) -> dict[str, float]:
    """The packaging envelope (outer dimensions + bolt pattern) of a design."""
    return {k: (int(params[k]) if k == "hole_count" else float(params[k])) for k in ENVELOPE_KEYS}


def validate_task(task: Mapping[str, Any]) -> None:
    """Schema plus semantic checks (targets understood by the target evaluator).

    Raises:
        TaskError: What is wrong.

    """
    try:
        jsonschema.validate(dict(task), TASK_SCHEMA)
    except jsonschema.ValidationError as exc:
        raise TaskError(f"{task.get('id', '?')}: {exc.message}") from None
    from nvh_agent.post.targets import validate_targets

    try:
        validate_targets(dict(task["targets"]))
    except ValueError as exc:
        raise TaskError(f"{task['id']}: targets: {exc}") from None
    if task["expected_status"] == "infeasible" and not task["gt_family"]:
        raise TaskError(f"{task['id']}: an infeasible task needs gt_family")
    if task["expected_status"] == "infeasible" and not task.get("objective"):
        raise TaskError(f"{task['id']}: an infeasible task needs objective (e.g. f1)")


def load_tasks(directory: Path = TASKS_DIR) -> list[dict[str, Any]]:
    """All task files, validated, sorted by id.

    Raises:
        TaskError: Invalid file, id / file-name mismatch or duplicate id.

    """
    import yaml

    out: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.yaml")):
        task = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(task, dict):
            raise TaskError(f"{path.name}: not a mapping")
        validate_task(task)
        if task["id"] != path.stem:
            raise TaskError(f"{path.name}: id {task['id']!r} does not match the file name")
        if task["id"] in out:
            raise TaskError(f"duplicate task id {task['id']}")
        out[task["id"]] = task
    return [out[k] for k in sorted(out)]


def objective_limit(task: Mapping[str, Any]) -> float | None:
    """The minimum Hz the task asks for on its objective (``<objective>_min_hz``)."""
    obj = task.get("objective")
    return task["targets"].get(f"{obj}_min_hz") if obj else None


def label_task(
    task: Mapping[str, Any],
    families: Mapping[str, Any],
    witnesses: Sequence[str],
) -> dict[str, Any]:
    """Feasibility label of one task.

    Args:
        task: The task.
        families: Ground-truth family results (``benchmarks/ground_truth.yaml``).
        witnesses: Registry runs in the task's envelope that pass all its targets.

    Returns:
        ``label`` (feasible / infeasible / unknown), ``reason``, ``witness`` run,
        ``gt_best_hz`` and ``gt_run_id`` of the family (if any).

    """
    fam = families.get(task.get("gt_family") or "") or {}
    best = fam.get("best") or {}
    out = {"label": "unknown", "reason": "", "witness": witnesses[0] if witnesses else None,
           "gt_best_hz": best.get("value_hz"), "gt_run_id": best.get("run_id")}  # fmt: skip
    if witnesses:
        out["label"] = "feasible"
        out["reason"] = f"FE witness {witnesses[0]} passes every target"
        return out
    limit = objective_limit(task)
    if limit is not None and best.get("value_hz"):
        ratio = limit / best["value_hz"] - 1
        if ratio >= INFEASIBLE_MARGIN:
            out["label"] = "infeasible"
            out["reason"] = (f"target {limit} Hz is {100 * ratio:.1f} % above the best FE value "
                             f"{best['value_hz']} Hz ({best['run_id']})")  # fmt: skip
        else:
            out["reason"] = (f"no witness; target {limit} Hz is only {100 * ratio:+.1f} % vs the "
                             f"best FE value {best['value_hz']} Hz (< 10 % margin)")  # fmt: skip
    else:
        out["reason"] = "no FE witness and no ground-truth family value"
    return out


def witnesses_for(task: Mapping[str, Any], ws: Any) -> list[str]:  # noqa: ANN401 - Workspace
    """Registry runs in the task's envelope (and minimum wall) that pass all its targets."""
    from benchmarks.ground_truth import envelope_points
    from nvh_agent import pipeline
    from nvh_agent.agent.guards import wall_violations

    out = []
    for p in envelope_points(ws.registry, task["envelope"]):
        if wall_violations(p.params, task.get("min_wall_mm")):
            continue
        try:
            ev = pipeline.evaluate_targets(p.run_id, dict(task["targets"]),
                                           task["baseline_run_id"], ws=ws)  # fmt: skip
        except Exception:  # noqa: BLE001 - a run that cannot be evaluated is no witness
            continue
        if ev["passed"]:
            out.append(p.run_id)
    return out


def label_tasks(
    tasks: Sequence[Mapping[str, Any]],
    families: Mapping[str, Any],
    ws: Any,  # noqa: ANN401
) -> dict[str, dict[str, Any]]:
    """Labels of every task (task id -> :func:`label_task` record + witness count)."""
    out = {}
    for t in tasks:
        wit = witnesses_for(t, ws)
        rec = label_task(t, families, wit)
        rec["n_witnesses"] = len(wit)
        rec["expected_status"] = t["expected_status"]
        if rec["label"] != "unknown" and (rec["label"] == "feasible") != (
            t["expected_status"] == "success"
        ):
            rec["reason"] += f" -- CONFLICTS with expected_status {t['expected_status']}"
        out[t["id"]] = rec
    return out
