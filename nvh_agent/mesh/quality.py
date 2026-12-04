"""Mesh quality metrics, limits and diagnostics (pure numpy).

Metrics per element:

- scaled Jacobian (Gmsh ``minSJ``): minimum over the element of the
  normalised Jacobian determinant; 1 is ideal, <= 0 means inverted. For
  curved second-order elements it captures distortion from curving.
- gamma (Gmsh ``gamma``): inscribed / circumscribed radius ratio scaled so
  that a regular tetrahedron is 1; small values mean slivers.
- edge ratio: longest / shortest corner edge (an aspect ratio, 1 is ideal).
"""

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class QualityLimits:
    """Thresholds deciding whether a mesh is usable.

    Attributes:
        min_scaled_jacobian: Any element below this is unusable (<= 0 is inverted).
        min_gamma: Any element below this is an unusable sliver.
        poor_scaled_jacobian: Elements below this count as poor.
        poor_gamma: Elements below this count as poor.
        max_poor_fraction: Largest allowed fraction of poor elements (0..1).
        max_elements: Largest allowed element count.

    """

    min_scaled_jacobian: float = 0.01
    min_gamma: float = 0.01
    poor_scaled_jacobian: float = 0.3
    poor_gamma: float = 0.15
    max_poor_fraction: float = 0.02
    max_elements: int = 1_500_000


@dataclass(frozen=True)
class QualityReport:
    """Summary of mesh quality.

    Attributes:
        n_elements: Element count.
        n_nodes: Node count.
        min_scaled_jacobian: Minimum scaled Jacobian.
        mean_scaled_jacobian: Mean scaled Jacobian.
        min_gamma: Minimum gamma.
        mean_gamma: Mean gamma.
        max_edge_ratio: Maximum longest/shortest edge ratio.
        mean_edge_ratio: Mean longest/shortest edge ratio.
        pct_poor_scaled_jacobian: Percent of elements below ``poor_scaled_jacobian``.
        pct_poor_gamma: Percent of elements below ``poor_gamma``.
        mesh_volume: Sum of element volumes in mm^3.
        limits: The limits the report was evaluated against.

    """

    n_elements: int
    n_nodes: int
    min_scaled_jacobian: float
    mean_scaled_jacobian: float
    min_gamma: float
    mean_gamma: float
    max_edge_ratio: float
    mean_edge_ratio: float
    pct_poor_scaled_jacobian: float
    pct_poor_gamma: float
    mesh_volume: float
    limits: QualityLimits

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a JSON-serialisable dict."""
        return asdict(self)


class MeshQualityError(RuntimeError):
    """Raised when a mesh fails its quality limits.

    Attributes:
        report: The failing quality report.
        problems: One line per violated limit.
        suggestion: What to change to get a usable mesh.

    """

    def __init__(self, report: QualityReport, problems: list[str], suggestion: str) -> None:
        """Build the error message from the problems and the suggestion."""
        self.report = report
        self.problems = problems
        self.suggestion = suggestion
        super().__init__("mesh is unusable: " + "; ".join(problems) + f". Suggestion: {suggestion}")


def summarize_quality(
    scaled_jacobian: np.ndarray,
    gamma: np.ndarray,
    edge_ratio: np.ndarray,
    volumes: np.ndarray,
    n_nodes: int,
    limits: QualityLimits | None = None,
) -> QualityReport:
    """Aggregate per-element metrics into a :class:`QualityReport`.

    Args:
        scaled_jacobian: Per-element minimum scaled Jacobian.
        gamma: Per-element gamma.
        edge_ratio: Per-element longest/shortest edge ratio.
        volumes: Per-element volume in mm^3.
        n_nodes: Number of mesh nodes.
        limits: Limits to record with the report (defaults if None).

    Returns:
        The summary report.

    """
    lim = limits or QualityLimits()
    sj, gm = np.asarray(scaled_jacobian), np.asarray(gamma)
    return QualityReport(
        n_elements=len(sj),
        n_nodes=int(n_nodes),
        min_scaled_jacobian=float(sj.min()),
        mean_scaled_jacobian=float(sj.mean()),
        min_gamma=float(gm.min()),
        mean_gamma=float(gm.mean()),
        max_edge_ratio=float(np.max(edge_ratio)),
        mean_edge_ratio=float(np.mean(edge_ratio)),
        pct_poor_scaled_jacobian=float(100.0 * np.mean(sj < lim.poor_scaled_jacobian)),
        pct_poor_gamma=float(100.0 * np.mean(gm < lim.poor_gamma)),
        mesh_volume=float(np.sum(volumes)),
        limits=lim,
    )


def quality_problems(report: QualityReport) -> list[str]:
    """Return one message per limit the report violates (empty if usable)."""
    lim = report.limits
    problems = []
    if report.n_elements > lim.max_elements:
        problems.append(f"{report.n_elements} elements exceed max_elements={lim.max_elements}")
    if report.min_scaled_jacobian < lim.min_scaled_jacobian:
        kind = "inverted elements" if report.min_scaled_jacobian <= 0 else "distorted elements"
        problems.append(
            f"{kind}: min scaled Jacobian {report.min_scaled_jacobian:.3f} "
            f"< {lim.min_scaled_jacobian}"
        )
    if report.min_gamma < lim.min_gamma:
        problems.append(f"sliver elements: min gamma {report.min_gamma:.3f} < {lim.min_gamma}")
    poor = max(report.pct_poor_scaled_jacobian, report.pct_poor_gamma)
    if poor > 100.0 * lim.max_poor_fraction:
        problems.append(f"{poor:.2f}% poor elements exceed {100.0 * lim.max_poor_fraction:.2f}%")
    return problems


def suggest_fix(
    report: QualityReport,
    element_size: float,
    bad_near_fillet: float,
    bad_near_hole: float,
    params: dict[str, Any],
) -> str:
    """Suggest a parameter change for an unusable mesh.

    Args:
        report: The failing report.
        element_size: Global element size in mm.
        bad_near_fillet: Fraction (0..1) of bad elements within reach of a fillet.
        bad_near_hole: Fraction (0..1) of bad elements within reach of a bolt hole.
        params: CAD parameters (``fillet_radius``, ``hole_diameter``, ...; mm).

    Returns:
        A one-sentence suggestion.

    """
    if report.n_elements > report.limits.max_elements:
        return f"increase element_size (now {element_size} mm) to reduce the element count"
    r = float(params.get("fillet_radius", 0.0))
    if bad_near_fillet >= 0.5 and r > 0:
        if r < element_size:
            return (
                f"fillet_radius={r} mm is too small for element_size={element_size} mm: "
                f"reduce element_size to <= {r} mm, keep local refinement on, "
                f"or set fillet_radius=0"
            )
        return "enable or strengthen local refinement near the fillet (smaller refinement)"
    d = float(params.get("hole_diameter", 0.0))
    if bad_near_hole >= 0.5 and d > 0:
        return (
            f"hole_diameter={d} mm is coarsely resolved by element_size={element_size} mm: "
            f"reduce element_size or enable local refinement near the bolt holes"
        )
    ts = [
        float(params[k])
        for k in ("base_thickness", "web_thickness", "wall_thickness")
        if k in params
    ]
    t = min(ts) if ts else 0.0
    if t > 0 and element_size > 2 * t:
        return (
            f"element_size={element_size} mm is large compared with the thinnest wall "
            f"({t} mm, base_thickness / web_thickness): reduce element_size to about {t} mm"
        )
    return f"reduce element_size (now {element_size} mm) or check the geometry for tiny features"
