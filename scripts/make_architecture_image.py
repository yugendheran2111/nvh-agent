"""LinkedIn architecture image (1200 x 627 px), same style as the hero image.

    python scripts/make_architecture_image.py

Writes ``docs/img/architecture_linkedin.png``: engineer request -> agent
harness -> five MCP servers -> DuckDB run store -> verified report. Pure
matplotlib, no data; colours and font follow ``scripts/make_showcase.py``.
All text is at least 14.5 pt (about 20 px at 100 dpi) to stay readable on a
phone.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "img" / "architecture_linkedin.png"
INK = "#191919"
MUTED = "#5c5c5c"
ACCENT = "#1f5fa8"
ACCENT_FILL = "#e9f0f9"
BOX_EDGE = "#9aa3ad"
GREY_FILL = "#f3f4f6"
W, H = 12.0, 6.27  # inches at 100 dpi -> 1200 x 627 px
BODY = 15  # pt, about 21 px
HEAD = 17  # pt


def box(ax: plt.Axes, x: float, y: float, w: float, h: float, fill: str, edge: str,
        lw: float = 1.6) -> None:  # fmt: skip
    """Rounded box in axes coordinates (0..1)."""
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.012",
                                linewidth=lw, edgecolor=edge, facecolor=fill,
                                transform=ax.transAxes, mutation_aspect=W / H))  # fmt: skip


def arrow(ax: plt.Axes, x0: float, y0: float, x1: float, y1: float, color: str = MUTED) -> None:
    """Arrow between two points in axes coordinates."""
    ax.add_patch(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle="-|>", mutation_scale=16,
                                 linewidth=1.6, color=color, transform=ax.transAxes,
                                 shrinkA=0, shrinkB=0))  # fmt: skip


def text(ax: plt.Axes, x: float, y: float, s: str, size: float = BODY, color: str = INK,
         weight: str = "normal", ha: str = "center", va: str = "center") -> None:  # fmt: skip
    """Text in axes coordinates."""
    ax.text(x, y, s, fontsize=size, color=color, weight=weight, ha=ha, va=va,
            transform=ax.transAxes, linespacing=1.25)  # fmt: skip


def main() -> None:
    """Draw and save the image."""
    fig = plt.figure(figsize=(W, H), dpi=100, facecolor="white")
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()

    text(ax, 0.035, 0.915, "NVH-Agent: LLM agent + MCP servers for modal CAE studies",
         size=23, weight="bold", ha="left")  # fmt: skip

    top, bottom = 0.80, 0.13  # vertical band of the diagram
    mid = (top + bottom) / 2

    # 1. engineer request
    x, w = 0.020, 0.165
    text(ax, x + w / 2, top - 0.02, "Engineer\nrequest", size=HEAD, weight="bold")
    box(ax, x, mid - 0.17, w, 0.30, GREY_FILL, BOX_EDGE)
    text(ax, x + w / 2, mid - 0.02, "“Raise f1 to\n≥ 350 Hz,\n≤ 15 % mass,\n"
         "envelope fixed”", color=MUTED)  # fmt: skip

    # 2. agent harness
    hx, hw = 0.215, 0.185
    box(ax, hx, bottom + 0.06, hw, top - bottom - 0.06, ACCENT_FILL, ACCENT, lw=2.0)
    text(ax, hx + hw / 2, top - 0.055, "Agent harness", size=HEAD, weight="bold", color=ACCENT)
    for i, line in enumerate(("skills", "budget +\nenvelope\nhooks", "FE\nverification")):
        yy = top - 0.19 - i * 0.165
        box(ax, hx + 0.015, yy - 0.065, hw - 0.03, 0.13, "white", ACCENT, lw=1.2)
        text(ax, hx + hw / 2, yy, line)
    arrow(ax, x + w + 0.004, mid - 0.02, hx - 0.004, mid - 0.02)

    # 3. five MCP servers
    sx, sw = 0.435, 0.275
    servers = (
        ("CAD", "FreeCAD"),
        ("Mesh", "Gmsh C3D10"),
        ("Solver", "CalculiX modal"),
        ("Post", "MAC, targets, report"),
        ("Surrogate", "GP / MLP"),
    )
    n = len(servers)
    gap = 0.018
    bh = (top - bottom - gap * (n - 1)) / n
    text(ax, sx + sw / 2, top + 0.035, "5 MCP servers", size=BODY, weight="bold", color=MUTED)
    centers = []
    for i, (name, tool) in enumerate(servers):
        y0 = top - (i + 1) * bh - i * gap
        box(ax, sx, y0, sw, bh, "white", BOX_EDGE)
        text(ax, sx + 0.015, y0 + bh / 2, name, weight="bold", ha="left")
        text(ax, sx + sw - 0.012, y0 + bh / 2, tool, color=MUTED, ha="right")
        centers.append(y0 + bh / 2)
    for c in centers:
        arrow(ax, hx + hw + 0.004, mid - 0.02 + (c - mid) * 0.35, sx - 0.004, c, color=ACCENT)

    # 4. DuckDB run store
    dx, dw = 0.748, 0.130
    box(ax, dx, mid - 0.20, dw, 0.36, GREY_FILL, BOX_EDGE)
    text(ax, dx + dw / 2, mid + 0.105, "DuckDB", size=HEAD, weight="bold")
    text(ax, dx + dw / 2, mid - 0.045, "every design,\nrun and\ntool call\nlogged", color=MUTED)
    for c in centers:
        arrow(ax, sx + sw + 0.004, c, dx - 0.004, mid - 0.02 + (c - mid) * 0.35)

    # 5. verified report
    rx, rw = 0.905, 0.085
    box(ax, rx, mid - 0.12, rw, 0.20, ACCENT, ACCENT)
    text(ax, rx + rw / 2, mid - 0.02, "Verified\nreport", color="white", weight="bold")
    arrow(ax, dx + dw + 0.004, mid - 0.02, rx - 0.004, mid - 0.02, color=ACCENT)

    text(ax, 0.035, 0.045, "github.com/yugendheran2111/nvh-agent", size=14.5, color=MUTED,
         ha="left")  # fmt: skip
    text(ax, 0.965, 0.045, "FreeCAD · Gmsh · CalculiX · Claude Agent SDK",
         size=14.5, color=MUTED, ha="right")  # fmt: skip

    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=100, facecolor="white")
    plt.close(fig)
    print(f"wrote {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()
