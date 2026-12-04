"""Load a modal run folder into arrays for post-processing.

A run folder (see :func:`nvh_agent.solver.modal.run_modal`) holds the mesh
deck ``mesh.inp``, ``modes.npz`` and ``result.json``. This module joins the
mesh and the mode shapes on node ids. Units: mm, t, Hz; mode shapes in
mm per sqrt(t) (unit modal mass).
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.mesh.ccx_reader import DeckMesh, read_ccx_mesh
from nvh_agent.mesh.tet10 import corner_signed_volumes, tet10_volumes
from nvh_agent.solver.modal import MESH_DECK_NAME, RESULT_JSON, RunResult


@dataclass
class RunModes:
    """Mesh and mode shapes of one run, aligned on the mesh node order.

    Attributes:
        result: The stored run result.
        mesh: Mesh read from the run's ``mesh.inp``.
        shapes: ``[m, n, 3]`` mode shapes at ``mesh.coords``.
        frequencies: ``[m]`` frequencies in Hz.

    """

    result: RunResult
    mesh: DeckMesh
    shapes: np.ndarray
    frequencies: np.ndarray

    @property
    def design(self) -> dict[str, Any]:
        """Bracket parameters from the deck meta."""
        return dict(self.result.meta.get("design", {}))

    def node_weights(self) -> np.ndarray:
        """Nodal weights proportional to mass (element volume shared equally)."""
        idx = self.mesh.index_of(self.mesh.connectivity)
        if idx.shape[1] == 10:
            vols = tet10_volumes(self.mesh.coords[idx])
        else:
            vols = np.abs(corner_signed_volumes(self.mesh.coords[idx]))
        w = np.zeros(len(self.mesh.node_ids))
        np.add.at(w, idx.ravel(), np.repeat(vols / idx.shape[1], idx.shape[1]))
        return w


def load_run(run_dir: str | Path) -> RunResult:
    """Read ``result.json`` of a run folder."""
    run_dir = Path(run_dir)
    return RunResult.from_json(json.loads((run_dir / RESULT_JSON).read_text()), run_dir)


def save_run(result: RunResult) -> Path:
    """Write ``result.json`` back into the run folder (e.g. after labelling)."""
    path = Path(result.run_dir) / RESULT_JSON
    path.write_text(json.dumps(result.to_json(), indent=2))
    return path


def load_run_modes(run: RunResult | str | Path) -> RunModes:
    """Load mesh and mode shapes of a run.

    Args:
        run: A run result or its folder.

    Returns:
        Mesh and shapes on the same node order.

    Raises:
        ValueError: If the mode-shape nodes are not all in the mesh.

    """
    result = run if isinstance(run, RunResult) else load_run(run)
    mesh = read_ccx_mesh(Path(result.run_dir) / MESH_DECK_NAME)
    with np.load(result.modes_path) as z:
        node_ids, disp = z["node_ids"], z["displacements"]
        freqs = z["frequencies"] if "frequencies" in z else np.asarray(result.frequencies)
    idx = mesh.index_of(node_ids)
    if np.any(idx >= len(mesh.node_ids)) or not np.array_equal(mesh.node_ids[idx], node_ids):
        raise ValueError(f"{result.run_dir}: modes.npz nodes do not match mesh.inp")
    shapes = np.zeros((disp.shape[0], len(mesh.node_ids), 3))
    shapes[:, idx] = disp
    return RunModes(result=result, mesh=mesh, shapes=shapes, frequencies=np.asarray(freqs))
