"""Post-processing demo: mode labels, MAC tracking, targets and HTML report.

Uses the modal runs of scripts/demo_modal.py (no new solver runs):
    python scripts/demo_report.py [--modal runs/modal_demo] [--out runs/report_demo]

Writes to the output directory:
    report.html          default (baseline) vs thick_wall_4_ribs, self-contained
    img/                 mode-shape PNGs, mode-1 GIF, MAC heatmap, bar chart
    summary.json         labels, MAC matrix, tracked pairs, target evaluation
    labels.json          mode labels of all four variants
    mac_vs_default.json  sensor-grid MAC of every variant vs the default bracket
and docs/img/: frequency_variants.png, default_mode1.gif, mac_default_vs_thick.png,
{default,no_ribs_no_lip}_mode{1,3}.png (figures of docs/insights.md).
The labels are also stored in each run's result.json (field mode_labels).
"""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from nvh_agent.post.mac import mac_matrix, sample_shapes, sensor_grid, track_modes
from nvh_agent.post.mode_plots import plot_frequency_bars, render_mode_shape
from nvh_agent.post.modes import label_run
from nvh_agent.post.report import make_report
from nvh_agent.post.run_data import load_run_modes

TARGETS = {"f1_min_hz": 320, "mass_increase_max_pct": 15}
BASELINE, VARIANT = "default", "thick_wall_4_ribs"
N_MODES = 6
DOCS_IMG = Path("docs/img")


def main() -> None:
    """Label all variants, compare them with the default and write the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modal", type=Path, default=Path("runs/modal_demo"))
    parser.add_argument("--out", type=Path, default=Path("runs/report_demo"))
    args = parser.parse_args()
    variants_file = args.modal / "bracket_variants.json"
    if not variants_file.is_file():
        raise SystemExit(f"{variants_file} missing: run scripts/demo_modal.py first")
    run_dirs = {
        v["variant"]: args.modal / "runs" / v["run_id"]
        for v in json.loads(variants_file.read_text())
    }
    args.out.mkdir(parents=True, exist_ok=True)

    labels = {}
    for name, d in run_dirs.items():
        labs = label_run(d)
        labels[name] = [lab.to_dict() for lab in labs]
        print(f"\n{name} ({d.name})")
        print("  mode     f [Hz]  label          eff x/y/z [%]        cum x/y/z [%]   flexing")
        for lab in labs[:N_MODES]:
            ex, ey, ez = lab.eff_mass_pct
            cx, cy, cz = lab.cum_eff_mass_pct
            print(
                f"  {lab.mode:4d} {lab.frequency_hz:10.2f}  {lab.label:13s} "
                f"{ex:5.1f}/{ey:5.1f}/{ez:5.1f}   {cx:5.1f}/{cy:5.1f}/{cz:5.1f}   "
                f"{lab.flexing_member}"
            )
    (args.out / "labels.json").write_text(json.dumps(labels, indent=2))

    base = load_run_modes(run_dirs[BASELINE])
    base_s, _ = sample_shapes(base, sensor_grid(base.design).points)
    mac_all = {}
    for name, d in run_dirs.items():
        m = load_run_modes(d)
        s, valid = sample_shapes(m, sensor_grid(m.design).points)
        mac = mac_matrix(base_s[:N_MODES], s[:N_MODES])
        pairs = track_modes(mac, base.frequencies[:N_MODES], m.frequencies[:N_MODES])
        mac_all[name] = {
            "run_id": m.result.run_id,
            "sensor_points_valid": int(valid.sum()),
            "sensor_points": len(valid),
            "mac": np.round(mac, 4).tolist(),
            "pairs": [p.to_dict() for p in pairs],
        }
        print(f"\nMAC default -> {name} ({int(valid.sum())}/{len(valid)} sensor points inside)")
        for p in pairs:
            flags = ("switched " if p.switched else "") + ("" if p.good else "no good match")
            print(
                f"  {p.baseline_mode} -> {p.variant_mode}  MAC {p.mac:.3f}  "
                f"{p.baseline_hz:8.1f} -> {p.variant_hz:8.1f} Hz ({p.shift_pct:+.1f} %)  {flags}"
            )
    (args.out / "mac_vs_default.json").write_text(json.dumps(mac_all, indent=2))

    bars = plot_frequency_bars(
        list(run_dirs),
        [load_run_modes(d).frequencies for d in run_dirs.values()],
        args.out / "img" / "frequency_variants.png",
        "Bracket variants: natural frequencies f1-f6 [Hz] (C3D10, 3 mm)",
    )
    summary = make_report(
        run_dirs[BASELINE],
        run_dirs[VARIANT],
        (BASELINE, VARIANT),
        TARGETS,
        args.out,
        n_modes=N_MODES,
        gif_mode=1,
    )
    DOCS_IMG.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bars, DOCS_IMG / "frequency_variants.png")
    shutil.copyfile(summary["files"]["gif"], DOCS_IMG / "default_mode1.gif")
    shutil.copyfile(summary["files"]["mac"], DOCS_IMG / "mac_default_vs_thick.png")
    # insight figures (docs/insights.md): modes 1 and 3 with and without ribs / fillet / lip
    for name in (BASELINE, "no_ribs_no_lip"):
        m = load_run_modes(run_dirs[name])
        for k in (1, 3):
            lab = m.result.mode_labels[k - 1]["label"]
            cap = f"{name}  mode {k}: {m.frequencies[k - 1]:.1f} Hz  {lab}"
            render_mode_shape(m, k, DOCS_IMG / f"{name}_mode{k}.png", cap)

    print(
        f"\nMAC diagonal {BASELINE} vs {VARIANT}:",
        " ".join(f"{v:.4f}" for v in summary["mac_diagonal"]),
    )
    ev = summary["evaluation"]
    print(f"Targets {json.dumps(TARGETS)} -> {'PASS' if ev['passed'] else 'FAIL'}")
    for c in ev["criteria"]:
        print(
            f"  {c['description']}: {c['status']}, value {c['value']:.4g} {c['unit']}, "
            f"margin {c['margin']:+.4g} ({c['margin_pct']:+.1f} % of limit) {c['message']}"
        )
    print(f"\nreport: {summary['files']['html']}")


if __name__ == "__main__":
    main()
