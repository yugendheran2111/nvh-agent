"""Showcase figures: default vs optimised bracket (no new FE runs).

    python scripts/make_showcase.py

Reads two existing run folders (``runs/mcp/runs/<run_id>``):

- the default bracket ``modal-0bb46087782c``;
- the best FE-verified design at mass <= default with every wall >= 2 mm
  (family ``gt-min2-f1-m0`` in ``benchmarks/ground_truth.yaml``, found by an
  agent study of task d3).

Writes:

- ``docs/img/mode1_default_vs_optimised.png``: mode 1 of both, same camera;
- ``docs/img/mac_default_vs_optimised.png``: MAC on the virtual sensor grid;
- ``docs/img/hero_linkedin.png``: 1200 x 627 px summary image.

Every number drawn on the images is read from the run results and printed.
"""

import json
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RUNS = REPO / "runs" / "mcp" / "runs"
IMG = REPO / "docs" / "img"
DEFAULT_RUN = "modal-0bb46087782c"
FAMILY = "gt-min2-f1-m0"
INK = "#191919"
MUTED = "#5c5c5c"
ACCENT = "#1f5fa8"


def best_run_id() -> str:
    """Run id of the best FE design of :data:`FAMILY` over all runs."""
    import yaml

    gt = yaml.safe_load((REPO / "benchmarks" / "ground_truth.yaml").read_text(encoding="utf-8"))
    return gt["families"][FAMILY]["best_all_runs"]["run_id"]


def render_mode1(modes: object, path: Path, size: tuple[int, int], camera: object = None) -> object:
    """Mode 1, deformed and coloured, over the undeformed outline; no bars or axes."""
    import numpy as np

    from nvh_agent.post.mode_plots import (
        SCALAR_NAME,
        _cmap,
        _outline,
        _plotter,
        _surfaces,
        deformation_scale,
    )

    surface, idx = _surfaces(modes)
    u = modes.shapes[0]
    scale = deformation_scale(modes.mesh.coords, u)
    mag = np.linalg.norm(u[idx], axis=1)
    deformed = surface.copy()
    deformed.points = surface.points + scale * u[idx]
    deformed.point_data[SCALAR_NAME] = mag / mag.max()
    plotter = _plotter(size)
    try:
        plotter.add_mesh(_outline(surface), color="#8a8a8a", line_width=1.2)
        plotter.add_mesh(
            deformed,
            scalars=SCALAR_NAME,
            cmap=_cmap(),
            clim=(0, 1),
            show_scalar_bar=False,
            smooth_shading=True,
        )
        if camera is None:
            plotter.view_isometric()
            plotter.camera.zoom(1.15)
        else:
            plotter.camera_position = camera
        plotter.screenshot(str(path))
        return plotter.camera_position
    finally:
        plotter.close()


def facts(run_id: str) -> dict:
    """f1 [Hz], mass [kg], mode-1 label and design parameters of a stored run."""
    res = json.loads((RUNS / run_id / "result.json").read_text(encoding="utf-8"))
    f = [m["frequency_hz"] if isinstance(m, dict) else m for m in res["frequencies"]]
    return {
        "run_id": run_id,
        "f": [float(x) for x in f],
        "mass_kg": 1000.0 * float(res["mass_ccx_t"]),
        "labels": [m.get("label") for m in res.get("mode_labels") or []],
        "design": res.get("meta", {}).get("design", {}),
    }


