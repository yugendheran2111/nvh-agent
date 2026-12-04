"""Mode classification for the L bracket: effective mass + deformation pattern.

Each mode gets

- effective mass per direction as % of the part mass (from ccx ``.dat``)
  and the cumulative % over modes;
- a *member deformation share*: nodes are split into members (base flange,
  web, lip, ribs) from the design parameters; per member a mass-weighted
  rigid-body motion is fitted to the mode shape and the residual (the
  member's own flexing) is measured. The shares say which member bends;
- a *label*:

  ``fore_aft``   global motion in the x-z plane (rotation about y),
                 translational effective mass x + z dominant;
  ``lateral``    global motion in y (rotation about x);
  ``torsion_z``  little translational effective mass; the top of the web
                 rotates about z (its two ends move opposite in x) more than
                 it translates, by at least TORSION_MIN_FRACTION of the peak
                 displacement of the mode;
  ``local_<member>``  little effective mass and the motion is the flexing
                 of one member (panel / rib / lip mode).

Labels are numbered per family in frequency order (``fore_aft_1``,
``fore_aft_2``, ...). Thresholds are named constants below.

Units: mm, t; effective mass in % of the part mass.
"""

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.cad.params import params_from_dict, rib_y_positions
from nvh_agent.post.run_data import RunModes, load_run_modes, save_run
from nvh_agent.solver.modal import RunResult

GLOBAL_MASS_PCT = 5.0  # translational effective mass above this -> global mode
TOP_FRACTION = 0.25  # top band of the web (fraction of web height) for torsion
TORSION_RATIO = 1.0  # rotation-about-z motion vs translation of the top band
TORSION_MIN_FRACTION = 0.2  # top-band twist motion vs peak displacement of the mode
MEMBERS = ("base", "web", "lip", "ribs")


