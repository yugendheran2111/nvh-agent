"""Tetrahedral meshing of STEP geometry with the Gmsh Python API.

Units: the STEP files are in mm and Gmsh keeps them in mm; element sizes are
in mm. The Gmsh API is a process-wide singleton, so every public function
opens and closes its own Gmsh session and returns plain numpy data.
"""

import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import gmsh
import numpy as np

from nvh_agent.mesh.features import Cylinder, FeatureTags, load_feature_tags, match_surfaces
from nvh_agent.mesh.model import TetMesh
from nvh_agent.mesh.quality import (
    MeshQualityError,
    QualityLimits,
    quality_problems,
    suggest_fix,
    summarize_quality,
)
from nvh_agent.mesh.tet10 import (
    corner_signed_volumes,
    edge_length_ratio,
    fix_orientation,
    gmsh_to_ccx_permutation,
    tet10_volumes,
)

GMSH_TET4 = 4
GMSH_TET10 = 11
SAMPLES_PER_DIRECTION = 7  # surface sampling grid for feature matching
REFINE_DISTANCE_FACTOR = 2.0  # size grades back to element_size over this many sizes


class HoleMatchError(RuntimeError):
    """Raised when bolt-hole surfaces in the STEP do not match the tag file."""


@contextmanager
def _gmsh_session() -> Iterator[None]:
    """Initialise Gmsh quietly and deterministically, finalise on exit."""
    if gmsh.isInitialized():
        gmsh.finalize()
    gmsh.initialize(["-noenv"], readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setNumber("Mesh.MaxNumThreads3D", 1)
        yield
    finally:
        gmsh.finalize()


def _import_step(step_path: Path) -> int:
    """Import a single-solid STEP file and return the volume tag."""
    gmsh.model.add(step_path.stem)
    gmsh.model.occ.importShapes(str(step_path))
    gmsh.model.occ.synchronize()
    volumes = gmsh.model.getEntities(3)
    if len(volumes) != 1:
        raise ValueError(f"{step_path}: expected one solid, found {len(volumes)}")
    return volumes[0][1]


def _sample_surface(tag: int, n: int = SAMPLES_PER_DIRECTION) -> np.ndarray:
    """Return ``[n*n, 3]`` points (mm) on a surface from a parametric grid."""
    lo, hi = gmsh.model.getParametrizationBounds(2, tag)
    u, v = np.meshgrid(np.linspace(lo[0], hi[0], n), np.linspace(lo[1], hi[1], n))
    uv = np.column_stack([u.ravel(), v.ravel()]).ravel()
    return np.asarray(gmsh.model.getValue(2, tag, uv)).reshape(-1, 3)


def _match_features(tags: FeatureTags, step_path: Path) -> tuple[dict[int, list[int]], list[int]]:
    """Re-identify bolt-hole and fillet surfaces geometrically.

    Returns:
        Hole index -> surface tags, and the fillet surface tags.

    Raises:
        HoleMatchError: If the matched hole surfaces differ from the tag file.

    """
    samples = {s: _sample_surface(s) for _, s in gmsh.model.getEntities(2)}
    by_cyl = match_surfaces(samples, tags.holes)
    holes = {tags.holes[i].index: surfs for i, surfs in by_cyl.items()}
    n_matched = sum(len(s) for s in holes.values())
    missing = [k for k, s in holes.items() if not s]
    if n_matched != tags.hole_face_count or missing:
        raise HoleMatchError(
            f"{step_path.name}: matched {n_matched} bolt-hole surfaces in Gmsh but the tag "
            f"file lists {tags.hole_face_count} (per hole: "
            f"{ {k: len(s) for k, s in holes.items()} }; holes without a match: {missing}). "
            "Check that the STEP and .tags.json come from the same CAD run."
        )
    used = {s for surfs in holes.values() for s in surfs}
    rest = {s: p for s, p in samples.items() if s not in used}
    fillets = sorted(s for surfs in match_surfaces(rest, tags.fillets).values() for s in surfs)
    return holes, fillets


def _set_mesh_size(element_size: float, refinement: float | None, local: list[int]) -> None:
    """Set the global size and an optional distance-based refinement field."""
    gmsh.option.setNumber("Mesh.MeshSizeMax", element_size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", 0.0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    if refinement is None or not local:
        return
    dist = gmsh.model.mesh.field.add("Distance")
    gmsh.model.mesh.field.setNumbers(dist, "SurfacesList", local)
    gmsh.model.mesh.field.setNumber(dist, "Sampling", 30)
    thr = gmsh.model.mesh.field.add("Threshold")
    gmsh.model.mesh.field.setNumber(thr, "InField", dist)
    gmsh.model.mesh.field.setNumber(thr, "SizeMin", refinement * element_size)
    gmsh.model.mesh.field.setNumber(thr, "SizeMax", element_size)
    gmsh.model.mesh.field.setNumber(thr, "DistMin", 0.0)
    gmsh.model.mesh.field.setNumber(thr, "DistMax", REFINE_DISTANCE_FACTOR * element_size)
    gmsh.model.mesh.field.setAsBackgroundMesh(thr)


def _generate(order: int) -> None:
    """Generate the volume mesh and, for order 2, curve and optimise it."""
    gmsh.option.setNumber("Mesh.Optimize", 1)
    # Without the Netgen optimiser, rib/web junctions leave sliver tets
    # (gamma ~0.001); with it the minimum gamma of the demo variants is > 0.19.
    gmsh.option.setNumber("Mesh.OptimizeNetgen", 1)
    gmsh.model.mesh.generate(3)
    if order == 2:
        # Curving mid-side nodes onto the CAD can invert elements near fillets
        # and holes; the high-order optimiser untangles them.
        gmsh.option.setNumber("Mesh.HighOrderOptimize", 2)
        gmsh.model.mesh.setOrder(2)
        gmsh.model.mesh.optimize("HighOrder")


def _extract(order: int) -> dict[str, Any]:
    """Read nodes, elements (CalculiX order) and qualities from the Gmsh model."""
    etype = GMSH_TET10 if order == 2 else GMSH_TET4
    types, etags, enodes = gmsh.model.mesh.getElements(3)
    if list(types) != [etype]:
        raise RuntimeError(f"expected only Gmsh element type {etype}, got {list(types)}")
    _, _, _, n_nodes, local, _ = gmsh.model.mesh.getElementProperties(etype)
    perm = gmsh_to_ccx_permutation(np.asarray(local).reshape(-1, 3))
    gmsh_tags = np.asarray(etags[0], dtype=np.int64)
    conn = np.asarray(enodes[0], dtype=np.int64).reshape(-1, n_nodes)[:, perm]
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    tags = np.asarray(tags, dtype=np.int64)
    used = np.unique(conn)
    index = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
    index[tags] = np.arange(len(tags))
    coords = np.asarray(xyz).reshape(-1, 3)[index[used]]
    return {
        "node_ids": used,
        "coords": coords,
        "connectivity": conn,
        "scaled_jacobian": np.asarray(gmsh.model.mesh.getElementQualities(gmsh_tags, "minSJ")),
        "gamma": np.asarray(gmsh.model.mesh.getElementQualities(gmsh_tags, "gamma")),
    }


def _surface_nodes(surfaces: list[int]) -> np.ndarray:
    """Return sorted unique node ids (including high-order) on the surfaces."""
    ids = [
        np.asarray(gmsh.model.mesh.getNodes(2, s, includeBoundary=True)[0], dtype=np.int64)
        for s in surfaces
    ]
    return np.unique(np.concatenate(ids)) if ids else np.array([], dtype=np.int64)


def _near_fraction(centroids: np.ndarray, cylinders: Sequence[Cylinder], reach: float) -> float:
    """Fraction of points within ``reach`` mm of any of the cylinder surfaces."""
    if len(centroids) == 0 or not cylinders:
        return 0.0
    near = np.zeros(len(centroids), dtype=bool)
    for cyl in cylinders:
        near |= np.abs(cyl.distance_to_axis(centroids) - cyl.radius) < reach
    return float(near.mean())


def assemble_mesh(
    data: dict[str, Any],
    groups: dict[int, np.ndarray],
    element_size: float,
    refinement: float | None,
    limits: QualityLimits,
    hole_surfaces: dict[int, list[int]] | None = None,
    fillet_surfaces: list[int] | None = None,
) -> TetMesh:
    """Build a :class:`TetMesh` from extracted Gmsh data and evaluate quality.

    Flips any negatively oriented element, integrates element volumes
    (curved for C3D10) and records ``elements_flipped`` in ``source``.

    Args:
        data: Output of the Gmsh extraction (nodes, connectivity, qualities).
        groups: Fixed node groups (group index -> node ids).
        element_size: Global element size in mm.
        refinement: Local refinement factor or None.
        limits: Quality limits stored with the report.
        hole_surfaces: Matched bolt-hole surface ids, if any.
        fillet_surfaces: Matched fillet surface ids, if any.

    Returns:
        The mesh with its quality report.

    """
    n_elem = len(data["connectivity"])
    mesh = TetMesh(
        node_ids=data["node_ids"],
        coords=data["coords"],
        element_ids=np.arange(1, n_elem + 1, dtype=np.int64),
        connectivity=data["connectivity"],
        hole_node_sets=groups,
        hole_surfaces=hole_surfaces or {},
        fillet_surfaces=fillet_surfaces or [],
        element_size=float(element_size),
        refinement=refinement,
    )
    elem_xyz = mesh.element_coords()
    mesh.connectivity, n_flipped = fix_orientation(mesh.connectivity, elem_xyz)
    if n_flipped:
        elem_xyz = mesh.element_coords()
    volumes = tet10_volumes(elem_xyz) if mesh.order == 2 else corner_signed_volumes(elem_xyz)
    mesh.quality = summarize_quality(
        data["scaled_jacobian"],
        data["gamma"],
        edge_length_ratio(elem_xyz),
        volumes,
        n_nodes=len(mesh.node_ids),
        limits=limits,
    )
    mesh.source = {"elements_flipped": n_flipped}
    return mesh


def mesh_step(
    step_path: str | Path,
    tags_path: str | Path,
    element_size: float,
    order: int = 2,
    refinement: float | None = 0.5,
    limits: QualityLimits | None = None,
    check: bool = True,
) -> TetMesh:
    """Mesh a STEP solid with tetrahedra and locate its bolt-hole nodes.

    Args:
        step_path: STEP file (mm) with exactly one solid.
        tags_path: ``.tags.json`` from the CAD step describing bolt holes and
            fillets as cylinders.
        element_size: Global target element size in mm.
        order: 2 for C3D10 (default) or 1 for C3D4.
        refinement: Local size near bolt holes and fillets as a fraction of
            ``element_size`` (0 < refinement <= 1), or None to disable.
        limits: Quality limits (defaults if None).
        check: Raise :class:`MeshQualityError` if the mesh fails ``limits``.

    Returns:
        The mesh with quality report and bolt-hole node sets.

    Raises:
        ValueError: On invalid arguments.
        HoleMatchError: If bolt-hole surfaces cannot be matched to the tags.
        MeshQualityError: If ``check`` and the mesh is unusable.

    """
    step_path, tags_path = Path(step_path), Path(tags_path)
    if element_size <= 0:
        raise ValueError(f"element_size must be positive, got {element_size}")
    if order not in (1, 2):
        raise ValueError(f"order must be 1 or 2, got {order}")
    if refinement is not None and not 0 < refinement <= 1:
        raise ValueError(f"refinement must be in (0, 1] or None, got {refinement}")
    if not step_path.is_file():
        raise FileNotFoundError(step_path)
    tags = load_feature_tags(tags_path)
    lim = limits or QualityLimits()

    with _gmsh_session():
        _import_step(step_path)
        hole_surfs, fillet_surfs = _match_features(tags, step_path)
        local = sorted({s for v in hole_surfs.values() for s in v} | set(fillet_surfs))
        _set_mesh_size(element_size, refinement, local)
        t0 = time.perf_counter()
        _generate(order)
        mesh_time = time.perf_counter() - t0
        data = _extract(order)
        hole_nodes = {k: _surface_nodes(v) for k, v in hole_surfs.items()}

    mesh = assemble_mesh(
        data,
        hole_nodes,
        element_size,
        refinement,
        lim,
        hole_surfaces=hole_surfs,
        fillet_surfaces=fillet_surfs,
    )
    elem_xyz = mesh.element_coords()
    mesh.source = {
        "step_file": str(step_path),
        "tags_file": str(tags_path),
        "params": tags.params,
        "cad_volume_mm3": tags.cad_volume,
        "mesh_time_s": mesh_time,
        "elements_flipped": mesh.source["elements_flipped"],
    }
    if check:
        problems = quality_problems(mesh.quality)
        if problems:
            bad = (data["scaled_jacobian"] < lim.poor_scaled_jacobian) | (
                data["gamma"] < lim.poor_gamma
            )
            centroids = elem_xyz[bad][:, :4].mean(axis=1)
            reach = max(element_size, 1e-9)
            suggestion = suggest_fix(
                mesh.quality,
                element_size,
                bad_near_fillet=_near_fraction(centroids, tags.fillets, reach),
                bad_near_hole=_near_fraction(centroids, tags.holes, reach),
                params=tags.params,
            )
            raise MeshQualityError(mesh.quality, problems, suggestion)
    return mesh


def mesh_convergence(
    step_path: str | Path,
    tags_path: str | Path,
    sizes: Sequence[float],
    order: int = 2,
    refinement: float | None = 0.5,
) -> list[dict[str, Any]]:
    """Mesh the same geometry at several element sizes and collect statistics.

    Args:
        step_path: STEP file (mm).
        tags_path: Matching ``.tags.json``.
        sizes: Element sizes in mm.
        order: Element order (1 or 2).
        refinement: Local refinement factor, see :func:`mesh_step`.

    Returns:
        One dict per size with the quality report fields, the fixed node
        count, ``mesh_time_s`` and ``usable`` / ``problems``.

    """
    rows = []
    for size in sizes:
        mesh = mesh_step(step_path, tags_path, size, order, refinement, check=False)
        assert mesh.quality is not None
        problems = quality_problems(mesh.quality)
        row = {"element_size": float(size), **mesh.quality.to_dict()}
        row.pop("limits")
        row.update(
            n_fixed_nodes=len(mesh.fixed_node_ids),
            mesh_time_s=mesh.source["mesh_time_s"],
            usable=not problems,
            problems=problems,
        )
        rows.append(row)
    return rows
