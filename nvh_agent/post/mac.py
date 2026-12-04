"""Modal Assurance Criterion (MAC), virtual sensor grid and mode tracking.

MAC(a, b) = |phi_a^T phi_b|^2 / ((phi_a^T phi_a) (phi_b^T phi_b)), computed on
real mode-shape vectors sampled at common points. Two ways to obtain common
points:

- same design, different meshes: :func:`nearest_node_shapes` (nearest node
  of the other mesh, scipy cKDTree);
- different designs: :func:`sensor_grid` defines points in bracket-local
  normalised coordinates (u, v) on the mid-surfaces of the base flange and
  the web, which exist in every parameter variant; :func:`sample_shapes`
  interpolates the mode shapes there with the C3D10 shape functions (VTK
  probe on quadratic tetrahedra).

See ``docs/mac.md`` for the method and its limits. Lengths in mm.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree

from nvh_agent.cad.params import hole_x, params_from_dict
from nvh_agent.post.run_data import RunModes

GOOD_MAC = 0.7  # pairs below this are "no good match"
GRID_MARGIN = 2.0  # mm, distance of the grid from fillet, lip and hole keep-out
N_U = 6  # points along x (base) / z (web)
N_V = 8  # points across the width (y)
# Sequential blue ramp of the project palette (100 .. 700), white at MAC = 0.
MAC_RAMP = ("#ffffff", "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e")
INK = "#191919"
INK_SECONDARY = "#666666"


@dataclass(frozen=True)
class SensorGrid:
    """Virtual sensor points of one bracket design.

    Attributes:
        points: ``[k, 3]`` coordinates in mm.
        surface: ``[k]`` ``"base"`` or ``"web"``.
        uv: ``[k, 2]`` normalised coordinates (identical for every design).

    """

    points: np.ndarray
    surface: np.ndarray
    uv: np.ndarray


def sensor_grid(design: dict[str, Any], n_u: int = N_U, n_v: int = N_V) -> SensorGrid:
    """Build the virtual sensor grid of a bracket design.

    Base flange: mid-plane z = t/2, x from the end of the corner fillet
    (t + r + margin) to one hole radius before the bolt holes
    (hole_x - d). Web: mid-plane x = t/2, z from t + r + margin to below the
    lip (H - t_lip - margin). Across the width y = W (j + 0.5) / n_v. The
    point with index k has the same (surface, u, v) in every design, so mode
    shapes sampled on two designs can be compared point by point. Ribs stand
    on the plates; a point under a rib is still a plate mid-surface point.

    Args:
        design: Bracket parameters (``BracketParams`` fields).
        n_u: Points along the plate length (x on the base, z on the web).
        n_v: Points across the width.

    Returns:
        ``2 * n_u * n_v`` points (96 with the defaults).

    """
    p = params_from_dict(design)
    tb, tw, r = p.base_thickness, p.web_thickness, p.fillet_radius
    u = (np.arange(n_u) + 0.5) / n_u
    v = (np.arange(n_v) + 0.5) / n_v
    uu, vv = (a.ravel() for a in np.meshgrid(u, v, indexing="ij"))
    x_start = tw + r + GRID_MARGIN
    z_start = tb + r + GRID_MARGIN
    x_end = hole_x(p) - p.hole_diameter
    z_end = p.web_height - (tw if p.flange_width > 0 else 0.0) - GRID_MARGIN
    y = vv * p.base_width
    base = np.column_stack([x_start + uu * (x_end - x_start), y, np.full_like(y, tb / 2)])
    web = np.column_stack([np.full_like(y, tw / 2), y, z_start + uu * (z_end - z_start)])
    k = len(uu)
    return SensorGrid(
        points=np.vstack([base, web]),
        surface=np.array(["base"] * k + ["web"] * k),
        uv=np.vstack([np.column_stack([uu, vv])] * 2),
    )


def sample_shapes(modes: RunModes, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate mode shapes at arbitrary points (C3D10 shape functions).

    Args:
        modes: Mesh and mode shapes of a run.
        points: ``[k, 3]`` points in mm.

    Returns:
        ``([m, k, 3] shapes, [k] bool valid)``; ``valid`` is False for points
        that are outside every element (their values are zero).

    """
    import pyvista as pv

    from nvh_agent.mesh.preview import to_unstructured_grid

    grid = to_unstructured_grid(modes.mesh.as_tet_mesh(), linear=False)
    for i, u in enumerate(modes.shapes):
        grid.point_data[f"mode{i}"] = u
    probe = pv.PolyData(np.asarray(points, dtype=float)).sample(grid)
    valid = np.asarray(probe.point_data["vtkValidPointMask"]).astype(bool)
    out = np.stack([np.asarray(probe.point_data[f"mode{i}"]) for i in range(len(modes.shapes))])
    return out, valid


