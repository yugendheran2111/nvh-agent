"""Geometric feature descriptions and surface matching (pure numpy).

Bolt holes and fillets are described as cylinders (axis origin, axis
direction, radius; mm) in the ``.tags.json`` written by the CAD step. A CAD
face is re-identified in any other tool by sampling points on candidate
surfaces and checking that every sample lies on the cylinder; face indices
are never relied on.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

# Absolute / relative tolerance on point-to-cylinder distance.
MATCH_ABS_TOL = 1e-3  # mm
MATCH_REL_TOL = 1e-4  # fraction of the radius


@dataclass(frozen=True)
class Cylinder:
    """An infinite cylinder in mm.

    Attributes:
        origin: A point on the axis.
        axis: Unit axis direction.
        radius: Radius.
        label: Feature label, e.g. ``"hole"`` or ``"fillet"``.
        index: Feature index (hole index for holes).

    """

    origin: tuple[float, float, float]
    axis: tuple[float, float, float]
    radius: float
    label: str
    index: int

    def distance_to_axis(self, points: np.ndarray) -> np.ndarray:
        """Return the distance (mm) of each point ``[n, 3]`` to the axis line."""
        d = np.asarray(self.axis, dtype=float)
        d = d / np.linalg.norm(d)
        rel = np.asarray(points, dtype=float) - np.asarray(self.origin, dtype=float)
        return np.linalg.norm(rel - np.outer(rel @ d, d), axis=1)

    def contains(self, points: np.ndarray) -> bool:
        """Return True if every point ``[n, 3]`` lies on the cylinder surface."""
        tol = max(MATCH_ABS_TOL, MATCH_REL_TOL * self.radius)
        dev = np.abs(self.distance_to_axis(points) - self.radius)
        return bool(len(dev) > 0 and dev.max() < tol)


@dataclass(frozen=True)
class FeatureTags:
    """Feature description loaded from a ``.tags.json`` file.

    Attributes:
        holes: One cylinder per bolt hole, ordered by hole index.
        hole_face_count: Number of CAD faces that make up the bolt holes.
        fillets: Fillet cylinders (may be empty).
        params: CAD parameters the geometry was built from.
        cad_volume: CAD solid volume in mm^3, if the tag file records it.

    """

    holes: tuple[Cylinder, ...]
    hole_face_count: int
    fillets: tuple[Cylinder, ...]
    params: dict[str, Any]
    cad_volume: float | None = None


def load_feature_tags(path: str | Path) -> FeatureTags:
    """Read bolt-hole and fillet cylinders from a ``.tags.json`` file.

    Files written before ``axis_origin`` existed (schema 1) are accepted: the
    axis origin is then taken at the hole centre on z = 0.

    Args:
        path: Path to the JSON file.

    Returns:
        The parsed feature tags.

    Raises:
        ValueError: If the file has no bolt holes.

    """
    data = json.loads(Path(path).read_text())
    faces = data.get("bolt_holes", [])
    if not faces:
        raise ValueError(f"{path}: no bolt_holes in tag file")
    holes: dict[int, Cylinder] = {}
    for face in faces:
        k = int(face["hole_index"])
        origin = face.get("axis_origin") or (*face["center"], 0.0)
        holes[k] = Cylinder(tuple(origin), tuple(face["axis"]), float(face["radius"]), "hole", k)
    fillets = tuple(
        Cylinder(tuple(f["axis_origin"]), tuple(f["axis"]), float(f["radius"]), "fillet", i)
        for i, f in enumerate(data.get("fillets", []))
    )
    return FeatureTags(
        holes=tuple(holes[k] for k in sorted(holes)),
        hole_face_count=len(faces),
        fillets=fillets,
        params=data.get("params", {}),
        cad_volume=data.get("cad_volume_mm3"),
    )


def match_surfaces(
    samples: dict[int, np.ndarray], cylinders: tuple[Cylinder, ...]
) -> dict[int, list[int]]:
    """Assign surfaces to the cylinders their sample points lie on.

    Args:
        samples: Surface id -> sampled points ``[n, 3]`` on that surface (mm).
        cylinders: Candidate cylinders.

    Returns:
        Cylinder index (position in ``cylinders``) -> sorted surface ids.

    """
    out: dict[int, list[int]] = {i: [] for i in range(len(cylinders))}
    for sid, pts in samples.items():
        for i, cyl in enumerate(cylinders):
            if cyl.contains(pts):
                out[i].append(sid)
                break
    return {i: sorted(v) for i, v in out.items()}
