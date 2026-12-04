"""Tests for tet10 node ordering and element geometry (pure numpy)."""

import numpy as np
import pytest

from nvh_agent.mesh.tet10 import (
    CCX_TET10_EDGES,
    NodeOrderingError,
    corner_signed_volumes,
    edge_length_ratio,
    fix_orientation,
    gmsh_to_ccx_permutation,
    tet10_jacobian_dets,
    tet10_volumes,
)

# Reference node coordinates Gmsh 4.15.2 reports for element type 11
# (getElementProperties), recorded from the installed toolchain.
GMSH_TET10_LOCAL = np.array(
    [
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
        [0.5, 0.0, 0.0],
        [0.5, 0.5, 0.0],
        [0.0, 0.5, 0.0],
        [0.0, 0.0, 0.5],
        [0.0, 0.5, 0.5],
        [0.5, 0.0, 0.5],
    ]
)


def _straight_tet10(corners: np.ndarray) -> np.ndarray:
    """C3D10 node coordinates of a straight-sided tet, CalculiX order."""
    mids = [0.5 * (corners[a] + corners[b]) for a, b in CCX_TET10_EDGES]
    return np.vstack([corners, mids])


def test_gmsh_midside_nodes_8_and_9_are_swapped_for_ccx() -> None:
    perm = gmsh_to_ccx_permutation(GMSH_TET10_LOCAL)
    assert perm.tolist() == [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]


def test_permutation_puts_every_midside_node_on_its_ccx_edge() -> None:
    perm = gmsh_to_ccx_permutation(GMSH_TET10_LOCAL)
    ccx = GMSH_TET10_LOCAL[perm]
    for k, (a, b) in enumerate(CCX_TET10_EDGES):
        assert np.allclose(ccx[4 + k], 0.5 * (ccx[a] + ccx[b]))


def test_linear_tet_permutation_is_identity() -> None:
    assert gmsh_to_ccx_permutation(GMSH_TET10_LOCAL[:4]).tolist() == [0, 1, 2, 3]


def test_unmappable_reference_element_raises() -> None:
    bad = GMSH_TET10_LOCAL.copy()
    bad[9] = [0.3, 0.3, 0.3]
    with pytest.raises(NodeOrderingError, match="edge"):
        gmsh_to_ccx_permutation(bad)


def test_reference_tet10_volume_and_constant_jacobian() -> None:
    coords = _straight_tet10(np.eye(4, 3, k=-1))[None]  # corners 0, e1, e2, e3
    assert tet10_volumes(coords)[0] == pytest.approx(1 / 6)
    assert np.allclose(tet10_jacobian_dets(coords), 1.0)


def test_gmsh_order_without_permutation_gives_wrong_jacobian() -> None:
    """Using Gmsh's mid-side order directly distorts the element."""
    gmsh_order = GMSH_TET10_LOCAL[None]
    assert not np.allclose(tet10_jacobian_dets(gmsh_order), 1.0)
    perm = gmsh_to_ccx_permutation(GMSH_TET10_LOCAL)
    assert np.allclose(tet10_jacobian_dets(gmsh_order[:, perm]), 1.0)


def test_curved_tet10_volume_is_exact_for_quadratic_map() -> None:
    """A quadratic map x -> x + c*y^2 preserves volume (shear-like, det = 1)."""
    ref = _straight_tet10(np.eye(4, 3, k=-1))
    mapped = ref.copy()
    mapped[:, 0] += 0.3 * ref[:, 1] ** 2
    assert tet10_volumes(mapped[None])[0] == pytest.approx(1 / 6, rel=1e-12)


def test_fix_orientation_flips_negative_elements() -> None:
    corners = np.eye(4, 3, k=-1)
    good = _straight_tet10(corners)
    bad = good[[0, 2, 1, 3, 6, 5, 4, 7, 9, 8]]  # corners 1 and 2 swapped
    conn = np.array([np.arange(10), np.arange(10)])
    coords = np.stack([good, bad])
    assert corner_signed_volumes(coords).tolist() == pytest.approx([1 / 6, -1 / 6])
    fixed, n = fix_orientation(conn, coords)
    assert n == 1
    fixed_coords = np.stack([coords[0][fixed[0]], coords[1][fixed[1]]])
    assert np.all(corner_signed_volumes(fixed_coords) > 0)
    assert tet10_volumes(fixed_coords) == pytest.approx([1 / 6, 1 / 6])


def test_edge_ratio_of_regular_tet_is_one() -> None:
    reg = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]], dtype=float)
    assert edge_length_ratio(reg[None])[0] == pytest.approx(1.0)
