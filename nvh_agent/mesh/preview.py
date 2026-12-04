"""Off-screen PyVista PNG preview of a tetrahedral mesh."""

from pathlib import Path

import numpy as np
import pyvista as pv

from nvh_agent.mesh.model import TetMesh

SURFACE_COLOR = "#c9d3e0"
FIXED_COLOR = "#c0392b"
WINDOW_SIZE = (900, 700)  # pixels


def to_unstructured_grid(mesh: TetMesh, linear: bool = False) -> pv.UnstructuredGrid:
    """Convert a mesh to a PyVista grid (coordinates in mm).

    CalculiX C3D10 node order equals VTK's quadratic tetra order, so the
    connectivity is used unchanged.

    Args:
        mesh: Tetrahedral mesh in CalculiX node order.
        linear: Keep only the corner nodes (linear tets), e.g. for edge plots.

    Returns:
        The grid.

    """
    index = np.full(int(mesh.node_ids.max()) + 1, -1, dtype=np.int64)
    index[mesh.node_ids] = np.arange(len(mesh.node_ids))
    conn = index[mesh.connectivity]
    if linear or mesh.order == 1:
        conn, cell_type = conn[:, :4], pv.CellType.TETRA
    else:
        cell_type = pv.CellType.QUADRATIC_TETRA
    cells = np.hstack([np.full((len(conn), 1), conn.shape[1]), conn]).ravel()
    return pv.UnstructuredGrid(cells, np.full(len(conn), cell_type, dtype=np.uint8), mesh.coords)


def render_mesh_preview(mesh: TetMesh, path: str | Path, title: str = "") -> Path:
    """Render the mesh surface with element edges and fixed bolt-hole nodes.

    Args:
        mesh: Mesh to render.
        path: Output PNG path; parent directories are created.
        title: Optional caption.

    Returns:
        The written PNG path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    grid = to_unstructured_grid(mesh, linear=True)
    grid.point_data["fixed"] = np.isin(mesh.node_ids, mesh.fixed_node_ids).astype(float)
    surface = grid.extract_surface(algorithm="dataset_surface")
    # A face is fixed when all its corner nodes are bolt-hole nodes.
    fixed_face = surface.point_data_to_cell_data().cell_data["fixed"] > 0.999
    plotter = pv.Plotter(off_screen=True, window_size=WINDOW_SIZE)
    try:
        plotter.set_background("white")
        plotter.add_mesh(surface, color=SURFACE_COLOR, show_edges=True, edge_color="#3d4a5c")
        if fixed_face.any():
            plotter.add_mesh(surface.extract_cells(np.flatnonzero(fixed_face)), color=FIXED_COLOR)
        plotter.view_isometric()
        plotter.add_axes()
        caption = f"{title}\nfixed bolt-hole nodes (red): {len(mesh.fixed_node_ids)}"
        plotter.add_text(caption.strip(), position="upper_left", font_size=11, color="black")
        plotter.screenshot(str(path))
    finally:
        plotter.close()
    return path
