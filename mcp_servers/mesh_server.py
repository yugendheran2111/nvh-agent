"""mesh-mcp: Gmsh second-order tetrahedral meshing with quality checks, stdio transport.

Run: ``python -m mcp_servers.mesh_server`` (or this file by path).
"""

from typing import Any

from nvh_agent import pipeline
from nvh_agent.mcp_support import add_tool, create_server

server = create_server(
    "nvh-mesh",
    instructions=(
        "Meshes a design from the cad server (design_id) with C3D10 tetrahedra in Gmsh "
        "and checks element quality. 3.0 mm is the verified production element size "
        "(f1-f6 within 0.5 % of a 2.0 mm mesh). Meshes are cached by content hash."
    ),
)


def mesh_design(design_id: str, element_size_mm: float = 3.0) -> dict[str, Any]:
    """Mesh a design with second-order tetrahedra (CalculiX C3D10) and check quality.

    Bolt holes are fixed (all their nodes form the BOLT_HOLES set); the mesh is
    refined to 0.5 x element_size near holes and fillets.

    Args:
        design_id: Id returned by build_design ("design-<12 hex>").
        element_size_mm: Global element size in mm, range [1.0, 10.0]. Default 3.0
            (verified production size). Smaller is more accurate and slower:
            default bracket 6 mm -> 10.5k nodes, 3 mm -> 33k, 2 mm -> 83k.

    Returns:
        mesh_id ("mesh-<12 hex>"), design_id, passed (bool), element_size_mm,
        element_type, n_elements, n_nodes, quality {min_scaled_jacobian,
        mean_scaled_jacobian, min_gamma, max_edge_ratio, pct_poor,
        mesh_volume_mm3}, deck_path, cached, time_s. If passed is false:
        problems (violated limits) and suggestion (which parameter or element
        size to change); such a mesh cannot be solved.

    Cost: about 1-4 s at 3 mm (12k-30k elements), more for small sizes
    (2 mm: about 47k elements); about 0.05 s when cached.
    """
    return pipeline.mesh_design(design_id, element_size_mm)


add_tool(server, mesh_design)


if __name__ == "__main__":
    server.run()
