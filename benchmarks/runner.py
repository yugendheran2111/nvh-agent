"""Benchmark runs: agent studies per (task, model, repetition) and the baseline optimiser.

Results are appended to a JSON-lines file (``runs/bench/results.jsonl`` by
default), one record per attempt, with the study's measurements and the
checker's grade. Runs are sequential (Pro plan limits). ``--resume`` skips
every (task, model, repetition) that already has a *complete* record; an
attempt that ended on a plan / rate limit or an infrastructure error (MCP
servers did not start, CLI failure) is not complete and runs again. A plan
limit stops the series at once (no retry loop).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "runs" / "bench" / "results.jsonl"
INFRA_ERRORS = ("rate limit", "ServerStartError", "CLINotFoundError", "CLIConnectionError",
                "ProcessError", "CLIJSONDecodeError")  # fmt: skip
BASELINE_MODEL = "baseline-optimizer"


@dataclass(frozen=True)
class Key:
    """One attempt: task, model (or the baseline optimiser) and repetition (1-based)."""

    task_id: str
    model: str
    rep: int

    def as_id(self) -> str:
        """``task|model|rep``."""
        return f"{self.task_id}|{self.model}|{self.rep}"


def plan(tasks: Sequence[Mapping[str, Any]], models: Sequence[str], reps: int) -> list[Key]:
    """All attempts, task-major (every model and repetition of a task together)."""
    return [Key(t["id"], m, r) for t in tasks for r in range(1, reps + 1) for m in models]


def is_complete(record: Mapping[str, Any]) -> bool:
    """A record counts as done unless it ended on a plan limit or an infrastructure error."""
    err = str(record.get("error") or "")
    return not any(e in err for e in INFRA_ERRORS)


def read_results(path: Path = RESULTS) -> list[dict[str, Any]]:
    """All records (later records of the same key replace earlier ones)."""
    if not path.is_file():
        return []
    latest: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            latest[rec["key"]] = rec
    return list(latest.values())


def pending(keys: Iterable[Key], records: Sequence[Mapping[str, Any]], resume: bool) -> list[Key]:
    """Keys still to run (all of them without ``resume``)."""
    done = {r["key"] for r in records if is_complete(r)} if resume else set()
    return [k for k in keys if k.as_id() not in done]


def append_result(record: Mapping[str, Any], path: Path = RESULTS) -> None:
    """Append one record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str) + "\n")


def short_model(model: str) -> str:
    """``claude-opus-5-5`` -> ``opus``."""
    for name in ("opus", "sonnet", "haiku", "fable"):
        if name in model:
            return name
    return model.replace("/", "-")


def study_config(
    task: Mapping[str, Any], model: str, rep: int, max_cost: float, auth: str = "login"
) -> Any:  # noqa: ANN401 - StudyConfig
    """StudyConfig of one agent attempt (targets and envelope given explicitly)."""
    from nvh_agent.agent.config import StudyConfig

    sid = f"bench-{task['id']}-{short_model(model)}-r{rep}-{datetime.now():%m%d%H%M%S}"
    return StudyConfig(request=task["request"], model=model, auth=auth,
                       solver_budget=int(task["solver_budget"]), max_cost_usd=max_cost,
                       targets=dict(task["targets"]),
                       fixed={k: float(v) for k, v in task["envelope"].items()},
                       baseline_run_id=task["baseline_run_id"], study_id=sid,
                       min_wall_mm=task.get("min_wall_mm"))  # fmt: skip


