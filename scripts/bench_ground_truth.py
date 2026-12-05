"""FE ground truth for the step-10 benchmark (no LLM; resumable).

    python scripts/bench_ground_truth.py --jobs 3 --threads 2         # search (FE)
    python scripts/bench_ground_truth.py --plan-only                  # first batches, no FE
    python scripts/bench_ground_truth.py --label                      # label the task suite

Search: :mod:`benchmarks.ground_truth` for every family in :data:`FAMILIES`
(about 57 FE runs, DOE runner, set ``gt``, DuckDB registry). State:
``runs/bench/ground_truth_state.json``; results: ``runs/bench/ground_truth_search.json``
and the ``families`` section of ``benchmarks/ground_truth.yaml``.

Label: every task in ``benchmarks/tasks/*.yaml`` gets a feasibility label
(:func:`benchmarks.tasks.label_task`) from the family results and from the FE
witnesses in the registry; written to the ``tasks`` section of the same YAML.
"""

import argparse
import json
import os
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATE = REPO / "runs" / "bench" / "ground_truth_state.json"
SEARCH_OUT = REPO / "runs" / "bench" / "ground_truth_search.json"
GT_YAML = REPO / "benchmarks" / "ground_truth.yaml"
DEFAULT_RUN = "modal-0bb46087782c"
#: DOE designs used as start points of group-e tasks (train set, see docs/benchmark.md).
DOE_STARTS = ("train-180", "train-232")


def families(registry: object) -> list:
    """The target families (envelopes from the registry)."""
    from benchmarks.ground_truth import Family
    from benchmarks.tasks import envelope_of
    from nvh_agent.surrogate.search import ENVELOPE_FIXED

    env = dict(ENVELOPE_FIXED)
    base = registry.get("run", DEFAULT_RUN)
    from benchmarks.ground_truth import run_values

    torsion = round(0.9 * run_values(base)["torsion_z_1"], 2)
    out = [
        Family("gt-f1-m0", "f1", DEFAULT_RUN, env, 0.0, fe_budget=12,
               description="max f1, mass <= 0 %, default envelope"),
        Family("gt-f1-m15", "f1", DEFAULT_RUN, env, 15.0, fe_budget=9,
               description="max f1, mass <= +15 %, default envelope"),
        Family("gt-f1-m0-torsion", "f1", DEFAULT_RUN, env, 0.0, {"torsion_z_1": torsion},
               fe_budget=9, description="max f1, mass <= 0 %, torsion_z_1 >= 90 % of baseline"),
        Family("gt-f3-m0", "f3", DEFAULT_RUN, env, 0.0, fe_budget=9,
               description="max f3 (by index), mass <= 0 %, default envelope"),
    ]  # fmt: skip
    for dom, tag, what in (
        ("cad", "cad", "full CAD ranges"),
        ("cad_min2", "min2", "CAD ranges, walls >= 2 mm"),
    ):
        for pct in (0.0, 15.0):
            out.append(Family(f"gt-{tag}-f1-m{pct:g}", "f1", DEFAULT_RUN, env, pct, fe_budget=9,
                              description=f"max f1, mass <= {pct:+g} %, default envelope, {what}",
                              domain=dom))  # fmt: skip
    for pid in DOE_STARTS:
        point = registry.get("doe_point", pid)
        out.append(Family(f"gt-{pid}-f1-m0", "f1", point["run_id"],
                          envelope_of(point["params"]), 0.0, fe_budget=9,
                          description=f"max f1, mass <= 0 % vs {pid}, its envelope"))  # fmt: skip
    return out


def run_sources(registry: object) -> dict[str, str]:
    """Where each FE run came from: DOE set (``gt``, ``train``, ...), agent study or baseline."""
    out = {}
    for pt in registry.list("doe_point"):
        if pt.get("run_id"):
            out.setdefault(pt["run_id"], f"doe set {pt.get('set') or pt['id'].split('-')[0]}")
    results = REPO / "runs" / "bench" / "results.jsonl"
    if results.is_file():
        for line in results.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            study = Path(rec.get("study_dir") or "") / "study.json"
            runs = []
            if rec.get("study_dir") and study.is_file():
                runs = json.loads(study.read_text(encoding="utf-8")).get("study_runs") or []
            elif rec.get("model") == "baseline-optimizer":
                runs = [r for r in json.dumps(rec.get("log")).split('"') if r.startswith("modal-")]
            for r in runs:
                out.setdefault(r, f"{rec['model']} {rec['task_id']} r{rec['rep']}")
    for d in (REPO / "runs" / "studies").glob("study-*/study.json"):
        for r in json.loads(d.read_text(encoding="utf-8")).get("study_runs") or []:
            out.setdefault(r, f"step-9 {d.parent.name}")
    return out


