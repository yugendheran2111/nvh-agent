"""In-memory tetrahedral mesh passed between meshing and solver steps."""

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from nvh_agent.mesh.quality import QualityReport


@dataclass
class TetMesh:
    """A tetrahedral volume mesh in CalculiX node order (lengths in mm).

    Attributes:
        node_ids: ``[n]`` positive node ids.
        coords: ``[n, 3]`` node coordinates in mm, aligned with ``node_ids``.
        element_ids: ``[m]`` positive element ids.
        connectivity: ``[m, 4]`` (C3D4) or ``[m, 10]`` (C3D10) node ids in
            CalculiX order.
        hole_node_sets: Hole index -> node ids on that hole's surfaces.
        hole_surfaces: Hole index -> matched geometry surface ids.
        fillet_surfaces: Matched fillet surface ids.
        element_size: Global target element size in mm.
        refinement: Local size factor near holes / fillets (None = off).
        quality: Quality report, if computed.
        source: Provenance (STEP / tag paths, CAD parameters, timings).

    """

    node_ids: np.ndarray
    coords: np.ndarray
    element_ids: np.ndarray
    connectivity: np.ndarray
    hole_node_sets: dict[int, np.ndarray]
    hole_surfaces: dict[int, list[int]]
    fillet_surfaces: list[int]
    element_size: float
    refinement: float | None
    quality: QualityReport | None = None
    source: dict[str, Any] = field(default_factory=dict)

    @property
    def order(self) -> int:
        """Element order: 1 (C3D4) or 2 (C3D10)."""
        return 2 if self.connectivity.shape[1] == 10 else 1

    @property
    def element_type(self) -> str:
        """CalculiX element type name."""
        return "C3D10" if self.order == 2 else "C3D4"

    @property
    def fixed_node_ids(self) -> np.ndarray:
        """Sorted unique node ids on all bolt-hole surfaces."""
        if not self.hole_node_sets:
            return np.array([], dtype=int)
        return np.unique(np.concatenate(list(self.hole_node_sets.values())))

    def element_coords(self) -> np.ndarray:
        """Return node coordinates per element, ``[m, k, 3]`` in mm."""
        index = np.full(int(self.node_ids.max()) + 1, -1, dtype=np.int64)
        index[self.node_ids] = np.arange(len(self.node_ids))
        return self.coords[index[self.connectivity]]
