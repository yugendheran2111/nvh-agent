"""Headless FreeCAD construction of the parametric L bracket.

Units: mm for lengths, t/mm^3 for density, t for mass (see CLAUDE.md).
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from nvh_agent.cad.freecad_env import import_freecad
from nvh_agent.cad.params import (
    BracketParams,
    fillet_cylinders,
    hole_centers,
    rib_legs,
    rib_y_positions,
)

FreeCAD, Part = import_freecad()
Vector = FreeCAD.Vector

GEOM_TOL = 1e-6  # mm, tolerance for geometric face matching


@dataclass(frozen=True)
class MassProperties:
    """Mass properties of a solid.

    Attributes:
        volume: Volume in mm^3.
        mass: Mass in t.
        center_of_gravity: (x, y, z) in mm.

    """

    volume: float
    mass: float
    center_of_gravity: tuple[float, float, float]


@dataclass(frozen=True)
class HoleFaceTag:
    """Cylindrical face belonging to a bolt hole.

    Attributes:
        hole_index: Index of the hole (0-based, ordered by y).
        face_name: FreeCAD sub-element name, e.g. ``"Face12"`` (1-based index).
        center: (x, y) of the hole axis in mm.
        radius: Hole radius in mm.
        axis: Unit axis direction of the cylinder.
        area: Face area in mm^2.
        axis_origin: A 3D point (x, y, z) on the cylinder axis in mm, taken at
            the bottom of the face.
        bbox: Face bounding box (xmin, ymin, zmin, xmax, ymax, zmax) in mm.

    The geometric fields (axis_origin, axis, radius, bbox) identify the face
    after STEP export, where FreeCAD face indices are not preserved.

    """

    hole_index: int
    face_name: str
    center: tuple[float, float]
    radius: float
    axis: tuple[float, float, float]
    area: float
    axis_origin: tuple[float, float, float]
    bbox: tuple[float, float, float, float, float, float]


def _l_profile_points(p: BracketParams) -> list[tuple[float, float]]:
    """Return the closed (x, z) outline of the L section with optional lip."""
    tb, tw = p.base_thickness, p.web_thickness
    length, h, f = p.base_length, p.web_height, p.flange_width
    pts = [(0.0, 0.0), (length, 0.0), (length, tb), (tw, tb)]
    if f > 0:  # lip has the web thickness
        pts += [(tw, h - tw), (f, h - tw), (f, h), (0.0, h)]
    else:
        pts += [(tw, h), (0.0, h)]
    return pts


def _extrude_xz(points: list[tuple[float, float]], y0: float, depth: float) -> Part.Shape:
    """Extrude a closed polygon in the plane y = y0 along +y by ``depth`` mm."""
    verts = [Vector(x, y0, z) for x, z in points]
    wire = Part.makePolygon([*verts, verts[0]])
    return Part.Face(wire).extrude(Vector(0, depth, 0))


def _fillet_inner_corner(solid: Part.Shape, p: BracketParams) -> Part.Shape:
    """Fillet the straight inner edge where web meets base (x = t_web, z = t_base)."""
    tw, tb = p.web_thickness, p.base_thickness
    edges = [
        e
        for e in solid.Edges
        if all(abs(v.X - tw) < GEOM_TOL and abs(v.Z - tb) < GEOM_TOL for v in e.Vertexes)
    ]
    if len(edges) != 1:
        raise RuntimeError(f"expected 1 inner corner edge, found {len(edges)}")
    return solid.makeFillet(p.fillet_radius, edges)


def _rib(p: BracketParams, y0: float) -> Part.Shape:
    """Build one triangular gusset whose hypotenuse joins the two rib legs.

    The profile also covers the corner region inside the L so that the
    boolean union overlaps volumes rather than touching faces.
    """
    tw, tb = p.web_thickness, p.base_thickness
    lx, lz = rib_legs(p)
    pts = [(0.0, 0.0), (tw + lx, 0.0), (tw + lx, tb), (tw, tb + lz), (0.0, tb + lz)]
    return _extrude_xz(pts, y0, p.rib_thickness)


def build_bracket(params: BracketParams) -> Part.Solid:
    """Build the bracket as a single FreeCAD ``Part.Solid``.

    Args:
        params: Validated bracket parameters (mm).

    Returns:
        The bracket solid.

    Raises:
        RuntimeError: If the boolean operations do not yield one valid solid.

    """
    p = params
    body = _extrude_xz(_l_profile_points(p), 0.0, p.base_width)
    if p.fillet_radius > 0:
        body = _fillet_inner_corner(body, p)
    for y0 in rib_y_positions(p):
        body = body.fuse(_rib(p, y0))
    r = p.hole_diameter / 2
    for x, y in hole_centers(p):
        cyl = Part.makeCylinder(r, 3 * p.base_thickness, Vector(x, y, -p.base_thickness))
        body = body.cut(cyl)
    body = body.removeSplitter()
    solids = body.Solids
    if len(solids) != 1:
        raise RuntimeError(f"bracket must be one solid, got {len(solids)}")
    solid = solids[0]
    if not solid.isValid():
        raise RuntimeError("bracket solid failed the OCC validity check")
    return solid


def export_step(shape: Part.Shape, path: str | Path) -> Path:
    """Write ``shape`` to a STEP file (units mm) and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    shape.exportStep(str(path))
    return path