def nearest_node_shapes(
    coords: np.ndarray, shapes: np.ndarray, points: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Map mode shapes to points by taking the nearest node (same design).

    Args:
        coords: ``[n, 3]`` node coordinates of the mesh carrying ``shapes``.
        shapes: ``[m, n, 3]`` mode shapes.
        points: ``[k, 3]`` target points (e.g. nodes of another mesh).

    Returns:
        ``([m, k, 3] shapes, [k] distance to the nearest node in mm)``.

    """
    dist, idx = cKDTree(coords).query(points)
    return shapes[:, idx], dist


def mac_matrix(phi_a: np.ndarray, phi_b: np.ndarray) -> np.ndarray:
    """Modal Assurance Criterion between two sets of mode shapes.

    Args:
        phi_a: ``[ma, ...]`` mode shapes; trailing axes are flattened.
        phi_b: ``[mb, ...]`` mode shapes at the same points / DOFs.

    Returns:
        ``[ma, mb]`` MAC values in [0, 1].

    Raises:
        ValueError: If the shapes do not have the same number of DOFs.

    """
    a = np.asarray(phi_a, dtype=float).reshape(len(phi_a), -1)
    b = np.asarray(phi_b, dtype=float).reshape(len(phi_b), -1)
    if a.shape[1] != b.shape[1]:
        raise ValueError(f"DOF count differs: {a.shape[1]} vs {b.shape[1]}")
    cross = a @ b.T
    norm = np.outer(np.einsum("ij,ij->i", a, a), np.einsum("ij,ij->i", b, b))
    return np.divide(cross**2, norm, out=np.zeros_like(cross), where=norm > 0)


@dataclass(frozen=True)
class ModePair:
    """One baseline mode paired with a variant mode by maximum MAC.

    Attributes:
        baseline_mode: 1-based baseline mode number.
        variant_mode: 1-based variant mode number.
        mac: MAC of the pair.
        baseline_hz: Baseline frequency in Hz.
        variant_hz: Variant frequency in Hz.
        shift_pct: (variant - baseline) / baseline in %.
        good: MAC >= the threshold.
        switched: The pair crosses another good pair (order changed).

    """

    baseline_mode: int
    variant_mode: int
    mac: float
    baseline_hz: float
    variant_hz: float
    shift_pct: float
    good: bool
    switched: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict."""
        return asdict(self)


def track_modes(
    mac: np.ndarray,
    baseline_hz: Sequence[float],
    variant_hz: Sequence[float],
    threshold: float = GOOD_MAC,
) -> list[ModePair]:
    """Pair baseline and variant modes by maximum total MAC.

    The assignment maximises the sum of MAC over one-to-one pairs
    (Hungarian algorithm), so a variant mode is never used twice. A pair is
    flagged ``switched`` if it crosses another good pair, i.e. the paired
    modes appear in a different frequency order in the variant.

    Args:
        mac: ``[ma, mb]`` MAC matrix, rows = baseline modes in frequency order.
        baseline_hz: Baseline frequencies in Hz.
        variant_hz: Variant frequencies in Hz.
        threshold: Minimum MAC of a good match.

    Returns:
        One pair per baseline mode that could be assigned, in baseline order.

    """
    rows, cols = linear_sum_assignment(-np.asarray(mac))
    good = [mac[i, j] >= threshold for i, j in zip(rows, cols, strict=True)]
    pairs = []
    for k, (i, j) in enumerate(zip(rows, cols, strict=True)):
        crosses = any(
            good[k] and good[q] and (rows[q] - i) * (cols[q] - j) < 0 for q in range(len(rows))
        )
        fa, fb = float(baseline_hz[i]), float(variant_hz[j])
        pairs.append(
            ModePair(
                baseline_mode=int(i) + 1,
                variant_mode=int(j) + 1,
                mac=float(mac[i, j]),
                baseline_hz=fa,
                variant_hz=fb,
                shift_pct=100.0 * (fb - fa) / fa,
                good=bool(good[k]),
                switched=bool(crosses),
            )
        )
    return pairs


def plot_mac_heatmap(
    mac: np.ndarray,
    path: str | Path,
    row_labels: Sequence[str],
    col_labels: Sequence[str],
    title: str,
    pairs: Sequence[ModePair] = (),
    xlabel: str = "variant mode",
    ylabel: str = "baseline mode",
) -> Path:
    """Save an annotated MAC heatmap (sequential blue ramp) as PNG.

    Args:
        mac: ``[ma, mb]`` MAC matrix.
        path: Output PNG path.
        row_labels: Tick labels of the rows (baseline modes).
        col_labels: Tick labels of the columns (variant modes).
        title: Chart title.
        pairs: Tracked pairs; outlined (solid if good, dashed if not).
        xlabel: Column axis label.
        ylabel: Row axis label.

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ma, mb = mac.shape
    cmap = LinearSegmentedColormap.from_list("mac_blue", MAC_RAMP)
    fig, ax = plt.subplots(figsize=(1.0 + 0.62 * mb, 1.2 + 0.55 * ma), dpi=150)
    im = ax.imshow(mac, cmap=cmap, vmin=0.0, vmax=1.0)
    for i in range(ma):
        for j in range(mb):
            dark = mac[i, j] > 0.55
            ax.text(
                j,
                i,
                f"{mac[i, j]:.2f}",
                ha="center",
                va="center",
                fontsize=7.5,
                color="white" if dark else INK,
            )
    for p in pairs:
        ax.add_patch(
            plt.Rectangle(
                (p.variant_mode - 1.5, p.baseline_mode - 1.5),
                1,
                1,
                fill=False,
                edgecolor=INK,
                linewidth=1.6,
                linestyle="-" if p.good else "--",
            )
        )
    ax.set_xticks(range(mb), col_labels, rotation=45, ha="right", fontsize=7.5)
    ax.set_yticks(range(ma), row_labels, fontsize=7.5)
    ax.set_xlabel(xlabel, color=INK_SECONDARY, fontsize=9)
    ax.set_ylabel(ylabel, color=INK_SECONDARY, fontsize=9)
    ax.tick_params(colors=INK_SECONDARY, length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(title, loc="left", color=INK, fontsize=10)
    cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
    cbar.set_label("MAC", color=INK_SECONDARY, fontsize=8)
    cbar.ax.tick_params(labelsize=7, colors=INK_SECONDARY)
    cbar.outline.set_visible(False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


SENSOR_NPZ = "sensor_modes.npz"


def run_sensor_shapes(run_dir: str | Path) -> np.ndarray:
    """Mode shapes of a run at its virtual sensor grid, cached in the run folder.

    The first call loads mesh + mode shapes, interpolates at
    :func:`sensor_grid` and writes ``sensor_modes.npz`` (points, uv, surface,
    shapes as float32); later calls only read that file (a few kB).

    Args:
        run_dir: Run folder from :func:`nvh_agent.solver.modal.run_modal`.

    Returns:
        ``[m, 96, 3]`` mode shapes at the sensors.

    Raises:
        ValueError: If a sensor point lies outside the mesh.

    """
    from nvh_agent.post.run_data import load_run_modes

    path = Path(run_dir) / SENSOR_NPZ
    if path.is_file():
        with np.load(path) as z:
            return z["shapes"].astype(np.float64)
    modes = load_run_modes(run_dir)
    grid = sensor_grid(modes.design)
    shapes, valid = sample_shapes(modes, grid.points)
    if not valid.all():
        raise ValueError(f"{run_dir}: {int((~valid).sum())} sensor points fall outside the mesh")
    np.savez_compressed(
        path,
        points=grid.points,
        uv=grid.uv,
        surface=grid.surface,
        shapes=shapes.astype(np.float32),
    )
    return shapes