@dataclass(frozen=True)
class ModeLabel:
    """Classification of one mode.

    Attributes:
        mode: 1-based mode number.
        frequency_hz: Frequency in Hz.
        label: Family label with running number, e.g. ``"fore_aft_1"``.
        family: ``fore_aft``, ``lateral``, ``torsion_z`` or ``local_<member>``.
        description: Human-readable description.
        flexing_member: Member with the largest deformation share.
        member_share: Member -> share (0..1) of the mode's deformation.
        eff_mass_pct: Effective mass in % of part mass for x, y, z.
        cum_eff_mass_pct: Cumulative effective mass % (x, y, z) up to this mode.

    """

    mode: int
    frequency_hz: float
    label: str
    family: str
    description: str
    flexing_member: str
    member_share: dict[str, float]
    eff_mass_pct: tuple[float, float, float]
    cum_eff_mass_pct: tuple[float, float, float]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict (tuples as lists, as after a JSON round trip)."""
        d = asdict(self)
        d["eff_mass_pct"] = list(self.eff_mass_pct)
        d["cum_eff_mass_pct"] = list(self.cum_eff_mass_pct)
        return d


def bracket_members(coords: np.ndarray, design: dict[str, Any]) -> dict[str, np.ndarray]:
    """Assign each node to a bracket member.

    Args:
        coords: ``[n, 3]`` node coordinates in mm (bracket frame of step 2).
        design: Bracket parameters (``BracketParams`` fields).

    Returns:
        Member -> boolean mask. Every node belongs to exactly one member;
        ``lip`` / ``ribs`` masks are empty if the design has none.

    """
    p = params_from_dict(design)
    tb, tw = p.base_thickness, p.web_thickness
    x, y, z = coords.T
    tol = 1e-6
    if p.flange_width > 0:
        lip = (z >= p.web_height - tw - tol) & (x > tw + tol)
    else:
        lip = np.zeros_like(x, dtype=bool)
    in_rib = np.zeros_like(x, dtype=bool)
    for y0 in rib_y_positions(p):
        in_rib |= (y >= y0 - tol) & (y <= y0 + p.rib_thickness + tol)
    ribs = in_rib & (x > tw + tol) & (z > tb + tol) & ~lip
    base = (z <= tb + tol) & ~ribs
    web = ~(base | ribs | lip)
    return {"base": base, "web": web, "lip": lip, "ribs": ribs}


def rigid_fit(
    coords: np.ndarray, u: np.ndarray, w: np.ndarray
) -> tuple[np.ndarray, np.ndarray, float]:
    """Weighted least-squares fit of a small rigid motion u = a + theta x (r - c).

    Args:
        coords: ``[n, 3]`` positions (mm).
        u: ``[n, 3]`` displacements.
        w: ``[n]`` weights.

    Returns:
        Translation ``a`` at the weighted centroid, rotation vector ``theta``
        and the weighted residual sum of squares (the flexing part).

    """
    c = np.average(coords, axis=0, weights=w)
    r = coords - c
    n = len(r)
    rows = np.zeros((n, 3, 6))
    rows[:, :, :3] = np.eye(3)
    # theta x r = [[0, r_z, -r_y], [-r_z, 0, r_x], [r_y, -r_x, 0]] @ theta
    rows[:, 0, 4], rows[:, 0, 5] = r[:, 2], -r[:, 1]
    rows[:, 1, 3], rows[:, 1, 5] = -r[:, 2], r[:, 0]
    rows[:, 2, 3], rows[:, 2, 4] = r[:, 1], -r[:, 0]
    sw = np.sqrt(np.repeat(w, 3))
    a_mat = rows.reshape(-1, 6) * sw[:, None]
    b = u.reshape(-1) * sw
    sol, *_ = np.linalg.lstsq(a_mat, b, rcond=None)
    resid = b - a_mat @ sol
    return sol[:3], sol[3:], float(resid @ resid)


def effective_mass_pct(effective_mass: np.ndarray, part_mass: float) -> np.ndarray:
    """Translational effective mass ``[m, 3]`` as % of the part mass."""
    return 100.0 * np.asarray(effective_mass)[:, :3] / part_mass


def classify_modes(
    coords: np.ndarray,
    shapes: np.ndarray,
    frequencies: np.ndarray,
    weights: np.ndarray,
    design: dict[str, Any],
    eff_pct: np.ndarray,
) -> list[ModeLabel]:
    """Label every mode of a bracket.

    Args:
        coords: ``[n, 3]`` node coordinates (mm).
        shapes: ``[m, n, 3]`` mode shapes at those nodes.
        frequencies: ``[m]`` frequencies in Hz.
        weights: ``[n]`` nodal mass weights.
        design: Bracket parameters.
        eff_pct: ``[m, 3]`` translational effective mass in % of part mass.

    Returns:
        One label per mode, in frequency order.

    """
    members = {k: v for k, v in bracket_members(coords, design).items() if v.sum() >= 4}
    p = params_from_dict(design)
    top = members["web"].copy()
    top &= coords[:, 2] >= p.web_height * (1.0 - TOP_FRACTION)
    if "lip" in members:
        top |= members["lip"]
    half_width = p.base_width / 2.0
    cum = np.cumsum(eff_pct, axis=0)
    counts: dict[str, int] = {}
    labels = []
    for k, u in enumerate(shapes):
        resid = {}
        for name, mask in members.items():
            *_, rss = rigid_fit(coords[mask], u[mask], weights[mask])
            resid[name] = rss
        total = sum(resid.values()) or 1.0
        share = {name: resid[name] / total for name in resid}
        flexing = max(share, key=share.get)
        fx, fy, fz = eff_pct[k]
        a, theta, _ = rigid_fit(coords[top], u[top], weights[top])
        twist = abs(theta[2]) * half_width
        peak = float(np.linalg.norm(u, axis=1).max())
        if fx + fy + fz >= GLOBAL_MASS_PCT:
            family = "lateral" if fy > fx + fz else "fore_aft"
        elif twist >= max(TORSION_RATIO * np.linalg.norm(a), TORSION_MIN_FRACTION * peak):
            family = "torsion_z"
        else:
            family = f"local_{flexing}"
        counts[family] = counts.get(family, 0) + 1
        labels.append(
            ModeLabel(
                mode=k + 1,
                frequency_hz=float(frequencies[k]),
                label=f"{family}_{counts[family]}",
                family=family,
                description=_describe(family, flexing),
                flexing_member=flexing,
                member_share={n: round(float(s), 4) for n, s in share.items()},
                eff_mass_pct=tuple(float(v) for v in eff_pct[k]),
                cum_eff_mass_pct=tuple(float(v) for v in cum[k]),
            )
        )
    return labels


_MEMBER_NAMES = {"base": "base flange", "web": "web", "lip": "lip", "ribs": "ribs"}


def _describe(family: str, flexing: str) -> str:
    """Human-readable description of a family and its flexing member."""
    member = _MEMBER_NAMES[flexing]
    if family == "fore_aft":
        return f"global fore-aft bending (x-z plane, about y); {member} flexing"
    if family == "lateral":
        return f"global lateral bending (y, about x); {member} flexing"
    if family == "torsion_z":
        return f"torsion about z (web top ends move opposite in x); {member} flexing"
    return f"local {member} mode (low effective mass)"


def label_modes(modes: RunModes) -> list[ModeLabel]:
    """Classify the modes of a loaded run.

    Args:
        modes: Mesh and mode shapes of a run with effective mass in its result.

    Returns:
        One label per mode.

    Raises:
        ValueError: If the run has no effective-mass table or part mass.

    """
    res = modes.result
    if not res.effective_mass or not res.mass_ccx_t:
        raise ValueError(f"{res.run_id}: effective mass or part mass missing")
    eff = effective_mass_pct(np.asarray(res.effective_mass), res.mass_ccx_t)
    return classify_modes(
        modes.mesh.coords, modes.shapes, modes.frequencies, modes.node_weights(), modes.design, eff
    )


def label_run(run: RunResult | str | Path, save: bool = True) -> list[ModeLabel]:
    """Classify a run's modes and store them in its ``result.json``.

    Args:
        run: Run result or run folder.
        save: Write the labels into ``result.json`` (field ``mode_labels``).

    Returns:
        The labels.

    """
    modes = load_run_modes(run)
    labels = label_modes(modes)
    modes.result.mode_labels = [lab.to_dict() for lab in labels]
    if isinstance(run, RunResult):
        run.mode_labels = modes.result.mode_labels
    if save:
        save_run(modes.result)
    return labels
