"""Analytical validation of the modal solver on a clamped-free cantilever.

Euler-Bernoulli bending frequencies of a cantilever (clamped at x = 0):

    f_n = (beta_n L)^2 / (2 pi L^2) * sqrt(E I / (rho A))

with beta_1 L = 1.87510407 and beta_2 L = 4.69409113 (roots of
cos(bL) cosh(bL) = -1). For a solid b x h section (b along y, h along z),
bending that deflects in z uses I = b h^3 / 12 and bending that deflects in y
uses I = h b^3 / 12, so with b != h the two directions have distinct
frequencies. sqrt(I / A) = depth / sqrt(12) with depth = h or b.

FE modes are matched to (direction, order) from their mode shapes, never from
their position in the frequency list: the displacement field is averaged
over cross-section slices along the beam axis, the dominant component gives
the type (bending y / bending z / axial / torsion) and the number of sign
changes of the slice-averaged deflection gives the bending order.

Units: mm, t, s, MPa; frequencies in Hz.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.mesh.box import mesh_box
from nvh_agent.mesh.ccx_deck import write_ccx_deck
from nvh_agent.solver.modal import run_modal
from nvh_agent.units import STEEL, IsotropicMaterial

BETA_L = (1.8751040687119611, 4.6940911329741745)  # cantilever roots, modes 1 and 2
N_SLICES = 40  # cross-section slices for mode identification
SIGN_THRESHOLD = 0.05  # slice values below this fraction of the peak are ignored


@dataclass(frozen=True)
class CantileverSpec:
    """Solid rectangular cantilever, clamped at x = 0 (mm).

    Attributes:
        length: Length L along x.
        width: Section width b along y.
        height: Section height h along z.

    """

    length: float = 300.0
    width: float = 10.0
    height: float = 6.0

    def __post_init__(self) -> None:
        """Require positive dimensions, b != h and slenderness L / max(b, h) >= 20.

        Raises:
            ValueError: If the beam is not a valid Euler-Bernoulli test case.

        """
        if min(self.length, self.width, self.height) <= 0:
            raise ValueError("cantilever dimensions must be positive")
        if self.width == self.height:
            raise ValueError("width must differ from height to separate the two directions")
        if self.length / max(self.width, self.height) < 20:
            raise ValueError("L / max(b, h) must be >= 20 for Euler-Bernoulli theory")


@dataclass(frozen=True)
class ModeId:
    """Identification of one FE mode from its shape.

    Attributes:
        index: 0-based mode index in the FE result.
        frequency: FE frequency in Hz.
        kind: ``"bending"``, ``"axial"`` or ``"torsion"``.
        direction: Deflection direction ``"y"`` / ``"z"`` for bending, else None.
        order: Bending order (1, 2, ...), else None.
        dominance: Share (0..1) of the dominant component among y, z, axial
            and torsion measures.

    """

    index: int
    frequency: float
    kind: str
    direction: str | None
    order: int | None
    dominance: float


def analytical_frequency(
    spec: CantileverSpec, direction: str, order: int, material: IsotropicMaterial = STEEL
) -> float:
    """Euler-Bernoulli bending frequency in Hz.

    Args:
        spec: Beam geometry (mm).
        direction: ``"z"`` (deflection along z, I = b h^3 / 12) or ``"y"``
            (deflection along y, I = h b^3 / 12).
        order: Bending mode number, 1 or 2.
        material: Material (MPa, t/mm^3).

    Returns:
        The frequency in Hz.

    """
    depth = {"z": spec.height, "y": spec.width}[direction]
    beta = BETA_L[order - 1]
    radius_of_gyration = depth / math.sqrt(12.0)  # sqrt(I / A)
    return (
        beta**2
        / (2.0 * math.pi * spec.length**2)
        * math.sqrt(material.youngs_modulus / material.density)
        * radius_of_gyration
    )


def _sign_changes(values: np.ndarray) -> int:
    """Count sign changes, ignoring entries below SIGN_THRESHOLD of the peak."""
    peak = np.max(np.abs(values))
    signs = np.sign(values[np.abs(values) >= SIGN_THRESHOLD * peak])
    return int(np.sum(signs[1:] != signs[:-1]))


def identify_mode(
    coords: np.ndarray, shape: np.ndarray, spec: CantileverSpec, index: int, frequency: float
) -> ModeId:
    """Classify one cantilever mode shape.

    Args:
        coords: ``[n, 3]`` node coordinates in mm.
        shape: ``[n, 3]`` mode shape displacements.
        spec: Beam geometry.
        index: Mode index (for the result).
        frequency: Mode frequency in Hz (for the result).

    Returns:
        The identification.

    """
    yc, zc = spec.width / 2, spec.height / 2
    dy, dz = coords[:, 1] - yc, coords[:, 2] - zc
    edges = np.linspace(0.0, spec.length, N_SLICES + 1)
    slot = np.clip(np.digitize(coords[:, 0], edges) - 1, 0, N_SLICES - 1)
    means = np.zeros((N_SLICES, 4))  # ux, uy, uz, twist * r_g
    r_g = math.sqrt((spec.width**2 + spec.height**2) / 12.0)
    for k in range(N_SLICES):
        sel = slot == k
        if not np.any(sel):
            continue
        u = shape[sel]
        r2 = np.mean(dy[sel] ** 2 + dz[sel] ** 2)
        twist = np.mean(dy[sel] * u[:, 2] - dz[sel] * u[:, 1]) / r2
        means[k] = [u[:, 0].mean(), u[:, 1].mean(), u[:, 2].mean(), twist * r_g]
    energy = np.sum(means**2, axis=0)
    share = energy / energy.sum()
    dominant = int(np.argmax(share))
    if dominant in (1, 2):
        return ModeId(
            index=index,
            frequency=frequency,
            kind="bending",
            direction="y" if dominant == 1 else "z",
            order=_sign_changes(means[:, dominant]) + 1,
            dominance=float(share[dominant]),
        )
    return ModeId(
        index=index,
        frequency=frequency,
        kind="axial" if dominant == 0 else "torsion",
        direction=None,
        order=None,
        dominance=float(share[dominant]),
    )


def find_bending_mode(modes: Sequence[ModeId], direction: str, order: int) -> ModeId:
    """Return the unique mode identified as bending ``order`` in ``direction``.

    Raises:
        LookupError: If no or several modes match.

    """
    hits = [
        m for m in modes if m.kind == "bending" and m.direction == direction and m.order == order
    ]
    if len(hits) != 1:
        raise LookupError(
            f"expected one bending mode {direction}{order}, found {len(hits)}: "
            f"{[(m.index, m.kind, m.direction, m.order) for m in modes]}"
        )
    return hits[0]


def run_cantilever(
    spec: CantileverSpec,
    element_size: float,
    work_dir: str | Path,
    n_modes: int = 10,
    material: IsotropicMaterial = STEEL,
) -> dict[str, Any]:
    """Mesh, solve and compare one cantilever against Euler-Bernoulli theory.

    Args:
        spec: Beam geometry (mm).
        element_size: Element size in mm.
        work_dir: Folder for decks (``decks/``) and runs (``runs/``).
        n_modes: Modes to extract (enough to contain both directions' f2).
        material: Material (default steel, the deck material).

    Returns:
        A row: element size, mesh counts, wall time, run id, the identified
        modes and per target ``(direction, order)`` the FE and analytical
        frequency and relative error.

    """
    work = Path(work_dir)
    mesh = mesh_box(spec.length, spec.width, spec.height, element_size)
    deck = write_ccx_deck(mesh, work / "decks" / f"cantilever_{element_size:g}mm.inp", material)
    result = run_modal(deck, n_modes, runs_root=work / "runs")
    node_ids, shapes = result.load_modes()
    coords = mesh.coords[np.searchsorted(mesh.node_ids, node_ids)]
    modes = [
        identify_mode(coords, shapes[i], spec, i, result.frequencies[i])
        for i in range(len(result.frequencies))
    ]
    targets = {}
    for direction in ("z", "y"):
        for order in (1, 2):
            fe = find_bending_mode(modes, direction, order)
            ref = analytical_frequency(spec, direction, order, material)
            targets[f"f{order}_{direction}"] = {
                "mode_index": fe.index,
                "fe_hz": fe.frequency,
                "analytical_hz": ref,
                "rel_error": (fe.frequency - ref) / ref,
                "dominance": fe.dominance,
            }
    return {
        "element_size_mm": element_size,
        "n_elements": len(mesh.element_ids),
        "n_nodes": len(mesh.node_ids),
        "run_id": result.run_id,
        "wall_time_s": result.wall_time_s,
        "cached": result.cached,
        "mass_rel_error": result.mass_rel_error,
        "modes": [m.__dict__ for m in modes],
        "targets": targets,
    }


def cantilever_convergence(
    spec: CantileverSpec, sizes: Sequence[float], work_dir: str | Path, n_modes: int = 10
) -> list[dict[str, Any]]:
    """Run :func:`run_cantilever` for each element size (coarse to fine)."""
    return [run_cantilever(spec, s, work_dir, n_modes) for s in sizes]
