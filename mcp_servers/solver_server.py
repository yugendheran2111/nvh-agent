"""solver-mcp: CalculiX modal analysis (*FREQUENCY) with mode labelling, stdio transport.

Run: ``python -m mcp_servers.solver_server`` (or this file by path).
"""

from typing import Any

from nvh_agent import pipeline
from nvh_agent.mcp_support import add_tool, create_server

server = create_server(
    "nvh-solver",
    instructions=(
        "Runs CalculiX modal analyses of meshes from the mesh server (mesh_id): steel, "
        "bolt holes fixed, natural frequencies in Hz plus a label per mode (fore_aft_N, "
        "lateral_N, torsion_z_N, local_<member>_N). One solve runs at a time; use "
        "estimate_cost before expensive meshes. Runs are cached by content hash."
    ),
)


def run_modal(mesh_id: str, n_modes: int = 10, timeout_s: float = 300.0) -> dict[str, Any]:
    """Solve the natural frequencies and mode shapes of a mesh and label each mode.

    Args:
        mesh_id: Id returned by mesh_design; the mesh must have passed quality.
        n_modes: Number of modes, integer in [1, 30]. Default 10.
        timeout_s: Limit in s for the solve and for waiting on another running
            solve. Default 300. On timeout ccx is stopped and an error is returned.

    Returns:
        run_id ("modal-<12 hex>"), mesh_id, design_id, frequencies_hz (ascending),
        mode_labels (one per mode, e.g. ["fore_aft_1", "lateral_1", ...]: fore_aft =
        global bending in the x-z plane, lateral = global bending in y,
        torsion_z = web twisting about z, local_<member> = panel mode with little
        effective mass), mass_kg (integrated by ccx), wall_time_s (ccx time of
        the original run), threads, cached (true: result reused, no solve),
        lock_wait_s (time spent waiting for another solve), run_dir, log_path.
        Mode shapes stay on disk in run_dir (modes.npz), never in the response.

    Cost: about 6-16 s at 3 mm (24k-56k nodes, 10 modes, 5 threads), 36-47 s at
    2 mm (83k nodes); about 0.1 s when cached. Call estimate_cost first for
    unusual meshes.
    """
    return pipeline.run_modal(mesh_id, n_modes, timeout_s)


def estimate_cost(mesh_id: str, n_modes: int = 10) -> dict[str, Any]:
    """Predict the ccx wall time of run_modal for a mesh from past runs. Instant.

    Args:
        mesh_id: Id returned by mesh_design.
        n_modes: Number of modes the run would use (default 10).

    Returns:
        mesh_id, n_nodes, n_modes, cached (true: run_modal would reuse a result,
        cost ~0 s), expected_wall_time_s (None if no past runs exist), basis
        {n_runs, model (power law t = a * n_nodes^b fitted to past runs),
        nodes_range, wall_time_range_s}.
    """
    return pipeline.estimate_cost(mesh_id, n_modes)


for _fn in (run_modal, estimate_cost):
    add_tool(server, _fn)


if __name__ == "__main__":
    server.run()
