"""Round trip: write_ccx_deck -> read_ccx_mesh."""

import numpy as np
import pytest

from nvh_agent.mesh.ccx_deck import write_ccx_deck
from nvh_agent.mesh.ccx_reader import read_ccx_mesh
from nvh_agent.mesh.model import TetMesh
from nvh_agent.mesh.tet10 import CCX_TET10_EDGES


def _two_tet10_mesh(n_fixed: int) -> TetMesh:
    """Two straight-sided C3D10 elements sharing a face."""
    corners = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 2]], dtype=float)
    coords, conn = list(corners), []
    for c in ([0, 1, 2, 3], [1, 2, 3, 4]):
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
    )


def test_round_trip_keeps_nodes_elements_and_sets(tmp_path) -> None:
    mesh = _two_tet10_mesh(n_fixed=4)
    deck = read_ccx_mesh(write_ccx_deck(mesh, tmp_path / "part.inp"))
    assert deck.element_type == "C3D10"
    assert np.array_equal(deck.node_ids, mesh.node_ids)
    assert np.allclose(deck.coords, mesh.coords)
    assert np.array_equal(deck.connectivity, mesh.connectivity)
    assert np.array_equal(deck.nsets["BOLT_HOLES"], np.arange(1, 9))
    assert np.array_equal(deck.index_of([3, 1]), [2, 0])
    assert deck.as_tet_mesh().order == 2


def test_deck_without_elements_raises(tmp_path) -> None:
    p = tmp_path / "bad.inp"
    p.write_text("*NODE\n1, 0, 0, 0\n")
    with pytest.raises(ValueError, match="no nodes or no"):
        read_ccx_mesh(p)
