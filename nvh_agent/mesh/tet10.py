"""Tetrahedron node ordering, orientation and geometry (pure numpy).

CalculiX (Abaqus convention) orders the six mid-side nodes of a C3D10 element
along the corner-node edges (1-based)::

    5: 1-2   6: 2-3   7: 3-1   8: 1-4   9: 2-4   10: 3-4

Gmsh uses a different edge order for its 10-node tetrahedron. Rather than
hard-coding the difference, :func:`gmsh_to_ccx_permutation` derives it from
the reference node coordinates Gmsh reports for the element type, so a change
in Gmsh's convention is detected instead of silently producing a bad deck.

All coordinates are in mm and volumes in mm^3.
"""

import numpy as np

# Corner-node pairs (0-based) of the C3D10 mid-side nodes 4..9, CalculiX order.
CCX_TET10_EDGES: tuple[tuple[int, int], ...] = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))

# Reordering that swaps corners 1 and 2 of a C3D10 (flips orientation).
_FLIP_TET10 = np.array([0, 2, 1, 3, 6, 5, 4, 7, 9, 8])
_FLIP_TET4 = np.array([0, 2, 1, 3])

# Degree-3 exact quadrature on the unit tetrahedron (Keast), barycentric points.
_KEAST_POINTS = np.array(
    [
        [0.25, 0.25, 0.25, 0.25],
        [0.5, 1 / 6, 1 / 6, 1 / 6],
        [1 / 6, 0.5, 1 / 6, 1 / 6],
        [1 / 6, 1 / 6, 0.5, 1 / 6],
        [1 / 6, 1 / 6, 1 / 6, 0.5],
    ]
)
_KEAST_WEIGHTS = np.array([-0.8, 0.45, 0.45, 0.45, 0.45]) / 6.0

# Gradients of the barycentric coordinates L1..L4 w.r.t. (r, s, t).
_DL = np.array([[-1.0, -1.0, -1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])


class NodeOrderingError(RuntimeError):
    """Raised when element node ordering cannot be mapped to CalculiX."""


def gmsh_to_ccx_permutation(local_coords: np.ndarray) -> np.ndarray:
    """Derive the Gmsh -> CalculiX node permutation for a tetrahedron.

    Args:
        local_coords: Reference coordinates ``[n, 3]`` of the element nodes as
            returned by ``gmsh.model.mesh.getElementProperties`` (n = 4 or 10).

    Returns:
        Index array ``perm`` such that ``ccx_nodes = gmsh_nodes[perm]``.

    Raises:
        NodeOrderingError: If a CalculiX mid-side node has no unique Gmsh
            counterpart at the midpoint of its edge.

    """
    coords = np.asarray(local_coords, dtype=float).reshape(-1, 3)
    n = len(coords)
    if n == 4:
        return np.arange(4)
    if n != 10:
        raise NodeOrderingError(f"expected 4 or 10 tetrahedron nodes, got {n}")
    perm = list(range(4))
    for a, b in CCX_TET10_EDGES:
        mid = 0.5 * (coords[a] + coords[b])
        hits = np.flatnonzero(np.linalg.norm(coords[4:] - mid, axis=1) < 1e-9)
        if len(hits) != 1:
            raise NodeOrderingError(f"no unique Gmsh mid-side node on edge ({a}, {b})")
        perm.append(4 + int(hits[0]))
    return np.array(perm)


def corner_signed_volumes(coords: np.ndarray) -> np.ndarray:
    """Signed volumes (mm^3) of the straight-sided tets spanned by the corners.

    Args:
        coords: Node coordinates ``[m, k, 3]`` (k >= 4, corners first).

    Returns:
        ``[m]`` signed volumes; positive means CalculiX-compatible orientation
        (corners 1-2-3 counter-clockwise seen from corner 4).

    """
    a, b, c, d = (coords[:, i] for i in range(4))
    return np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a) / 6.0


def fix_orientation(connectivity: np.ndarray, coords: np.ndarray) -> tuple[np.ndarray, int]:
    """Flip elements with negative corner volume so all are positively oriented.

    Args:
        connectivity: ``[m, 4]`` or ``[m, 10]`` node indices in CalculiX order.
        coords: Matching node coordinates ``[m, k, 3]`` in mm.

    Returns:
        The corrected connectivity and the number of elements flipped.

    """
    flip = _FLIP_TET10 if connectivity.shape[1] == 10 else _FLIP_TET4
    neg = corner_signed_volumes(coords) < 0
    out = connectivity.copy()
    out[neg] = connectivity[neg][:, flip]
    return out, int(neg.sum())


def _tet10_shape_gradients(bary: np.ndarray) -> np.ndarray:
    """Gradients ``[10, 3]`` of the C3D10 shape functions at one barycentric point."""
    grads = [(4.0 * bary[i] - 1.0) * _DL[i] for i in range(4)]
    grads += [4.0 * (bary[a] * _DL[b] + bary[b] * _DL[a]) for a, b in CCX_TET10_EDGES]
    return np.array(grads)


def tet10_jacobian_dets(coords: np.ndarray) -> np.ndarray:
    """Jacobian determinants of C3D10 elements at the quadrature points.

    Args:
        coords: Node coordinates ``[m, 10, 3]`` in CalculiX order (mm).

    Returns:
        ``[m, 5]`` determinants (mm^3 per unit reference volume).

    """
    dets = []
    for bary in _KEAST_POINTS:
        grad = _tet10_shape_gradients(bary)  # [10, 3]
        jac = np.einsum("mki,kj->mij", coords, grad)
        dets.append(np.linalg.det(jac))
    return np.stack(dets, axis=1)


def tet10_volumes(coords: np.ndarray) -> np.ndarray:
    """Volumes (mm^3) of curved C3D10 elements, exact for quadratic geometry.

    Args:
        coords: Node coordinates ``[m, 10, 3]`` in CalculiX order (mm).

    Returns:
        ``[m]`` element volumes.

    """
    return tet10_jacobian_dets(coords) @ _KEAST_WEIGHTS


def edge_length_ratio(coords: np.ndarray) -> np.ndarray:
    """Longest over shortest corner-to-corner edge length per tetrahedron.

    Args:
        coords: Node coordinates ``[m, k, 3]`` (corners first).

    Returns:
        ``[m]`` aspect ratios (1 for a regular tetrahedron).

    """
    lengths = np.stack(
        [np.linalg.norm(coords[:, a] - coords[:, b], axis=1) for a, b in CCX_TET10_EDGES],
        axis=1,
    )
    return lengths.max(axis=1) / lengths.min(axis=1)