def compute_mass_properties(shape: Part.Shape, rho: float) -> MassProperties:
    """Compute volume (mm^3), mass (t) and centre of gravity (mm).

    Args:
        shape: A FreeCAD solid.
        rho: Density in t/mm^3 (steel: 7.85e-9).

    """
    if rho <= 0:
        raise ValueError(f"density must be positive, got {rho}")
    cog = shape.CenterOfMass
    return MassProperties(
        volume=shape.Volume,
        mass=shape.Volume * rho,
        center_of_gravity=(cog.x, cog.y, cog.z),
    )


def find_bolt_hole_faces(shape: Part.Shape, params: BracketParams) -> list[HoleFaceTag]:
    """Find the cylindrical faces of every bolt hole.

    A face matches a hole when its surface is a cylinder with the hole radius,
    a vertical axis and an axis location at the hole centre.
    """
    r = params.hole_diameter / 2
    centers = hole_centers(params)
    tags: list[HoleFaceTag] = []
    for i, face in enumerate(shape.Faces, start=1):
        surf = face.Surface
        if type(surf).__name__ != "Cylinder" or abs(surf.Radius - r) > 1e-4:
            continue
        axis = surf.Axis
        if abs(abs(axis.z) - 1.0) > 1e-6:
            continue
        loc = surf.Center
        bb = face.BoundBox
        for k, (cx, cy) in enumerate(centers):
            if abs(loc.x - cx) < 1e-4 and abs(loc.y - cy) < 1e-4:
                tags.append(
                    HoleFaceTag(
                        hole_index=k,
                        face_name=f"Face{i}",
                        center=(cx, cy),
                        radius=r,
                        axis=(axis.x, axis.y, axis.z),
                        area=face.Area,
                        axis_origin=(cx, cy, bb.ZMin),
                        bbox=(bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax),
                    )
                )
    return sorted(tags, key=lambda tag: (tag.hole_index, tag.face_name))


TAGS_SCHEMA_VERSION = 2


def write_face_tags(
    tags: list[HoleFaceTag],
    params: BracketParams,
    step_path: str | Path,
    volume: float | None = None,
) -> Path:
    """Write face tags and parameters to ``<step stem>.tags.json``.

    The file holds the bolt-hole faces and the inner-corner fillet as
    geometric cylinders (axis origin, axis direction, radius; lengths in mm)
    so that downstream tools can re-identify them in the STEP geometry.

    Args:
        tags: Bolt-hole faces from :func:`find_bolt_hole_faces`.
        params: Parameters the shape was built from.
        step_path: Path of the exported STEP file.
        volume: CAD solid volume in mm^3, stored as ``cad_volume_mm3`` so that
            later steps can check mesh and solver mass against it.

    Returns:
        Path of the written JSON file.

    """
    step_path = Path(step_path)
    out = step_path.with_suffix(".tags.json")
    payload = {
        "schema_version": TAGS_SCHEMA_VERSION,
        "step_file": step_path.name,
        "units": {"length": "mm"},
        "params": params.to_dict(),
        "bolt_holes": [asdict(t) for t in tags],
        "fillets": fillet_cylinders(params),
        "cad_volume_mm3": volume,
    }
    out.write_text(json.dumps(payload, indent=2))
    return out
