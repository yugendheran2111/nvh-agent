"""Export the measured default-bracket baseline for the nvh://results/baseline resource.

Reads the step-4 default run (labelled in step 5) and writes
nvh_agent/data/baseline_default.json. Run after scripts/demo_report.py:
    python scripts/export_baseline.py [--modal runs/modal_demo]
"""

import argparse
import json
import subprocess
from pathlib import Path

from nvh_agent.knowledge import BASELINE_JSON
from nvh_agent.post.run_data import load_run


def main() -> None:
    """Write the baseline snapshot."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modal", type=Path, default=Path("runs/modal_demo"))
    args = parser.parse_args()
    variants = json.loads((args.modal / "bracket_variants.json").read_text())
    default = next(v for v in variants if v["variant"] == "default")
    run = load_run(args.modal / "runs" / default["run_id"])
    if not run.mode_labels:
        raise SystemExit("run has no mode labels: run scripts/demo_report.py first")
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    data = {
        "description": "default bracket (BracketParams defaults), C3D10 3.0 mm, steel, "
        "bolt holes fixed; measured, see CLAUDE.md Results log",
        "run_id": run.run_id,
        "exported_at_commit": commit,
        "params": run.meta["design"],
        "mass_kg": round(1000 * run.mass_ccx_t, 5),
        "n_nodes": run.meta["n_nodes"],
        "modes": [
            {
                "mode": lab["mode"],
                "frequency_hz": round(lab["frequency_hz"], 2),
                "label": lab["label"],
                "eff_mass_pct_xyz": [round(v, 1) for v in lab["eff_mass_pct"]],
                "flexing_member": lab["flexing_member"],
            }
            for lab in run.mode_labels
        ],
        "note": "run evaluate_design with {} (default params) to get this run_id into the "
        "registry as a baseline_run_id (it is cached by content hash)",
    }
    BASELINE_JSON.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {BASELINE_JSON}")


if __name__ == "__main__":
    main()
