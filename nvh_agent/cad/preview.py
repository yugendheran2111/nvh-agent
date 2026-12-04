"""Headless PNG preview of a FreeCAD shape via tessellation and PyVista.

Rendering is off-screen (no window), so it runs in scripts, tests and CI.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pyvista as pv

if TYPE_CHECKING:
    import Part

SURFACE_COLOR = "#8c9eb8"
WINDOW_SIZE = (900, 700)  # pixels


def tessellate(shape: Part.Shape, tolerance: float = 0.2) -> tuple[np.ndarray, np.ndarray]:
    """Triangulate a FreeCAD shape.

    Args:
        shape: FreeCAD shape to triangulate.
        tolerance: Maximum chordal deviation in mm.

    Returns:
        Vertices ``[n, 3]`` in mm and triangle vertex indices ``[m, 3]``.
    """
    verts, tris = shape.tessellate(tolerance)
    v = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    return v, np.asarray(tris, dtype=int)


def to_polydata(vertices: np.ndarray, triangles: np.ndarray) -> pv.PolyData:
    """Build a PyVista surface mesh from vertices (mm) and triangle indices."""
    faces = np.hstack([np.full((len(triangles), 1), 3), triangles]).ravel()
    return pv.PolyData(vertices, faces)


def render_preview(shape: Part.Shape, path: str | Path, title: str = "") -> Path:
    """Render an isometric PNG preview of ``shape`` off-screen.

    Args:
        shape: FreeCAD shape to render (mm).
        path: Output PNG path; parent directories are created.
        title: Optional caption drawn in the upper-left corner.

    Returns:
        The written PNG path.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mesh = to_polydata(*tessellate(shape))
    plotter = pv.Plotter(off_screen=True, window_size=WINDOW_SIZE)
    try:
        plotter.set_background("white")
        plotter.add_mesh(mesh, color=SURFACE_COLOR)
        plotter.view_isometric()
        plotter.add_axes()
        if title:
            plotter.add_text(title, position="upper_left", font_size=11, color="black")
        plotter.screenshot(str(path))
    finally:
        plotter.close()
    return path
