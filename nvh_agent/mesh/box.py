"""Tetrahedral mesh of a rectangular block clamped at x = 0 (validation models).

The block spans [0, length] x [0, width] x [0, height] in mm. The nodes on
the x = 0 face form the fixed node set ``CLAMPED``.
"""

import time

import gmsh

from nvh_agent.mesh.mesher import (
    _extract,
    _generate,
    _gmsh_session,
    _set_mesh_size,
    _surface_nodes,
    assemble_mesh,
)
from nvh_agent.mesh.model import TetMesh
from nvh_agent.mesh.quality import MeshQualityError, QualityLimits, quality_problems

CLAMP_TOL = 1e-6  # mm, bounding-box tolerance for picking the x = 0 face


def mesh_box(
    length: float,
    width: float,
    height: float,
    element_size: float,
    order: int = 2,
    limits: QualityLimits | None = None,
    check: bool = True,
) -> TetMesh:
    """Mesh a block with tetrahedra and collect the clamped-face nodes.

    Args:
        length: Extent along x in mm.
        width: Extent along y in mm.
        height: Extent along z in mm.
        element_size: Target element size in mm.
        order: 2 for C3D10 (default) or 1 for C3D4.
        limits: Quality limits (defaults if None).
        check: Raise :class:`MeshQualityError` if the mesh fails ``limits``.

    Returns:
        The mesh; ``source["params"]`` holds the block dimensions and
        ``source["cad_volume_mm3"]`` the exact volume.

    Raises:
        ValueError: On non-positive dimensions or invalid order.
        MeshQualityError: If ``check`` and the mesh is unusable.

    """
    if min(length, width, height, element_size) <= 0:
        raise ValueError("block dimensions and element_size must be positive")
    if order not in (1, 2):
        raise ValueError(f"order must be 1 or 2, got {order}")
    lim = limits or QualityLimits()
    with _gmsh_session():
        gmsh.model.add("box")
        gmsh.model.occ.addBox(0.0, 0.0, 0.0, length, width, height)
        gmsh.model.occ.synchronize()
        clamp = [
            tag
            for _, tag in gmsh.model.getEntitiesInBoundingBox(
                -CLAMP_TOL,
                -CLAMP_TOL,
                -CLAMP_TOL,
                CLAMP_TOL,
                width + CLAMP_TOL,
                height + CLAMP_TOL,
                2,
            )
        ]
        _set_mesh_size(element_size, None, [])
        t0 = time.perf_counter()
        _generate(order)
        mesh_time = time.perf_counter() - t0
        data = _extract(order)
        clamped = _surface_nodes(clamp)
    mesh = assemble_mesh(data, {0: clamped}, element_size, None, lim)
    mesh.fixed_set_name = "CLAMPED"
    mesh.group_set_prefix = "CLAMPED_FACE"
    mesh.source.update(
        params={"shape": "block", "length": length, "width": width, "height": height},
        cad_volume_mm3=length * width * height,
        mesh_time_s=mesh_time,
    )
    if check:
        problems = quality_problems(mesh.quality)
        if problems:
            raise MeshQualityError(
                mesh.quality, problems, "reduce element_size relative to the block height"
            )
    return mesh
