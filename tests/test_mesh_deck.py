"""Tests for the CalculiX deck writer on a synthetic two-element mesh."""

import numpy as np
import pytest

from nvh_agent.mesh.ccx_deck import (
    ENTRIES_PER_LINE,
    ccx_mesh_lines,
    static_check_lines,
    write_ccx_deck,
    write_static_check_deck,
)
from nvh_agent.mesh.model import TetMesh
from nvh_agent.mesh.tet10 import CCX_TET10_EDGES
from nvh_agent.units import STEEL


def _two_tet10_mesh(n_fixed: int = 3) -> TetMesh:
    corners = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 2]], dtype=float)
    elems_c = [[0, 1, 2, 3], [1, 2, 3, 4]]
    coords, conn = list(corners), []
    for c in elems_c:
        row = [i + 1 for i in c]
        for a, b in CCX_TET10_EDGES:
            coords.append(0.5 * (corners[c[a]] + corners[c[b]]))
            row.append(len(coords))
        conn.append(row)
    ids = np.arange(1, len(coords) + 1)
    return TetMesh(
        node_ids=ids,
        coords=np.array(coords),
        element_ids=np.array([1, 2]),
        connectivity=np.array(conn),
        hole_node_sets={0: ids[:n_fixed], 1: ids[n_fixed : 2 * n_fixed]},
        hole_surfaces={0: [1], 1: [2]},
        fillet_surfaces=[],
        element_size=1.0,
        refinement=None,
        source={"step_file": "x/part.step"},
    )


def _block(lines: list[str], keyword: str) -> list[str]:
    """Data lines following the first line that starts with ``keyword``."""
    start = next(i for i, ln in enumerate(lines) if ln.upper().startswith(keyword))
    out = []
    for ln in lines[start + 1 :]:
        if ln.startswith("*"):
            break
        out.append(ln)
    return out


def test_deck_has_required_blocks() -> None:
    text = "\n".join(ccx_mesh_lines(_two_tet10_mesh()))
    for kw in (
        "*NODE, NSET=NALL",
        "*ELEMENT, TYPE=C3D10, ELSET=BRACKET",
        "*NSET, NSET=BOLT_HOLES",
        "*NSET, NSET=BOLT_HOLE_0",
        "*NSET, NSET=BOLT_HOLE_1",
        "*MATERIAL, NAME=STEEL",
        "*ELASTIC",
        "*DENSITY",
        "*SOLID SECTION, ELSET=BRACKET, MATERIAL=STEEL",
    ):
        assert kw in text


def test_material_in_project_units() -> None:
    lines = ccx_mesh_lines(_two_tet10_mesh())
    e, nu = (float(v) for v in _block(lines, "*ELASTIC")[0].split(","))
    assert (e, nu) == (STEEL.youngs_modulus, STEEL.poisson_ratio)
    assert float(_block(lines, "*DENSITY")[0]) == STEEL.density


def test_element_lines_keep_ccx_order() -> None:
    mesh = _two_tet10_mesh()
    rows = _block(ccx_mesh_lines(mesh), "*ELEMENT")
    assert [int(v) for v in rows[0].split(",")] == [1, *mesh.connectivity[0]]


def test_fixed_set_is_union_and_respects_line_limit() -> None:
    mesh = _two_tet10_mesh(n_fixed=9)  # 17 nodes: sets 1..9 and 10..17
    rows = _block(ccx_mesh_lines(mesh), "*NSET, NSET=BOLT_HOLES")
    ids = [int(v) for row in rows for v in row.split(",")]
    assert ids == list(range(1, 18))
    assert len(rows) == 2
    assert all(len(row.split(",")) <= ENTRIES_PER_LINE for row in rows)


def test_empty_fixed_set_raises() -> None:
    mesh = _two_tet10_mesh()
    mesh.hole_node_sets = {}
    with pytest.raises(ValueError, match=r"no fixed \(bolt-hole\) nodes"):
        ccx_mesh_lines(mesh)


def test_static_check_deck_includes_mesh_and_loads_top_node(tmp_path) -> None:
    mesh = _two_tet10_mesh()
    deck = write_ccx_deck(mesh, tmp_path / "part.inp")
    check = write_static_check_deck(mesh, deck)
    lines = check.read_text().splitlines()
    assert check.name == "part_check.inp"
    assert "*INCLUDE, INPUT=part.inp" in lines
    assert "BOLT_HOLES, 1, 3" in lines
    assert _block(lines, "*NSET, NSET=LOAD_NODE") == ["5"]  # node (1, 1, 2), the highest
    assert static_check_lines(mesh, "part.inp")[-1] == "*END STEP"
