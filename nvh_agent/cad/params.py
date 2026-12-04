"""Bracket parameter model, validation and derived layout.

This module is pure Python (no FreeCAD import) so that parameter validation
and layout logic can be tested without CAD tools installed.

Geometry convention (all lengths in mm):

- x: along the base flange, away from the web (0 .. base_length)
- y: across the bracket width (0 .. base_width)
- z: up the web (0 .. web_height)

The bracket is an L section extruded along y: a horizontal base flange
(bolted to the body through a row of holes near its free edge) and a
vertical web at x = 0. An optional return lip of length ``flange_width``
runs along the top of the web in +x. ``rib_count`` triangular gussets join
web and base, evenly spaced across the width.

The base flange is ``base_thickness`` thick (z = 0 .. base_thickness); the
web and the lip are ``web_thickness`` thick (x = 0 .. web_thickness for the
web, z = web_height - web_thickness .. web_height for the lip). Until step 7
one ``wall_thickness`` set both; :func:`params_from_dict` still reads stored
designs with that key.
"""

from dataclasses import asdict, dataclass, fields
from typing import Any

# Parameter name -> (min, max), inclusive. Units: mm except counts and ratio.
PARAM_RANGES: dict[str, tuple[float, float]] = {
    "base_length": (30.0, 300.0),
    "base_width": (20.0, 300.0),
    "web_height": (30.0, 300.0),
    "base_thickness": (1.0, 15.0),
    "web_thickness": (1.0, 15.0),
    "rib_count": (0, 6),
    "rib_thickness": (1.0, 15.0),
    "rib_height_ratio": (0.1, 0.95),
    "flange_width": (0.0, 100.0),
    "hole_diameter": (3.0, 25.0),
    "hole_count": (2, 4),
    "fillet_radius": (0.0, 20.0),
}

INTEGER_PARAMS = frozenset({"rib_count", "hole_count"})

# Hole centre distance from the free edge of the base, in hole diameters.
HOLE_EDGE_FACTOR = 1.5
# Minimum centre-to-centre hole pitch, in hole diameters.
HOLE_PITCH_FACTOR = 2.0


@dataclass(frozen=True)
class BracketParams:
    """Design parameters of the L bracket. Lengths in mm.

    Attributes:
        base_length: Base flange length along x, measured from the web outer face.
        base_width: Bracket width along y.
        web_height: Web height along z, measured from the base underside.
        base_thickness: Thickness of the base flange (along z).
        web_thickness: Thickness of the web and the lip (along x / z).
        rib_count: Number of triangular stiffening ribs (0 disables ribs).
        rib_thickness: Rib thickness along y.
        rib_height_ratio: Rib leg length as a fraction of the available
            length on the web (z) and on the base up to the bolt-hole keep-out (x).
        flange_width: Length of the return lip at the web top along x
            (0 disables the lip).
        hole_diameter: Bolt-hole diameter.
        hole_count: Number of bolt holes in one row across the width (2 to 4).
        fillet_radius: Inner web-to-base corner fillet radius (0 disables).

    """

    base_length: float = 80.0
    base_width: float = 80.0
    web_height: float = 70.0
    base_thickness: float = 4.0
    web_thickness: float = 4.0
    rib_count: int = 2
    rib_thickness: float = 3.0
    rib_height_ratio: float = 0.6
    flange_width: float = 15.0
    hole_diameter: float = 8.5
    hole_count: int = 2
    fillet_radius: float = 4.0

    def __post_init__(self) -> None:
        """Validate ranges and cross-parameter constraints.

        Raises:
            ValueError: If any parameter is out of range, of the wrong type,
                or the combination is geometrically infeasible.

        """
        for f in fields(self):
            _check_range(f.name, getattr(self, f.name))
        _check_constraints(self)

    def to_dict(self) -> dict[str, Any]:
        """Return parameters as a plain dict."""
        return asdict(self)


