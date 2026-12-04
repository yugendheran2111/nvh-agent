"""Mode-shape images, mode animation and frequency comparison chart.

Mode shapes are drawn with PyVista off screen in the isometric camera used
for the CAD and mesh previews: deformed surface coloured by normalised
displacement magnitude over the undeformed wireframe. Mode shapes are mass
normalised, so the amplitude has no physical size; each mode is scaled so
its largest displacement is ``DEFORM_FRACTION`` of the bounding-box
diagonal. Lengths in mm, frequencies in Hz.
"""

from collections.abc import Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from nvh_agent.post.convergence_plots import SERIES_COLORS, _style
from nvh_agent.post.mac import MAC_RAMP
from nvh_agent.post.run_data import RunModes

DEFORM_FRACTION = 0.08  # largest displacement / bounding-box diagonal
WINDOW_SIZE = (900, 700)  # pixels
GIF_FRAMES = 20
GIF_WINDOW_SIZE = (560, 440)  # pixels, keeps the GIF small for README use
INK = "#191919"
SCALAR_NAME = "disp. (norm.)"


def deformation_scale(coords: np.ndarray, shape: np.ndarray) -> float:
    """Scale factor that makes max |shape| equal DEFORM_FRACTION x bbox diagonal.

    Args:
        coords: ``[n, 3]`` node coordinates in mm.
        shape: ``[n, 3]`` mode shape.

    Returns:
        The scale factor (0 if the shape is zero).

    """
    diag = float(np.linalg.norm(coords.max(axis=0) - coords.min(axis=0)))
    peak = float(np.linalg.norm(shape, axis=1).max())
    return DEFORM_FRACTION * diag / peak if peak > 0 else 0.0


def _surfaces(modes: RunModes) -> tuple:
    """Undeformed surface (linear tets) with the node index carried along."""
    from nvh_agent.mesh.preview import to_unstructured_grid

    grid = to_unstructured_grid(modes.mesh.as_tet_mesh(), linear=True)
    grid.point_data["node_index"] = np.arange(grid.n_points)
    surface = grid.extract_surface(algorithm="dataset_surface")
    return surface, np.asarray(surface.point_data["node_index"])


def _outline(surface: object) -> object:
    """Feature edges of the undeformed surface (outline of the part)."""
    return surface.extract_feature_edges(
        feature_angle=30, boundary_edges=True, non_manifold_edges=False, manifold_edges=False
    )


def _cmap() -> object:
    """Sequential blue colormap of the project palette (light to dark)."""
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("disp_blue", MAC_RAMP[1:])


def _plotter(window_size: tuple[int, int] = WINDOW_SIZE) -> object:
    """Off-screen plotter with white background."""
    import pyvista as pv

    plotter = pv.Plotter(off_screen=True, window_size=window_size)
    plotter.set_background("white")
    return plotter


def render_mode_shape(modes: RunModes, mode: int, path: str | Path, caption: str = "") -> Path:
    """Render one mode shape (deformed, coloured) over the undeformed wireframe.

    Args:
        modes: Mesh and mode shapes of a run.
        mode: 1-based mode number.
        path: Output PNG path.
        caption: Text in the upper-left corner.

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    surface, idx = _surfaces(modes)
    u = modes.shapes[mode - 1]
    scale = deformation_scale(modes.mesh.coords, u)
    mag = np.linalg.norm(u[idx], axis=1)
    deformed = surface.copy()
    deformed.points = surface.points + scale * u[idx]
    deformed.point_data[SCALAR_NAME] = mag / mag.max() if mag.max() > 0 else mag
    plotter = _plotter()
    try:
        plotter.add_mesh(_outline(surface), color="#7a7a7a", line_width=1.0)
        plotter.add_mesh(
            deformed,
            scalars=SCALAR_NAME,
            cmap=_cmap(),
            clim=(0, 1),
            scalar_bar_args={
                "color": INK,
                "title_font_size": 14,
                "label_font_size": 12,
                "vertical": False,
                "position_x": 0.55,
                "position_y": 0.03,
                "width": 0.4,
                "height": 0.08,
            },
        )
        plotter.view_isometric()
        plotter.add_axes()
        plotter.add_text(caption, position="upper_left", font_size=12, color=INK)
        plotter.screenshot(str(path))
    finally:
        plotter.close()
    return path


def render_mode_gif(
    modes: RunModes, mode: int, path: str | Path, caption: str = "", frames: int = GIF_FRAMES
) -> Path:
    """Write an animated GIF of one mode oscillating (one period, looping).

    Args:
        modes: Mesh and mode shapes of a run.
        mode: 1-based mode number.
        path: Output GIF path.
        caption: Text in the upper-left corner.
        frames: Frames per period.

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    surface, idx = _surfaces(modes)
    u = modes.shapes[mode - 1][idx]
    scale = deformation_scale(modes.mesh.coords, modes.shapes[mode - 1])
    mag = np.linalg.norm(u, axis=1)
    mag = mag / mag.max() if mag.max() > 0 else mag
    deformed = surface.copy()
    deformed.point_data[SCALAR_NAME] = mag
    plotter = _plotter(GIF_WINDOW_SIZE)
    try:
        plotter.add_mesh(_outline(surface), color="#7a7a7a", line_width=1.0)
        plotter.add_mesh(
            deformed, scalars=SCALAR_NAME, cmap=_cmap(), clim=(0, 1), show_scalar_bar=False
        )
        plotter.view_isometric()
        plotter.add_text(caption, position="upper_left", font_size=12, color=INK)
        plotter.open_gif(str(path), loop=0, fps=12)
        for phase in np.linspace(0, 2 * np.pi, frames, endpoint=False):
            deformed.points = surface.points + np.sin(phase) * scale * u
            plotter.write_frame()
    finally:
        plotter.close()
    return path


def plot_frequency_bars(
    names: Sequence[str],
    frequencies: Sequence[Sequence[float]],
    path: str | Path,
    title: str,
    n_modes: int = 6,
) -> Path:
    """Grouped bar chart of f1..fn for several variants (one colour per variant).

    Args:
        names: Variant names (legend order = palette order).
        frequencies: Per variant, frequencies in Hz.
        path: Output PNG path.
        title: Chart title.
        n_modes: Number of modes shown.

    Returns:
        The written path.

    Raises:
        ValueError: If there are more variants than palette slots.

    """
    if len(names) > len(SERIES_COLORS):
        raise ValueError(f"at most {len(SERIES_COLORS)} variants, got {len(names)}")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    k = len(names)
    width = 0.8 / k
    x = np.arange(1, n_modes + 1)
    fig, ax = plt.subplots(figsize=(8.0, 4.2), dpi=150)
    _style(ax)
    ax.grid(False, axis="x")
    for i, (name, f) in enumerate(zip(names, frequencies, strict=True)):
        vals = np.asarray(f[:n_modes], dtype=float)
        pos = x - 0.4 + width * (i + 0.5)
        ax.bar(pos, vals, width=width - 0.03, color=SERIES_COLORS[i], label=name, zorder=2)
    ax.set_xticks(x, [f"f{m}" for m in x])
    ax.set_ylabel("frequency [Hz]")
    ax.set_title(title, loc="left", color=INK, fontsize=11)
    ax.legend(frameon=False, fontsize=8.5, ncols=min(k, 4), loc="upper left")
    ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path
