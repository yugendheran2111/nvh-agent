"""Read the mesh decks written by :mod:`nvh_agent.mesh.ccx_deck` back into arrays.

Only the subset of the CalculiX format that ``write_ccx_deck`` produces is
supported: ``*NODE``, one ``*ELEMENT`` block of C3D4 / C3D10 and ``*NSET``
blocks with explicit ids. Coordinates in mm.
"""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from nvh_agent.mesh.model import TetMesh


@dataclass
class DeckMesh:
    """Mesh read from a CalculiX deck.

    Attributes:
        node_ids: ``[n]`` sorted node ids.
        coords: ``[n, 3]`` coordinates in mm, aligned with ``node_ids``.
        element_ids: ``[m]`` element ids.
        connectivity: ``[m, k]`` node ids in CalculiX order (k = 4 or 10).
        element_type: ``"C3D4"`` or ``"C3D10"``.
        nsets: Node set name (upper case) -> node ids.

    """

    node_ids: np.ndarray
    coords: np.ndarray
    element_ids: np.ndarray
    connectivity: np.ndarray
    element_type: str
    nsets: dict[str, np.ndarray] = field(default_factory=dict)

    def index_of(self, ids: np.ndarray) -> np.ndarray:
        """Return row indices into ``coords`` for the given node ids."""
        return np.searchsorted(self.node_ids, np.asarray(ids))

    def as_tet_mesh(self) -> TetMesh:
        """Wrap as a :class:`TetMesh` (no quality report, no fixed groups)."""
        return TetMesh(
            node_ids=self.node_ids,
            coords=self.coords,
            element_ids=self.element_ids,
            connectivity=self.connectivity,
            hole_node_sets={},
            hole_surfaces={},
            fillet_surfaces=[],
            element_size=float("nan"),
            refinement=None,
        )


def _keyword(line: str) -> tuple[str, dict[str, str]]:
    """Split a keyword line into its name and upper-cased parameters."""
    parts = [p.strip() for p in line.split(",")]
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip()
    return parts[0].upper(), params


def read_ccx_mesh(path: str | Path) -> DeckMesh:
    """Parse nodes, tetrahedral elements and node sets from a mesh deck.

    Args:
        path: Deck written by ``write_ccx_deck``.

    Returns:
        The mesh.

    Raises:
        ValueError: If the deck has no nodes or no tetrahedral elements.

    """
    nodes: list[list[float]] = []
    elems: list[list[int]] = []
    etype = ""
    nsets: dict[str, list[int]] = {}
    block: str | None = None
    current_set = ""
    for raw in Path(path).read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            name, params = _keyword(line)
            block = None
            if name == "*NODE":
                block = "node"
            elif name == "*ELEMENT" and params.get("TYPE", "").upper() in ("C3D4", "C3D10"):
                block, etype = "elem", params["TYPE"].upper()
            elif name == "*NSET" and "NSET" in params:
                block, current_set = "nset", params["NSET"].upper()
                nsets.setdefault(current_set, [])
            continue
        if block == "node":
            nodes.append([float(v) for v in line.split(",")])
        elif block == "elem":
            elems.append([int(v) for v in line.split(",")])
        elif block == "nset":
            nsets[current_set] += [int(v) for v in line.split(",") if v.strip()]
    if not nodes or not elems:
        raise ValueError(f"{path}: no nodes or no C3D4/C3D10 elements found")
    node_arr = np.array(nodes)
    order = np.argsort(node_arr[:, 0])
    node_arr = node_arr[order]
    elem_arr = np.array(elems, dtype=np.int64)
    return DeckMesh(
        node_ids=node_arr[:, 0].astype(np.int64),
        coords=node_arr[:, 1:4],
        element_ids=elem_arr[:, 0],
        connectivity=elem_arr[:, 1:],
        element_type=etype,
        nsets={k: np.array(sorted(set(v)), dtype=np.int64) for k, v in nsets.items()},
    )
