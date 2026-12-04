"""FE check of the step-5 target with only base_thickness changed (envelope kept).

The step-7 elasticities rank base_thickness as the lightest lever for f1. This
runs the default bracket with base_thickness 4.7 and 5.0 mm through
evaluate_design against {"f1_min_hz": 320, "mass_increase_max_pct": 15} with
the default run (ref-000) as baseline, in the DOE workspace (cached runs are
reused). Writes runs/doe/step5_check.json.

    python scripts/check_step5_target.py
"""

import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TARGETS = {"f1_min_hz": 320, "mass_increase_max_pct": 15}
BASELINE_RUN = "modal-0bb46087782c"  # ref-000, the default bracket


def main() -> None:
    """Evaluate the two designs and save the verdicts."""
    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    from nvh_agent import pipeline

    rows = []
    for tb in (4.7, 5.0):
        out = pipeline.evaluate_design(
            {"base_thickness": tb},
            targets=TARGETS,
            baseline_run_id=BASELINE_RUN,
            name=f"check base_thickness {tb}",
        )
        crit = {c["name"]: c for c in out["evaluation"]["criteria"]}
        rows.append(
            {
                "base_thickness_mm": tb,
                "run_id": out["run_id"],
                "f1_hz": out["frequencies_hz"][0],
                "mass_kg": out["mass_kg"],
                "mass_increase_pct": crit["mass_increase_max_pct"]["value"],
                "passed": out["passed"],
                "labels_1_4": out["mode_labels"][:4],
            }
        )
    path = REPO / "runs" / "doe" / "step5_check.json"
    path.write_text(
        json.dumps({"targets": TARGETS, "baseline": BASELINE_RUN, "rows": rows}, indent=1)
    )
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