def best_over_all_runs(fams: list, registry: object) -> dict[str, dict | None]:
    """Best feasible FE run of every family over the whole registry, with its source."""
    from benchmarks import ground_truth as gt

    src = run_sources(registry)
    out = {}
    for fam in fams:
        base_mass = float(registry.get("run", fam.baseline_run_id)["mass_kg"])
        cap = gt.mass_cap(base_mass, fam.mass_increase_max_pct)
        pts = gt.envelope_points(registry, fam.fixed)
        best = gt.best_feasible(pts, fam, cap)
        out[fam.name] = (
            None
            if best is None
            else {
                "run_id": best.run_id,
                "value_hz": round(best.values[fam.objective], 2),
                "mass_kg": round(best.mass_kg, 5),
                "mass_change_pct": round(100 * (best.mass_kg / base_mass - 1), 2),
                "f1_f6_hz": [round(best.values[f"f{i}"], 2) for i in range(1, 7)],
                "params": best.params,
                "source": src.get(best.run_id, "other (MCP / earlier step)"),
                "n_points": len(pts),
            }
        )
    return out


def main() -> None:
    """Search and / or label."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--only", nargs="+", help="family name(s)")
    p.add_argument("--plan-only", action="store_true")
    p.add_argument("--label", action="store_true", help="label the tasks (no search)")
    p.add_argument("--label-all", action="store_true",
                   help="family bests over every FE run in the registry (search, DOE, baseline "
                        "and agent studies), then label the tasks against them")  # fmt: skip
    args = p.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import yaml

    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)
    from benchmarks import ground_truth as gt
    from benchmarks.tasks import label_tasks, load_tasks
    from nvh_agent.agent.verify import open_study_workspace
    from nvh_agent.data.campaign import Task, pending_tasks, run_tasks
    from nvh_agent.surrogate import service

    ws = open_study_workspace()
    reg = ws.registry
    data = yaml.safe_load(GT_YAML.read_text(encoding="utf-8")) if GT_YAML.is_file() else {}
    data = data or {}

    if args.label_all:
        best_all = best_over_all_runs(families(reg), reg)
        for name, rec in best_all.items():
            data.setdefault("families", {}).setdefault(name, {})["best_all_runs"] = rec
            search_best = data["families"][name].get("best", {}).get("value_hz")
            print(f"{name:<24} search {search_best} Hz -> all runs {rec and rec['value_hz']} Hz "
                  f"({rec and rec['source']})")  # fmt: skip
    if args.label or args.label_all:
        results = data.get("families", {})
        if args.label_all:  # label against the best of every FE run, not only the search
            results = {n: {**f, "best": f.get("best_all_runs") or f.get("best")}
                       for n, f in results.items()}  # fmt: skip
        data["tasks"] = label_tasks(load_tasks(), results, ws)
        GT_YAML.write_text(yaml.safe_dump(data, sort_keys=False, width=100), encoding="utf-8")
        for tid, lab in data["tasks"].items():
            print(f"{tid:<28} {lab['label']:<10} {lab['reason']}")
        return

    sur = service.get_surrogate()
    fams = [f for f in families(reg) if not args.only or f.name in args.only]
    if args.plan_only:
        import numpy as np

        for fam in fams:
            base_mass = float(reg.get("run", fam.baseline_run_id)["mass_kg"])
            cap = gt.mass_cap(base_mass, fam.mass_increase_max_pct)
            pts = gt.envelope_points(reg, fam.fixed)
            t0 = time.perf_counter()
            batch = gt.plan_batch(fam, pts, cap, sur, 1.0, np.random.default_rng(0),
                                  gt.candidates_for(fam.fixed, fam.domain))  # fmt: skip
            print(f"{fam.name}: {len(pts)} points, cap {cap:.5f} kg, planned in "
                  f"{time.perf_counter() - t0:.1f} s:")  # fmt: skip
            for q in batch:
                print("   ", json.dumps(q))
        return

    state = gt.SearchState.load(STATE)

    def run_batch(items: list) -> None:
        tasks = pending_tasks([Task("gt", i, prm) for i, prm in items])
        if tasks:
            run_tasks(tasks, jobs=args.jobs, threads=args.threads)

    out = json.loads(SEARCH_OUT.read_text()) if SEARCH_OUT.is_file() else {}
    t_all = time.perf_counter()
    for fam in fams:
        t0 = time.perf_counter()
        base_mass = float(reg.get("run", fam.baseline_run_id)["mass_kg"])
        res = gt.run_family(fam, state, STATE, run_batch, reg, sur, base_mass)
        res["wall_s"] = round(time.perf_counter() - t0, 1)
        out[fam.name] = res
        SEARCH_OUT.parent.mkdir(parents=True, exist_ok=True)
        SEARCH_OUT.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        data.setdefault("families", {})[fam.name] = {
            k: res[k] for k in ("family", "baseline_mass_kg", "mass_cap_kg", "start", "best",
                                "history", "fe_points_added")
        }  # fmt: skip
        GT_YAML.write_text(yaml.safe_dump(data, sort_keys=False, width=100), encoding="utf-8")
        best = res["best"] or {}
        print(f"== {fam.name}: best {best.get('value_hz')} Hz at {best.get('mass_change_pct')} % "
              f"({best.get('run_id')}), {res['wall_s']} s")  # fmt: skip
    print(f"total {time.perf_counter() - t_all:.0f} s")


if __name__ == "__main__":
    main()
