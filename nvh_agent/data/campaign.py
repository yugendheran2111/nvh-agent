"""Run DOE points through CAD -> mesh -> modal solve, in parallel, resumable.

Each point is one ``doe_point`` registry record (id ``<set>-<index>``)
holding its parameters, the design / mesh / run ids, ``status`` (``ok`` /
``failed``), the failure stage and reason, and wall times per stage (s).
Failure stages:

- ``cad``: the FreeCAD build raised (invalid or degenerate geometry).
- ``mesh_quality``: the mesh failed the quality gate (problems listed).
- ``mesh``: meshing raised (e.g. bolt holes not found in the mesh).
- ``ccx``: CalculiX failed or its results did not verify.
- ``timeout``: ccx exceeded ``timeout_s``.

Parallelism: ``jobs`` worker processes, each solving with ``threads`` ccx
threads; the workspace solver lock gets ``jobs`` slots so solves overlap.
The raw ``.frd`` is deleted after parsing unless ``keep_frd``.

Resume: points whose ``doe_point`` record is ``ok`` are skipped (``failed``
ones too unless ``retry_failed``); designs, meshes and runs are also cached
by content hash, so an interrupted point restarts cheaply.
"""

from __future__ import annotations

import os
import sys
import time
import traceback
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

#: The campaign's NVH_KEEP_FRD value, restored after a per-task override.
_campaign_keep_frd = os.environ.get("NVH_KEEP_FRD", "1")

#: Environment of each worker process (set before any pipeline call).
_WORKER_ENV_KEYS = (
    "NVH_RUNS_ROOT",
    "NVH_REGISTRY_BACKEND",
    "NVH_CCX_THREADS",
    "NVH_SOLVER_SLOTS",
    "NVH_KEEP_FRD",
    "NVH_DUCKDB_PATH",
)


@dataclass(frozen=True)
class Task:
    """One DOE point to run.

    Attributes:
        set_name: ``train``, ``test`` or a benchmark name.
        index: Point index within the set.
        params: Parameter dict (mm).
        keep_frd: Keep this run's raw ``.frd`` regardless of the campaign setting.

    """

    set_name: str
    index: int
    params: dict[str, Any]
    keep_frd: bool = False

    @property
    def point_id(self) -> str:
        """Registry id of the point, e.g. ``train-007``."""
        from nvh_agent.data.doe import point_id

        return point_id(self.set_name, self.index)


def _classify_solve_error(message: str) -> str:
    """Failure stage of a run_modal error message."""
    return "timeout" if "exceeded timeout_s" in message else "ccx"