def side_by_side(png_a: Path, png_b: Path, a: dict, b: dict, out: Path) -> None:
    """Two mode-1 renders with captions."""
    import matplotlib.pyplot as plt
    from matplotlib.image import imread

    fig, axes = plt.subplots(1, 2, figsize=(12, 5.2), dpi=130)
    for ax, png, fx, title in (
        (axes[0], png_a, a, "Default bracket"),
        (axes[1], png_b, b, "Agent design, walls >= 2 mm"),
    ):
        ax.imshow(imread(png))
        ax.set_axis_off()
        ax.set_title(
            f"{title}\nmode 1: {fx['f'][0]:.2f} Hz, mass {fx['mass_kg']:.5f} kg",
            fontsize=12,
            color=INK,
        )
    fig.text(
        0.5,
        0.015,
        "First mode (fore-aft bending), same envelope and bolt pattern; "
        "colour = normalised displacement",
        ha="center",
        fontsize=10,
        color=MUTED,
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(out, facecolor="white")
    plt.close(fig)


def hero(png_a: Path, png_b: Path, a: dict, b: dict, out: Path) -> None:
    """1200 x 627 px LinkedIn image."""
    import matplotlib.pyplot as plt
    from matplotlib.image import imread

    dm = 100.0 * (b["mass_kg"] / a["mass_kg"] - 1.0)
    fig = plt.figure(figsize=(12.0, 6.27), dpi=100, facecolor="white")
    fig.text(
        0.04,
        0.885,
        f"Bracket mode 1: {a['f'][0]:.1f} Hz → {b['f'][0]:.1f} Hz",
        fontsize=34,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.04,
        0.815,
        f"Same mass ({dm:+.2f} %), same envelope and bolt pattern, "
        "every wall >= 2 mm. LLM agent + CalculiX FE.",
        fontsize=16,
        color=MUTED,
    )
    for x0, png, fx, name, col in (
        (0.02, png_a, a, "Default", INK),
        (0.51, png_b, b, "Agent design", ACCENT),
    ):
        fig.text(
            x0 + 0.235,
            0.715,
            f"{name}: {fx['f'][0]:.1f} Hz",
            ha="center",
            fontsize=24,
            weight="bold",
            color=col,
        )
        ax = fig.add_axes((x0, 0.08, 0.47, 0.62))
        ax.imshow(imread(png))
        ax.set_axis_off()
    fig.text(
        0.04,
        0.025,
        "NVH-Agent: an LLM agent drives FreeCAD, Gmsh and CalculiX through "
        "MCP servers; every claim is checked against FE.",
        fontsize=13,
        color=MUTED,
    )
    fig.savefig(out, dpi=100, facecolor="white")
    plt.close(fig)


def mac_figure(a: dict, b: dict, out: Path) -> list:
    """MAC heatmap, modes 1-6, default (rows) vs agent design (columns)."""
    from nvh_agent.post.mac import mac_matrix, plot_mac_heatmap, run_sensor_shapes, track_modes

    n = 6
    sa = run_sensor_shapes(RUNS / a["run_id"])[:n]
    sb = run_sensor_shapes(RUNS / b["run_id"])[:n]
    mac = mac_matrix(sa, sb)
    pairs = track_modes(mac, a["f"][:n], b["f"][:n])

    def labels(fx: dict) -> list[str]:
        lab = fx["labels"] or [""] * n
        return [f"{i + 1} {lab[i] or ''} {fx['f'][i]:.2f} Hz" for i in range(n)]

    plot_mac_heatmap(
        mac,
        out,
        labels(a),
        labels(b),
        "MAC: default vs agent design",
        pairs,
        xlabel="agent design mode",
        ylabel="default mode",
    )
    return [(p.baseline_mode, p.variant_mode, round(p.mac, 3), p.good, p.switched) for p in pairs]


def main() -> None:
    """Render, compose and print the numbers used."""
    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL, matplotlib)
    from nvh_agent.post.run_data import load_run_modes

    a, b = facts(DEFAULT_RUN), facts(best_run_id())
    IMG.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        size = (900, 760)
        cam = render_mode1(load_run_modes(RUNS / a["run_id"]), t / "a.png", size)
        render_mode1(load_run_modes(RUNS / b["run_id"]), t / "b.png", size, cam)
        side_by_side(t / "a.png", t / "b.png", a, b, IMG / "mode1_default_vs_optimised.png")
        hero(t / "a.png", t / "b.png", a, b, IMG / "hero_linkedin.png")
    pairs = mac_figure(a, b, IMG / "mac_default_vs_optimised.png")
    for fx in (a, b):
        print(
            json.dumps(
                {
                    "run_id": fx["run_id"],
                    "f1_f6_hz": [round(x, 2) for x in fx["f"][:6]],
                    "mass_kg": round(fx["mass_kg"], 5),
                    "labels_1_6": fx["labels"][:6],
                    "design": fx["design"],
                }
            )
        )
    print(
        json.dumps(
            {
                "mass_change_pct": round(100 * (b["mass_kg"] / a["mass_kg"] - 1), 3),
                "mac_pairs": pairs,
            }
        )
    )


if __name__ == "__main__":
    main()
