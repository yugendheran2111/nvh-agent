"""CalculiX input deck writer for tetrahedral meshes.

The mesh deck holds the model only (nodes, elements, sets, material,
section); analysis steps are written separately and pull the mesh in with
``*INCLUDE``. Units: mm, t, s, N, MPa (see CLAUDE.md).
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.mesh.model import TetMesh
from nvh_agent.units import STEEL, IsotropicMaterial

PART_ELSET = "BRACKET"
FIXED_NSET = "BOLT_HOLES"
ENTRIES_PER_LINE = 16  # CalculiX limit for set data lines
META_SCHEMA_VERSION = 1


def _id_lines(ids: Iterable[int]) -> list[str]:
    """Format ids as comma-separated lines of at most ENTRIES_PER_LINE."""
    ids = [int(i) for i in ids]
    return [
        ", ".join(str(i) for i in ids[k : k + ENTRIES_PER_LINE])
        for k in range(0, len(ids), ENTRIES_PER_LINE)
    ]


def hole_nset_name(hole_index: int, prefix: str = "BOLT_HOLE") -> str:
    """Return the NSET name for one fixed group (default: one bolt hole)."""
    return f"{prefix}_{hole_index}"


def ccx_mesh_lines(mesh: TetMesh, material: IsotropicMaterial = STEEL) -> list[str]:
    """Build the lines of a CalculiX model deck for ``mesh``.

    Args:
        mesh: Mesh in CalculiX node order.
        material: Linear elastic material in project units (MPa, t/mm^3).

    Returns:
        Deck lines without trailing newlines.

    Raises:
        ValueError: If the mesh has no bolt-hole nodes.

    """
    fixed = mesh.fixed_node_ids
    if len(fixed) == 0:
        raise ValueError(
            f"mesh has no fixed (bolt-hole) nodes; cannot write NSET {mesh.fixed_set_name}"
        )
    src = mesh.source
    lines = [
        "** NVH-Agent mesh deck. Units: mm, t, s, N, MPa.",
        f"** source: {Path(src.get('step_file', '?')).name}, "
        f"element_size={mesh.element_size} mm, refinement={mesh.refinement}, "
        f"type={mesh.element_type}",
        f"** nodes={len(mesh.node_ids)} elements={len(mesh.element_ids)}",
        "*NODE, NSET=NALL",
    ]
    lines += [
        f"{i}, {x:.10g}, {y:.10g}, {z:.10g}"
        for i, (x, y, z) in zip(mesh.node_ids, mesh.coords, strict=True)
    ]
    lines.append(f"*ELEMENT, TYPE={mesh.element_type}, ELSET={PART_ELSET}")
    lines += [
        f"{e}, " + ", ".join(str(int(n)) for n in row)
        for e, row in zip(mesh.element_ids, mesh.connectivity, strict=True)
    ]
    lines.append(f"*NSET, NSET={mesh.fixed_set_name}")
    lines += _id_lines(fixed)
    for k in sorted(mesh.hole_node_sets):
        lines.append(f"*NSET, NSET={hole_nset_name(k, mesh.group_set_prefix)}")
        lines += _id_lines(mesh.hole_node_sets[k])
    lines += [
        f"*MATERIAL, NAME={material.name.upper()}",
        "*ELASTIC",
        f"{material.youngs_modulus:.10g}, {material.poisson_ratio:.10g}",
        "*DENSITY",
        f"{material.density:.10g}",
        f"*SOLID SECTION, ELSET={PART_ELSET}, MATERIAL={material.name.upper()}",
    ]
    return lines


def deck_meta(mesh: TetMesh, deck_name: str, material: IsotropicMaterial = STEEL) -> dict[str, Any]:
    """Describe a written deck for downstream solver steps.

    Args:
        mesh: The mesh the deck was written from.
        deck_name: File name of the deck.
        material: The deck's material (project units).

    Returns:
        A JSON-serialisable dict: design parameters, mesh settings and sizes,
        set names, material and the expected mass (t) from the CAD volume.

    """
    cad_volume = mesh.source.get("cad_volume_mm3")
    return {
        "schema_version": META_SCHEMA_VERSION,
        "deck": deck_name,
        "units": {"length": "mm", "mass": "t", "time": "s", "force": "N", "stress": "MPa"},
        "design": mesh.source.get("params", {}),
        "element_type": mesh.element_type,
        "element_size_mm": mesh.element_size,
        "refinement": mesh.refinement,
        "n_nodes": len(mesh.node_ids),
        "n_elements": len(mesh.element_ids),
        "fixed_nset": mesh.fixed_set_name,
        "part_elset": PART_ELSET,
        "material": {
            "name": material.name.upper(),
            "youngs_modulus_mpa": material.youngs_modulus,
            "poisson_ratio": material.poisson_ratio,
            "density_t_mm3": material.density,
        },
        "cad_volume_mm3": cad_volume,
        "mesh_volume_mm3": mesh.quality.mesh_volume if mesh.quality else None,
        "expected_mass_t": cad_volume * material.density if cad_volume else None,
    }


def meta_path(deck: str | Path) -> Path:
    """Return the ``<deck stem>.meta.json`` path that belongs to a deck."""
    deck = Path(deck)
    return deck.with_name(f"{deck.stem}.meta.json")


def write_ccx_deck(mesh: TetMesh, path: str | Path, material: IsotropicMaterial = STEEL) -> Path:
    """Write the CalculiX model deck for ``mesh`` and return its path.

    Also writes ``<stem>.meta.json`` (see :func:`deck_meta`) next to it.

    Args:
        mesh: Mesh in CalculiX node order.
        path: Output ``.inp`` path; parent directories are created.
        material: Material in project units (default steel).

    Returns:
        The written path.

    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(ccx_mesh_lines(mesh, material)) + "\n")
    meta_path(path).write_text(json.dumps(deck_meta(mesh, path.name, material), indent=2))
    return path


