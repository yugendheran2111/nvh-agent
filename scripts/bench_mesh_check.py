"""Mesh convergence of selected benchmark designs (FE, no LLM).

    python scripts/bench_mesh_check.py modal-4c9b7d10ffce --sizes 3.0 2.0 1.5

Re-solves the design of every given run at finer global element sizes (same
CAD, 10 modes, steel) and writes f1-f6, mass and node counts per size to
``runs/bench/mesh_check.json``. Used for designs outside the DOE parameter
ranges (for example a 1 mm web meshed at the 3 mm production size), where
the production mesh may put only one element through the thickness.
"""

import argparse
import json
import os
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "bench" / "mesh_check.json"


def main() -> None:
    """Solve every run's design at every size."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("run_ids", nargs="+")
    p.add_argument("--sizes", nargs="+", type=float, default=[3.0, 2.0, 1.5])
    p.add_argument("--timeout", type=float, default=3600.0)
    args = p.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)
    from nvh_agent import pipeline
    from nvh_agent.agent.verify import open_study_workspace

    ws = open_study_workspace()
    out = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
    for rid in args.run_ids:
        run = ws.registry.get("run", rid)
        params = ws.registry.get("design", run["design_id"])["params"]
        rows = out.setdefault(rid, {"design_id": run["design_id"], "params": params, "sizes": {}})
        for size in args.sizes:
            t0 = time.perf_counter()
            res = pipeline.evaluate_design(params, element_size_mm=size, timeout_s=args.timeout,
                                           ws=ws)  # fmt: skip
            rows["sizes"][f"{size:g}"] = {
                "run_id": res["run_id"],
                "f1_f6_hz": [round(f, 2) for f in res["frequencies_hz"][:6]],
                "mass_kg": res.get("mass_kg"),
                "nodes": res["mesh"]["n_nodes"],
                "elements": res["mesh"]["n_elements"],
                "labels_1_6": res["mode_labels"][:6],
                "cached_run": res["cached"]["run"],
                "ccx_wall_s": res["solver"]["wall_time_s"],
                "wall_s": round(time.perf_counter() - t0, 1),
            }
            OUT.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
            print(rid, size, json.dumps(rows["sizes"][f"{size:g}"]), flush=True)


if __name__ == "__main__":
    main()