def _check_range(name: str, value: object) -> None:
    """Raise ValueError if one parameter has a bad type or is out of range."""
    lo, hi = PARAM_RANGES[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a number, got {value!r}")
    if name in INTEGER_PARAMS and int(value) != value:
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if not lo <= value <= hi:
        raise ValueError(f"{name}={value} is out of range [{lo}, {hi}]")


def _check_constraints(p: BracketParams) -> None:
    """Raise ValueError if the parameter combination is infeasible."""
    limit = min(p.base_length, p.web_height, p.base_width) / 3
    for name in ("base_thickness", "web_thickness"):
        t = getattr(p, name)
        if t > limit:
            raise ValueError(
                f"{name}={t} is too thick: must be at most 1/3 of "
                f"base_length, web_height and base_width (here {limit:.2f})"
            )
    tw = p.web_thickness
    if p.flange_width != 0 and not tw < p.flange_width <= p.base_length:
        raise ValueError(
            f"flange_width={p.flange_width} must be 0 (no lip) or in "
            f"(web_thickness={tw}, base_length={p.base_length}]"
        )
    pitch = p.base_width / p.hole_count
    if pitch < HOLE_PITCH_FACTOR * p.hole_diameter:
        raise ValueError(
            f"{p.hole_count} holes of diameter {p.hole_diameter} do not fit across "
            f"base_width={p.base_width}: pitch {pitch:.2f} < "
            f"{HOLE_PITCH_FACTOR} x hole_diameter"
        )
    if rib_x_available(p) <= 0:
        raise ValueError(
            f"base_length={p.base_length} leaves no room between the web and the "
            f"bolt-hole keep-out for hole_diameter={p.hole_diameter}"
        )
    if p.rib_count * p.rib_thickness > 0.5 * p.base_width:
        raise ValueError(
            f"rib_count x rib_thickness = {p.rib_count * p.rib_thickness} exceeds "
            f"half of base_width={p.base_width}"
        )
    max_fillet = 0.5 * min(rib_x_available(p), rib_z_available(p))
    if p.fillet_radius > max_fillet:
        raise ValueError(
            f"fillet_radius={p.fillet_radius} too large: at most {max_fillet:.2f} "
            f"for this base_length / web_height"
        )


def hole_x(p: BracketParams) -> float:
    """Return the x coordinate (mm) of the bolt-hole row centre line."""
    return p.base_length - HOLE_EDGE_FACTOR * p.hole_diameter


def hole_centers(p: BracketParams) -> list[tuple[float, float]]:
    """Return (x, y) centres in mm of the bolt holes, evenly spaced across the width."""
    pitch = p.base_width / p.hole_count
    return [(hole_x(p), pitch * (i + 0.5)) for i in range(p.hole_count)]


def rib_x_available(p: BracketParams) -> float:
    """Return the base length (mm) available to a rib.

    Measured from the web inner face to a keep-out of one hole radius beyond
    the bolt-hole edge.
    """
    return hole_x(p) - p.hole_diameter - p.web_thickness


def rib_z_available(p: BracketParams) -> float:
    """Return the web height (mm) available to a rib.

    Measured from the base top face to the underside of the lip (if any).
    """
    lip = p.web_thickness if p.flange_width > 0 else 0.0
    return p.web_height - p.base_thickness - lip


def rib_legs(p: BracketParams) -> tuple[float, float]:
    """Return the rib leg lengths (along x on the base, along z on the web) in mm."""
    return (
        p.rib_height_ratio * rib_x_available(p),
        p.rib_height_ratio * rib_z_available(p),
    )


def rib_y_positions(p: BracketParams) -> list[float]:
    """Return the y coordinate (mm) of the lower face of each rib, evenly spaced."""
    spacing = p.base_width / (p.rib_count + 1)
    return [spacing * (i + 1) - p.rib_thickness / 2 for i in range(p.rib_count)]


def fillet_cylinders(p: BracketParams) -> list[dict[str, Any]]:
    """Describe the inner-corner fillet as a geometric cylinder.

    Returns:
        An empty list if ``fillet_radius`` is 0, else one dict with
        ``axis_origin`` (mm), unit ``axis`` and ``radius`` (mm). The fillet
        axis runs along y through (web_thickness + r, 0, base_thickness + r).

    """
    r = p.fillet_radius
    if r == 0:
        return []
    tw, tb = p.web_thickness, p.base_thickness
    return [{"axis_origin": (tw + r, 0.0, tb + r), "axis": (0.0, 1.0, 0.0), "radius": r}]


LEGACY_KEYS = {"wall_thickness": ("base_thickness", "web_thickness")}


def params_from_dict(design: dict[str, Any]) -> BracketParams:
    """Build parameters from a stored design dict, mapping legacy keys.

    Designs written before step 7 carry ``wall_thickness`` (one thickness for
    base, web and lip); it maps to equal ``base_thickness`` and ``web_thickness``.

    Args:
        design: Parameter dict as stored in run / deck meta (mm).

    Returns:
        Validated parameters.

    """
    d = dict(design)
    for old, new in LEGACY_KEYS.items():
        if old in d:
            value = d.pop(old)
            for key in new:
                d.setdefault(key, value)
    return BracketParams(**d)