def static_check_lines(mesh: TetMesh, mesh_deck_name: str, load: float = 10.0) -> list[str]:
    """Build a trivial static step used only to prove a mesh deck is readable.

    The bolt-hole nodes are fixed in x, y, z and a point load of ``load`` N
    in +x is applied at the highest node (top of the web).

    Args:
        mesh: The mesh that ``mesh_deck_name`` was written from.
        mesh_deck_name: File name of the mesh deck, relative to the check deck.
        load: Point load in N.

    Returns:
        Deck lines.

    """
    top = int(mesh.node_ids[np.argmax(mesh.coords[:, 2])])
    return [
        "** Deck check: fixed bolt holes, small point load. Units: mm, t, s, N, MPa.",
        f"*INCLUDE, INPUT={mesh_deck_name}",
        "*NSET, NSET=LOAD_NODE",
        str(top),
        "*STEP",
        "*STATIC",
        "*BOUNDARY",
        f"{mesh.fixed_set_name}, 1, 3",
        "*CLOAD",
        f"LOAD_NODE, 1, {load:.10g}",
        "*NODE PRINT, NSET=LOAD_NODE",
        "U",
        "*END STEP",
    ]


def write_static_check_deck(mesh: TetMesh, mesh_deck: str | Path, load: float = 10.0) -> Path:
    """Write ``<mesh deck stem>_check.inp`` next to the mesh deck.

    The check deck includes the mesh deck by file name, so ccx must run in
    that directory (``nvh_agent.solver.ccx.run_ccx`` does).

    Args:
        mesh: The mesh the deck was written from.
        mesh_deck: Path of the mesh deck written by :func:`write_ccx_deck`.
        load: Point load in N.

    Returns:
        Path of the check deck.

    """
    mesh_deck = Path(mesh_deck)
    out = mesh_deck.with_name(f"{mesh_deck.stem}_check.inp")
    out.write_text("\n".join(static_check_lines(mesh, mesh_deck.name, load)) + "\n")
    return out
