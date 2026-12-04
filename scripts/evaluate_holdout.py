"""One-time hold-out test of a stored surrogate: metrics, parity plots, calibration.

    python scripts/evaluate_holdout.py --name surrogate-v1

The 60 hold-out designs are used once per model, never for selection or
tuning: the script refuses a model whose meta already has hold-out metrics
(--force overrides, and is recorded). Writes the metrics into
models/<name>/meta.json, runs/surrogate/<name>_holdout.json, and the figures
docs/img/surrogate_parity_<name>.png and docs/img/surrogate_coverage_<name>.png.
"""

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "surrogate"
IMG = REPO / "docs" / "img"
INK, INK2, GRID, AXIS, BLUE, GRAY = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#257de0", "#b5b5b5"
PANELS = ("f1", "f2", "f3", "lateral_1", "fore_aft_2", "web_mode", "f6", "lateral_2", "mass")


def _style(plt) -> None:  # noqa: ANN001 - matplotlib module
    plt.rcParams.update({
        "font.size": 8, "axes.edgecolor": AXIS, "axes.labelcolor": INK2, "axes.titlecolor": INK,
        "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
        "axes.spines.right": False,
    })  # fmt: skip


def plot_parity(df, metrics: dict, name: str, path: Path) -> None:  # noqa: ANN001 - DataFrame
    """3 x 3 parity plots (predicted median with 95 % interval vs FE)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _style(plt)
    panels = [p for p in PANELS if p in metrics]
    fig, axes = plt.subplots(3, 3, figsize=(10, 9.6))
    for ax, o in zip(axes.flat, panels, strict=False):
        ok = np.isfinite(df[o].to_numpy(float))
        y, p = df[o][ok].to_numpy(float), df[f"{o}_pred"][ok].to_numpy(float)
        lo, hi = df[f"{o}_lo"][ok].to_numpy(float), df[f"{o}_hi"][ok].to_numpy(float)
        scale = 1000.0 if o == "mass" else 1.0
        unit = "g" if o == "mass" else "Hz"
        y, p, lo, hi = y * scale, p * scale, lo * scale, hi * scale
        a, b = min(y.min(), lo.min()) * 0.92, max(y.max(), hi.max()) * 1.05
        ax.fill_between([a, b], [a * 0.9, b * 0.9], [a * 1.1, b * 1.1], color=GRID, lw=0,
                        label="+-10 %")  # fmt: skip
        ax.plot([a, b], [a, b], color=INK, lw=1, ls="--")
        inside = (y >= lo) & (y <= hi)
        ax.vlines(y, lo, hi, color=GRAY, lw=1)
        ax.scatter(y[inside], p[inside], s=16, color=BLUE, edgecolor="white", linewidth=0.8,
                   zorder=3, label="FE inside 95 % interval")  # fmt: skip
        ax.scatter(y[~inside], p[~inside], s=18, color="white", edgecolor=BLUE, linewidth=1.2,
                   zorder=3, label="FE outside 95 % interval")  # fmt: skip
        ax.set_xlim(a, b)
        ax.set_ylim(a, b)
        if o != "mass":
            from matplotlib.ticker import LogLocator, NullFormatter, ScalarFormatter

            ax.set_xscale("log")
            ax.set_yscale("log")
            for axis in (ax.xaxis, ax.yaxis):
                axis.set_major_locator(LogLocator(subs=(1.0, 2.0, 5.0)))
                axis.set_major_formatter(ScalarFormatter())
                axis.set_minor_formatter(NullFormatter())
        m = metrics[o]
        ax.set_title(f"{o}: MAPE {m['mape_pct']:.1f} %, R² {m['r2']:.2f}, "
                     f"in 95 %: {100 * m['coverage95']:.0f} %", fontsize=8)  # fmt: skip
        ax.set_xlabel(f"FE [{unit}]")
        ax.set_ylabel(f"surrogate [{unit}]")
        ax.grid(color=GRID, lw=0.5)
        ax.set_axisbelow(True)
    for ax in list(axes.flat)[len(panels) :]:
        ax.axis("off")
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False)
    fig.suptitle(f"{name}: hold-out set (n = {len(df)}), grey bars = predicted 95 % interval",
                 color=INK)  # fmt: skip
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def plot_coverage(metrics: dict, name: str, path: Path) -> None:
    """Share of hold-out truths inside the 95 % interval, per output."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _style(plt)
    outs = list(metrics)
    cov = [100 * metrics[o]["coverage95"] for o in outs]
    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.barh(outs, cov, color=BLUE, height=0.6, edgecolor="white", linewidth=2)
    ax.axvline(95, color=INK, lw=1, ls="--")
    ax.text(95, len(outs) - 0.3, " nominal 95 %", color=INK2, va="bottom", fontsize=8)
    for i, v in enumerate(cov):
        ax.text(v + 0.8, i, f"{v:.0f} %", va="center", color=INK, fontsize=8)
    ax.set_xlim(50, 105)
    ax.invert_yaxis()
    ax.set_xlabel("hold-out truths inside the predicted 95 % interval [%]")
    ax.grid(axis="x", color=GRID, lw=0.5)
    ax.set_axisbelow(True)
    ax.set_title(f"{name}: interval calibration on the hold-out set", color=INK)
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def main() -> None:
    """Evaluate once, record, plot."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)  # fmt: skip
    parser.add_argument("--name", required=True)
    parser.add_argument("--force", action="store_true", help="re-evaluate (recorded)")
    parser.add_argument(
        "--plot-only",
        action="store_true",
        help="redraw the figures from the saved predictions (no evaluation)",
    )
    args = parser.parse_args()

    import nvh_agent  # noqa: F401 - puts the conda dirs on PATH (MKL), see envsetup

    if args.plot_only:
        import pandas as pd

        rec = json.loads((OUT / f"{args.name}_holdout.json").read_text())
        df = pd.read_csv(OUT / f"{args.name}_holdout_predictions.csv")
        plot_parity(df, rec["metrics"], args.name, IMG / f"surrogate_parity_{args.name}.png")
        plot_coverage(rec["metrics"], args.name, IMG / f"surrogate_coverage_{args.name}.png")
        return

    from nvh_agent.surrogate.workflow import holdout_test

    rec, df = holdout_test(args.name, force=args.force)
    rec["forced"] = bool(args.force)
    OUT.mkdir(parents=True, exist_ok=True)
    IMG.mkdir(parents=True, exist_ok=True)
    (OUT / f"{args.name}_holdout.json").write_text(json.dumps(rec, indent=1))
    df.to_csv(OUT / f"{args.name}_holdout_predictions.csv", index=False)
    plot_parity(df, rec["metrics"], args.name, IMG / f"surrogate_parity_{args.name}.png")
    plot_coverage(rec["metrics"], args.name, IMG / f"surrogate_coverage_{args.name}.png")
    print(f"hold-out n = {rec['n']}")
    print(f"{'output':<12}{'MAPE %':>8}{'max %':>8}{'R2':>8}{'MAE':>10}{'cover':>7}")
    for o, m in rec["metrics"].items():
        print(f"{o:<12}{m['mape_pct']:>8.2f}{m['max_ape_pct']:>8.1f}{m['r2']:>8.3f}"
              f"{m['mae']:>10.4g}{m['coverage95']:>7.2f}")  # fmt: skip


if __name__ == "__main__":
    main()