def run_point(
    task: Task,
    element_size_mm: float = 3.0,
    n_modes: int = 10,
    timeout_s: float = 300.0,
    ws: Any = None,  # noqa: ANN401 - pipeline.Workspace
) -> dict[str, Any]:
    """Run one point end to end and register its ``doe_point`` record.

    Never raises for engineering failures: they are recorded with stage and
    reason. Unexpected exceptions are recorded too (stage of the step that
    raised, reason = exception type and message).

    Args:
        task: The point.
        element_size_mm: Global element size in mm.
        n_modes: Number of modes.
        timeout_s: ccx timeout in s.
        ws: Workspace (default :func:`nvh_agent.pipeline.open_workspace`).

    Returns:
        The registered record.

    """
    from nvh_agent import pipeline

    ws = ws or pipeline.open_workspace()
    if task.keep_frd:  # read by Workspace.keep_frd at solve time
        os.environ[pipeline.KEEP_FRD_ENV_VAR] = "1"
    times: dict[str, float] = {}
    rec: dict[str, Any] = {
        "set_name": task.set_name,
        "point_index": task.index,
        "params": task.params,
        "design_id": None,
        "mesh_id": None,
        "run_id": None,
        "status": "failed",
        "failure_stage": None,
        "failure_reason": None,
        "worker": f"pid{os.getpid()}",
        "threads": os.environ.get("NVH_CCX_THREADS"),
        "element_size_mm": element_size_mm,
        "n_modes": n_modes,
    }
    t_all = time.perf_counter()
    stage = "cad"
    try:
        t0 = time.perf_counter()
        design = pipeline.build_design(task.params, name=task.point_id, ws=ws)
        times["cad"] = time.perf_counter() - t0
        rec["design_id"] = design["design_id"]
        rec["mass_kg"] = design.get("mass_kg")
        stage = "mesh"
        t0 = time.perf_counter()
        mesh = pipeline.mesh_design(design["design_id"], element_size_mm, ws=ws)
        times["mesh"] = time.perf_counter() - t0
        rec["mesh_id"] = mesh["mesh_id"]
        rec["n_nodes"] = mesh.get("n_nodes")
        if not mesh["passed"]:
            rec["failure_stage"] = "mesh_quality"
            rec["failure_reason"] = "; ".join(mesh.get("problems") or []) or "quality gate"
        else:
            stage = "ccx"
            t0 = time.perf_counter()
            try:
                run = pipeline.run_modal(mesh["mesh_id"], n_modes, timeout_s, ws=ws)
            except pipeline.StageFailedError as exc:
                rec["failure_stage"] = _classify_solve_error(str(exc))
                rec["failure_reason"] = str(exc)[:2000]
            else:
                rec["run_id"] = run["run_id"]
                rec["status"] = "ok"
                rec["f1_hz"] = run["frequencies_hz"][0]
                rec["cached"] = bool(run.get("cached"))
            times["solve"] = time.perf_counter() - t0
    except Exception as exc:  # noqa: BLE001 - every failure is data for the DOE
        rec["failure_stage"] = stage
        rec["failure_reason"] = f"{type(exc).__name__}: {exc}"[:2000]
        rec["traceback"] = traceback.format_exc(limit=6)[-4000:]
    times["total"] = time.perf_counter() - t_all
    rec["time_s"] = {k: round(v, 3) for k, v in times.items()}
    rec["frd_kept"] = bool(rec["run_id"]) and ws.keep_frd
    if task.keep_frd:
        os.environ[pipeline.KEEP_FRD_ENV_VAR] = _campaign_keep_frd
    return ws.registry.register("doe_point", task.point_id, rec)


# ------------------------------------------------------------------ parallel


def _init_worker(env: dict[str, str]) -> None:
    """Process-pool initializer: apply the campaign environment."""
    global _campaign_keep_frd
    os.environ.update(env)
    _campaign_keep_frd = os.environ.get("NVH_KEEP_FRD", "1")


def _work(task: Task, element_size_mm: float, n_modes: int, timeout_s: float) -> dict[str, Any]:
    """Pool entry point (module level so it pickles)."""
    return run_point(task, element_size_mm, n_modes, timeout_s)


def pending_tasks(tasks: Sequence[Task], retry_failed: bool = False) -> list[Task]:
    """Tasks without a finished ``doe_point`` record (resume support).

    Args:
        tasks: All tasks of the campaign.
        retry_failed: Also rerun points recorded as ``failed``.

    Returns:
        Tasks still to run, in the given order.

    """
    from nvh_agent import pipeline

    ws = pipeline.open_workspace()
    done = {
        r["id"]: r.get("status")
        for r in ws.registry.list("doe_point")
        if r.get("status") in ("ok", "failed")
    }
    keep = {"ok"} if retry_failed else {"ok", "failed"}
    return [t for t in tasks if done.get(t.point_id) not in keep]