def run_agent_attempt(
    task: Mapping[str, Any],
    label: Mapping[str, Any],
    key: Key,
    max_cost: float,
    run_study: Callable[..., Any],
    access: tuple[Any, Any, Any],
    auth: str = "login",
) -> dict[str, Any]:
    """One agent study plus its grade, as a result record."""
    import asyncio

    from benchmarks.checker import Attempt, grade

    cfg = study_config(task, key.model, key.rep, max_cost, auth)
    res = asyncio.run(run_study(cfg))
    study = json.loads((Path(res.study_dir) / "study.json").read_text(encoding="utf-8"))
    att = Attempt(answer=res.answer, study_runs=list(res.study_runs), fe_calls=res.solver_runs,
                  guard_log=study.get("guard_log", []), error=res.error)  # fmt: skip
    g = grade(task, label, att, *access)
    u = res.usage or {}
    return {
        "key": key.as_id(), "task_id": key.task_id, "group": task["group"], "model": key.model,
        "rep": key.rep, "study_id": res.study_id, "finished": datetime.now().isoformat(),
        "status": res.status, "verified_status_harness": res.verified_status,
        "turns": res.turns, "tool_calls": res.tool_calls, "denied_calls": res.denied_calls,
        "fe_runs": res.solver_runs, "new_solves": res.new_solves,
        "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
        "cache_read_tokens": u.get("cache_read_tokens"),
        "cache_creation_tokens": u.get("cache_creation_tokens"),
        "cost_usd": res.cost_usd, "wall_time_s": res.wall_time_s, "error": res.error,
        "study_dir": res.study_dir, "grade": g.to_dict(),
    }  # fmt: skip


def regrade_agent_record(
    record: Mapping[str, Any],
    task: Mapping[str, Any],
    label: Mapping[str, Any],
    access: tuple[Any, Any, Any],
    studies_dir: Path | None = None,
) -> dict[str, Any]:
    """Grade an agent record again from its saved study.json (no model call, no FE)."""
    from benchmarks.checker import Attempt, grade
    from nvh_agent.agent.config import STUDIES_DIR

    sdir = Path(record.get("study_dir") or (studies_dir or STUDIES_DIR) / record["study_id"])
    study = json.loads((sdir / "study.json").read_text(encoding="utf-8"))
    att = Attempt(answer=study.get("answer"), study_runs=list(study.get("study_runs") or []),
                  fe_calls=int(study.get("solver_runs") or 0),
                  guard_log=study.get("guard_log", []), error=study.get("error"))  # fmt: skip
    return {**record, "study_dir": str(sdir), "grade": grade(task, label, att, *access).to_dict(),
            "regraded": datetime.now().isoformat()}  # fmt: skip


def run_baseline_attempt(
    task: Mapping[str, Any],
    label: Mapping[str, Any],
    tools: Any,  # noqa: ANN401 - baseline_optimizer.Tools
    access: tuple[Any, Any, Any],
) -> dict[str, Any]:
    """One baseline-optimiser run plus its grade, as a result record."""
    from benchmarks.baseline_optimizer import optimise
    from benchmarks.checker import Attempt, grade

    out = optimise(task, tools)
    att = Attempt(answer=out.answer, study_runs=out.study_runs, fe_calls=out.fe_calls,
                  error=out.error)  # fmt: skip
    g = grade(task, label, att, *access)
    key = Key(task["id"], BASELINE_MODEL, 1)
    return {
        "key": key.as_id(), "task_id": task["id"], "group": task["group"],
        "model": BASELINE_MODEL, "rep": 1, "finished": datetime.now().isoformat(),
        "status": (out.answer or {}).get("status"), "fe_runs": out.fe_calls,
        "wall_time_s": out.wall_time_s, "error": out.error, "log": out.log,
        "answer": out.answer, "study_runs": list(out.study_runs), "grade": g.to_dict(),
    }  # fmt: skip


def regrade_baseline_record(
    record: Mapping[str, Any],
    task: Mapping[str, Any],
    label: Mapping[str, Any],
    access: tuple[Any, Any, Any],
) -> dict[str, Any]:
    """Grade a baseline-optimiser record again from its stored answer (no FE)."""
    from benchmarks.checker import Attempt, grade

    if "answer" not in record:
        raise ValueError(f"{record['key']}: no stored answer (rerun --baseline)")
    att = Attempt(answer=record["answer"], study_runs=list(record.get("study_runs") or []),
                  fe_calls=int(record.get("fe_runs") or 0), error=record.get("error"))  # fmt: skip
    return {**record, "grade": grade(task, label, att, *access).to_dict(),
            "regraded": datetime.now().isoformat()}  # fmt: skip
