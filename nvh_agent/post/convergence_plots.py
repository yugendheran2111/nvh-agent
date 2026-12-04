"""Static convergence charts (PNG) for the docs.

Colors are the first categorical slots of the project palette (validated
for CVD separation on a white surface); because several slots are below 3:1
contrast on white, every series also carries a distinct marker and a label.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SERIES_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")
MARKERS = ("o", "s", "^", "D", "v", "P")
INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"


def _style(ax: plt.Axes) -> None:
    """Apply recessive grid and axes."""
    ax.grid(True, which="both", color=GRID, linewidth=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK_SECONDARY, labelsize=9)
    ax.xaxis.label.set_color(INK_SECONDARY)
    ax.yaxis.label.set_color(INK_SECONDARY)


def plot_cantilever_errors(
    rows: Sequence[dict[str, Any]], path: str | Path, title: str, subtitle: str = ""
) -> Path:
    """Plot |FE - analytical| / analytical (%) vs element size, log-log.

    Args:
        rows: Output of ``cantilever_convergence``.
        path: PNG path.
        title: Chart title.
        subtitle: Secondary line under the title (the chart's takeaway).

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = np.array([r["element_size_mm"] for r in rows])
    series = [
        ("f1_z", "f1, bending in z (I = b h³/12)"),
        ("f1_y", "f1, bending in y (I = h b³/12)"),
        ("f2_z", "f2, bending in z"),
        ("f2_y", "f2, bending in y"),
    ]
    fig, ax = plt.subplots(figsize=(7.2, 5.0), dpi=150)
    finest = int(np.argmin(sizes))
    for k, (key, label) in enumerate(series):
        err = np.array([abs(r["targets"][key]["rel_error"]) * 100 for r in rows])
        ax.loglog(
            sizes,
            err,
            color=SERIES_COLORS[k],
            marker=MARKERS[k],
            markersize=6,
            linewidth=2,
            label=label,
        )
        ax.annotate(
            key.replace("_", " "),
            (sizes[finest], err[finest]),
            xytext=(8, 0),
            textcoords="offset points",
            ha="left",
            va="center",
            fontsize=8,
            color=INK,
        )
    ax.axhline(1.0, color=INK_SECONDARY, linewidth=1, linestyle="--")
    ax.annotate("1 % target", (sizes.max(), 1.0), xytext=(0, 3), textcoords="offset points",
                ha="left", fontsize=8, color=INK_SECONDARY)  # fmt: skip
    ax.set_xlabel("element size [mm] (C3D10), coarse to fine")
    ax.set_ylabel("|f_FE - f_EB| / f_EB [%]")
    fig.suptitle(title, fontsize=10, color=INK, x=0.02, ha="left")
    ax.set_title(subtitle, fontsize=8, color=INK_SECONDARY, loc="left")
    ax.set_xticks(sizes, [f"{s:g}" for s in sizes])
    ax.minorticks_off()
    ax.set_xlim(sizes.max() * 1.15, sizes.min() / 1.3)  # inverted, room for labels
    _style(ax)
    ax.legend(fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncols=2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def plot_frequency_convergence(
    sizes: Sequence[float], freqs: np.ndarray, path: str | Path, title: str
) -> Path:
    """Plot each mode's % difference to the finest mesh vs element size.

    Args:
        sizes: Element sizes in mm (any order; the smallest is the reference).
        freqs: ``[len(sizes), n_modes]`` frequencies in Hz.
        path: PNG path.
        title: Chart title.

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = np.asarray(sizes, dtype=float)
    freqs = np.asarray(freqs, dtype=float)
    order = np.argsort(sizes)[::-1]
    sizes, freqs = sizes[order], freqs[order]
    ref = freqs[-1]
    fig, ax = plt.subplots(figsize=(7.2, 4.6), dpi=150)
    for k in range(freqs.shape[1]):
        diff = (freqs[:, k] - ref[k]) / ref[k] * 100
        ax.plot(
            sizes,
            diff,
            color=SERIES_COLORS[k % len(SERIES_COLORS)],
            marker=MARKERS[k % len(MARKERS)],
            markersize=6,
            linewidth=2,
            label=f"f{k + 1} ({ref[k]:.0f} Hz at {sizes[-1]:g} mm)",
        )
    ax.axhline(0.0, color=AXIS, linewidth=1)
    ax.set_xlabel("element size [mm] (C3D10)")
    ax.set_ylabel(f"difference to {sizes[-1]:g} mm mesh [%]")
    ax.set_title(title, fontsize=10, color=INK, loc="left")
    ax.set_xticks(sizes, [f"{s:g}" for s in sizes])
    ax.invert_xaxis()
    _style(ax)
    ax.legend(fontsize=8, frameon=False, ncols=2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path
