"""Probe of the thin-web region outside the DOE ranges (FE, no LLM).

    python scripts/bench_probe_thin_web.py --jobs 3 --threads 2

The step-10 ground-truth search kept every parameter inside the DOE ranges
(web_thickness >= 2 mm). Agent studies found 1 mm web designs (CAD minimum)
that beat it. This probe checks whether the region changes the label of the
infeasible task d1 (f1 >= 800 Hz at mass <= 0 %, default envelope): a small
full-factorial set of 1 mm web designs, each with its base thickness raised
until the exact CAD mass just meets the cap (mass <= the default bracket).
FE runs go to DOE set ``gtx`` (DuckDB registry); results to
``runs/bench/thin_web_probe.json``.
"""

import argparse
import itertools
import json
import math
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "bench" / "thin_web_probe.json"
DEFAULT_RUN = "modal-0bb46087782c"


def designs() -> list[dict]:
    """1 mm web, no lip, fillet 3 mm; ribs varied (base thickness set later)."""
    from nvh_agent.surrogate.search import ENVELOPE_FIXED

    out = []
    for rc, rt, rhr in itertools.product((1, 2), (1.5, 2.5), (0.8, 0.95)):
        out.append({**ENVELOPE_FIXED, "base_thickness": 7.0, "web_thickness": 1.0,
                    "rib_count": rc, "rib_thickness": rt, "rib_height_ratio": rhr,
                    "flange_width": 0.0, "fillet_radius": 3.0})  # fmt: skip
    return out


def match_cap(p: dict, cap_kg: float) -> dict:
    """Base thickness (0.01 mm, rounded down) at which the CAD mass just meets the cap."""
    from benchmarks.ground_truth import cad_mass_kg

    m0 = cad_mass_kg(p)
    m1 = cad_mass_kg({**p, "base_thickness": p["base_thickness"] + 0.5})
    slope = (m1 - m0) / 0.5
    bt = math.floor((p["base_thickness"] + (cap_kg * (1 - 1e-4) - m0) / slope) * 100) / 100
    for _ in range(5):
        q = {**p, "base_thickness": round(bt, 2)}
        if cad_mass_kg(q) <= cap_kg:
            return q
        bt -= 0.01
    raise RuntimeError(f"cannot match the mass cap for {p}")


def main() -> None:
    """Build, run, summarise."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--threads", type=int, default=2)
    args = p.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)
    from benchmarks.ground_truth import run_values
    from nvh_agent.agent.verify import open_study_workspace
    from nvh_agent.data.campaign import Task, pending_tasks, run_tasks

    ws = open_study_workspace()
    base = ws.registry.get("run", DEFAULT_RUN)
    cap = float(base["mass_kg"])
    params = [match_cap(d, cap) for d in designs()]
    tasks = [Task("gtx", i, prm) for i, prm in enumerate(params)]
    todo = pending_tasks(tasks)
    if todo:
        run_tasks(todo, jobs=args.jobs, threads=args.threads)
    rows = []
    for t in tasks:
        pt = ws.registry.get("doe_point", f"gtx-{t.index:03d}")
        run = ws.registry.get("run", pt["run_id"]) if pt.get("run_id") else None
        vals = run_values(run) if run else {}
        rows.append({"point": f"gtx-{t.index:03d}", "run_id": pt.get("run_id"),
                     "status": pt.get("status"), "params": t.params,
                     "mass_kg": run and round(float(run["mass_kg"]), 5),
                     "mass_change_pct": run and round(100 * (float(run["mass_kg"]) / cap - 1), 3),
                     "f1_hz": vals.get("f1") and round(vals["f1"], 2)})  # fmt: skip
    ok = [r for r in rows if r["f1_hz"] is not None and r["mass_kg"] <= cap * (1 + 1e-9)]
    best = max(ok, key=lambda r: r["f1_hz"]) if ok else None
    OUT.write_text(json.dumps({"cap_kg": cap, "rows": rows, "best": best}, indent=1),
                   encoding="utf-8")  # fmt: skip
    for r in rows:
        print(r["point"], r["run_id"], r["params"]["rib_count"], r["params"]["rib_thickness"],
              r["params"]["rib_height_ratio"], r["params"]["base_thickness"],
              r["mass_change_pct"], r["f1_hz"])  # fmt: skip
    print("best:", json.dumps(best))


if __name__ == "__main__":
    main()
