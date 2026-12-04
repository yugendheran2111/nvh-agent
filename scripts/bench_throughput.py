"""Throughput benchmark before the DOE campaign: parallel strategies and disk per run.

    python scripts/bench_throughput.py [--out runs/throughput_bench]

Runs the same 6 designs (uniform random DOE points, seed 4242) from a fresh
workspace per strategy (CAD + mesh + ccx + post, 3.0 mm, 10 modes, DuckDB
registry): 1 job x 5 threads keeping the .frd (also the overhead / disk
reference), then 1x5, 2x2, 2x3, 3x1 and 3x2 with the .frd deleted. Reports
wall time, designs/hour, per-stage times (s), post-solve overhead (pipeline
solve time - ccx wall time) and disk per run. Writes <out>/summary.json.
"""

import argparse
import json
import os
import shutil
import statistics
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STRATEGIES = [
    (1, 5, True),
    (1, 5, False),
    (2, 2, False),
    (2, 3, False),
    (3, 1, False),
    (3, 2, False),
]


def bench(out: Path, n_designs: int, strategies: list[tuple[int, int, bool]]) -> list[dict]:
    """Run every strategy in its own fresh workspace and collect the numbers."""
    from nvh_agent.data.campaign import Task, disk_usage, run_tasks
    from nvh_agent.data.doe import sample_test
    from nvh_agent.data.duckdb_registry import DuckDbRegistry

    points = sample_test(n_designs, seed=4242).points
    rows = []
    for jobs, threads, keep in strategies:
        name = f"{jobs}x{threads}" + ("_keepfrd" if keep else "")
        root = out / name
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        os.environ["NVH_RUNS_ROOT"] = str(root)
        os.environ["NVH_REGISTRY_BACKEND"] = "duckdb"
        tasks = [Task("bench", i, p) for i, p in enumerate(points)]
        res = run_tasks(tasks, jobs=jobs, threads=threads, keep_frd=keep)
        reg = DuckDbRegistry(root)
        runs = reg.query("SELECT * FROM runs WHERE status = 'ok'")
        pts = reg.query("SELECT * FROM doe_points")
        ok = pts[pts["status"] == "ok"].merge(
            runs[["id", "solve_time_s", "post_time_s", "n_nodes"]], left_on="run_id", right_on="id"
        )
        overhead = (ok["solve_time_s_x"] - ok["solve_time_s_y"]).tolist()  # pipeline - ccx
        sizes = disk_usage([root / k for k in ("designs", "meshes", "runs")])
        disk = {Path(k).name: v for k, v in sizes.items()}
        n_ok = res["n_ok"]
        rows.append(
            {
                "strategy": name,
                "jobs": jobs,
                "threads": threads,
                "keep_frd": keep,
                "n_designs": len(tasks),
                "n_ok": n_ok,
                "n_failed": res["n_failed"],
                "failures": [
                    (r["id"], r.get("failure_stage"), (r.get("failure_reason") or "")[:200])
                    for r in res["records"]
                    if r["status"] != "ok"
                ],
                "wall_s": round(res["wall_s"], 1),
                "designs_per_hour": round(res["designs_per_hour"], 1),
                "n_nodes": ok["n_nodes"].tolist(),
                "mean_s": {
                    "cad": round(float(ok["cad_time_s"].mean()), 2),
                    "mesh": round(float(ok["mesh_time_s"].mean()), 2),
                    "ccx": round(float(ok["solve_time_s_y"].mean()), 2),
                    "pipeline_solve": round(float(ok["solve_time_s_x"].mean()), 2),
                    "post_overhead": round(statistics.mean(overhead), 2),
                    "label_and_sensors": round(float(ok["post_time_s"].mean()), 2),
                    "point_total": round(float(ok["total_time_s"].mean()), 2),
                },
                "disk_bytes_per_ok_run": {k: int(v / max(n_ok, 1)) for k, v in disk.items()},
                "disk_mb_per_ok_run_total": round(sum(disk.values()) / max(n_ok, 1) / 1e6, 2),
                "duckdb_bytes": reg.db_path.stat().st_size,
            }
        )
        print(json.dumps(rows[-1], indent=1), flush=True)
    return rows


def main() -> None:
    """Parse arguments, run the benchmark and save the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "runs" / "throughput_bench")
    parser.add_argument("--n", type=int, default=6)
    parser.add_argument(
        "--only", nargs="*", default=None, help="strategy names, e.g. 1x5_keepfrd 2x3"
    )
    args = parser.parse_args()
    strategies = STRATEGIES
    if args.only:
        names = {f"{j}x{t}" + ("_keepfrd" if k else ""): (j, t, k) for j, t, k in STRATEGIES}
        strategies = [names[n] for n in args.only]
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    rows = bench(out, args.n, strategies)
    summary = {
        "date": time.strftime("%Y-%m-%d"),
        "total_bench_s": round(time.perf_counter() - t0),
        "strategies": rows,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"wrote {out / 'summary.json'}")


if __name__ == "__main__":
    main()