def _fmt_s(seconds: float) -> str:
    """Seconds as ``1h02m`` / ``3m05s``."""
    seconds = max(0, round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{s:02d}s"


def run_tasks(
    tasks: Sequence[Task],
    jobs: int = 1,
    threads: int = 5,
    keep_frd: bool = False,
    element_size_mm: float = 3.0,
    n_modes: int = 10,
    timeout_s: float = 300.0,
    progress: Callable[[str], None] | None = print,
) -> dict[str, Any]:
    """Run tasks with ``jobs`` worker processes and report progress + ETA.

    The workspace and registry backend come from the environment
    (``NVH_RUNS_ROOT``, ``NVH_REGISTRY_BACKEND``), which the workers inherit.

    Args:
        tasks: Points to run (already filtered for resume).
        jobs: Worker processes (= concurrent ccx solves).
        threads: ccx threads per job.
        keep_frd: Keep the raw ``.frd`` files.
        element_size_mm: Global element size in mm.
        n_modes: Number of modes.
        timeout_s: ccx timeout per run in s.
        progress: Line printer (None = silent).

    Returns:
        ``wall_s``, ``n_ok``, ``n_failed``, ``designs_per_hour`` and the records.

    """
    env = {k: os.environ[k] for k in _WORKER_ENV_KEYS if k in os.environ}
    env.update(
        NVH_CCX_THREADS=str(threads),
        NVH_SOLVER_SLOTS=str(jobs),
        NVH_KEEP_FRD="1" if keep_frd else "0",
    )
    say = progress or (lambda _line: None)
    records: list[dict[str, Any]] = []
    t_start = time.perf_counter()
    n = len(tasks)
    if n == 0:
        return {"wall_s": 0.0, "n_ok": 0, "n_failed": 0, "designs_per_hour": None, "records": []}
    say(f"running {n} points: {jobs} job(s) x {threads} ccx thread(s), keep_frd={keep_frd}")
    pool = ProcessPoolExecutor(
        max_workers=jobs, mp_context=get_context("spawn"), initializer=_init_worker, initargs=(env,)
    )
    futures: dict[Future, Task] = {}
    queue = list(tasks)
    try:
        while queue or futures:
            while queue and len(futures) < jobs:
                task = queue.pop(0)
                futures[pool.submit(_work, task, element_size_mm, n_modes, timeout_s)] = task
            done, _ = wait(futures, return_when=FIRST_COMPLETED)
            for fut in done:
                task = futures.pop(fut)
                try:
                    rec = fut.result()
                except Exception as exc:  # noqa: BLE001 - worker crash: record and go on
                    rec = {
                        "id": task.point_id,
                        "status": "failed",
                        "failure_stage": "worker",
                        "failure_reason": f"{type(exc).__name__}: {exc}",
                        "time_s": {},
                    }
                records.append(rec)
                k = len(records)
                elapsed = time.perf_counter() - t_start
                eta = elapsed / k * (n - k)
                if rec["status"] == "ok":
                    what = f"ok  f1 = {rec.get('f1_hz', float('nan')):8.2f} Hz"
                else:
                    reason = (rec.get("failure_reason") or "")[:70]
                    what = f"FAILED [{rec.get('failure_stage')}] {reason}"
                t_pt = rec.get("time_s", {}).get("total", float("nan"))
                say(
                    f"[{k:3d}/{n}] {rec['id']:<10} {what}  ({t_pt:5.1f} s)  "
                    f"elapsed {_fmt_s(elapsed)}  ETA {_fmt_s(eta)}"
                )
    except KeyboardInterrupt:
        say("interrupted: finished points are saved; rerun the same command to resume")
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    wall = time.perf_counter() - t_start
    n_ok = sum(r["status"] == "ok" for r in records)
    return {
        "wall_s": wall,
        "n_ok": n_ok,
        "n_failed": len(records) - n_ok,
        "designs_per_hour": 3600.0 * len(records) / wall if wall > 0 else None,
        "records": records,
    }


def select_frd_subset(records: Sequence[dict[str, Any]], n: int = 10) -> list[str]:
    """Pick ``n`` finished points that span the design space, for keeping the ``.frd``.

    First the extremes: lowest / highest mass, lowest / highest f1 and lowest /
    highest f1 per mass; then greedy maximin in the normalised parameter space
    until ``n`` points are chosen.

    Args:
        records: ``doe_point`` records with ``status == "ok"`` (``mass_kg``,
            ``f1_hz``, ``params``).
        n: Number of points.

    Returns:
        Point ids, extremes first.

    """
    import numpy as np

    from nvh_agent.data.doe import normalize

    ok = [r for r in records if r.get("status") == "ok" and r.get("mass_kg") and r.get("f1_hz")]
    if not ok:
        return []
    mass = np.array([r["mass_kg"] for r in ok])
    f1 = np.array([r["f1_hz"] for r in ok])
    chosen: list[int] = []
    for key in (mass, f1, f1 / mass):
        for k in (int(np.argmin(key)), int(np.argmax(key))):
            if k not in chosen:
                chosen.append(k)
    x = np.array([normalize(r["params"]) for r in ok])
    dist = np.min(np.linalg.norm(x[:, None] - x[chosen][None], axis=2), axis=1)
    while len(chosen) < min(n, len(ok)):
        dist[chosen] = -1.0
        k = int(np.argmax(dist))
        chosen.append(k)
        dist = np.minimum(dist, np.linalg.norm(x - x[k], axis=1))
    return [ok[k]["id"] for k in chosen[:n]]


def keep_frd_for(point_ids: Sequence[str], threads: int = 5) -> list[dict[str, Any]]:
    """Re-solve finished points with the raw ``.frd`` kept (bypassing the run cache).

    The new solve overwrites the run folder; its frequencies are compared with
    the registered ones (``reproduced`` = bit-identical). The run record is
    not changed; the ``doe_point`` record gets ``frd_kept`` and ``frd_path``.

    Args:
        point_ids: ``doe_point`` ids with status ``ok``.
        threads: ccx threads.

    Returns:
        One dict per point: id, run_id, frd_path, reproduced, max_rel_diff.

    """
    from nvh_agent import pipeline
    from nvh_agent.post.mac import run_sensor_shapes
    from nvh_agent.post.modes import label_run
    from nvh_agent.solver import modal

    ws = pipeline.open_workspace()
    out = []
    for pid in point_ids:
        pt = ws.registry.get("doe_point", pid)
        run = ws.registry.get("run", pt["run_id"])
        mesh = ws.registry.get("mesh", pt["mesh_id"])
        with pipeline.SlotLock(ws.solver_lock, ws.solver_slots, None):
            res = modal.run_modal(
                mesh["deck_path"],
                run["n_modes"],
                runs_root=ws.dir("run"),
                threads=threads,
                use_cache=False,
                check=True,
                keep_frd=True,
            )
        label_run(res)
        run_sensor_shapes(res.run_dir)
        old = run["frequencies_hz"]
        diff = max(abs(a - b) / b for a, b in zip(res.frequencies, old, strict=True))
        row = {
            "id": pid,
            "run_id": res.run_id,
            "frd_path": str(res.frd_path),
            "reproduced": [float(f) for f in res.frequencies] == old,
            "max_rel_diff": diff,
        }
        ws.registry.register("doe_point", pid, {"frd_kept": True, "frd_path": row["frd_path"]})
        out.append(row)
    return out


def disk_usage(paths: Sequence[str | Path]) -> dict[str, int]:
    """Bytes on disk below each path, counting hard-linked files only once.

    Files are de-duplicated by (device, inode) across all paths, in order: a
    deck hard-linked into a run folder counts for the first path that holds it.

    Args:
        paths: Folders (missing ones count 0).

    Returns:
        Path string -> bytes.

    """
    seen: set[tuple[int, int]] = set()
    out = {}
    for path in paths:
        total = 0
        p = Path(path)
        for f in p.rglob("*") if p.exists() else []:
            if not f.is_file():
                continue
            st = f.stat()
            key = (st.st_dev, st.st_ino)
            if st.st_ino and key in seen:
                continue
            seen.add(key)
            total += st.st_size
        out[str(path)] = total
    return out


if __name__ == "__main__":  # pragma: no cover - guard for spawn
    sys.exit("use scripts/run_doe.py")
