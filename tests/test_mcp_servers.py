"""Integration: start each MCP server as configured in .mcp.json and talk stdio.

Every server is launched with the exact command and arguments of
``.mcp.json`` (absolute python path, script path containing the space in
"NVH agent"), from a different working directory, with ``NVH_RUNS_ROOT``
pointing at a temporary workspace.
"""

import asyncio
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from nvh_agent.agent.config import load_mcp_config

REPO = Path(__file__).resolve().parents[1]
CONFIG = load_mcp_config()["mcpServers"]
EXPECTED_TOOLS = {
    "nvh-cad": {"get_parameter_schema", "build_design", "list_designs"},
    "nvh-mesh": {"mesh_design"},
    "nvh-solver": {"run_modal", "estimate_cost"},
    "nvh-post": {"evaluate_design", "evaluate_targets", "compare_runs", "generate_report"},
    "nvh-surrogate": {"model_info", "predict", "suggest_designs", "pareto_front", "exact_mass"},
}
RESOURCES = {
    "nvh://notes/parameter_sensitivity",
    "nvh://docs/insights",
    "nvh://targets/examples",
    "nvh://results/baseline",
}
COARSE = 6.0  # mm, fast meshes for the end-to-end chain
TARGETS = {"f1_min_hz": 300, "mass_increase_max_pct": 30}


def _params(name: str, root: Path, backend: str = "json") -> StdioServerParameters:
    cfg = CONFIG[name]
    command = cfg["command"]
    if not Path(command).is_file():  # e.g. CI without the E: env: same interpreter
        command = sys.executable
    return StdioServerParameters(
        command=command,
        args=cfg["args"],
        env={**cfg.get("env", {}), "NVH_RUNS_ROOT": str(root), "NVH_REGISTRY_BACKEND": backend},
        cwd=str(root),
    )


def _payload(result: Any) -> Any:
    """Tool result -> Python value (or the error text)."""
    if result.is_error:
        return result.content[0].text
    data = result.structured_content
    if isinstance(data, dict) and set(data) == {"result"}:
        return data["result"]
    return data


def session(
    name: str,
    root: Path,
    calls: list[tuple[str, dict]],
    read: tuple = (),
    backend: str = "json",
) -> dict:
    """Start a server, list tools/resources, run calls in order, read resources."""

    async def go() -> dict:
        async with Client(_params(name, root, backend)) as client:
            tools = (await client.list_tools()).tools
            resources = (await client.list_resources()).resources
            results = []
            for tool, args in calls:
                r = await client.call_tool(tool, args)
                results.append((r.is_error, _payload(r)))
            texts = {uri: (await client.read_resource(uri)).contents[0].text for uri in read}
            return {
                "tools": {t.name: t for t in tools},
                "resources": {str(r.uri) for r in resources},
                "results": results,
                "texts": texts,
            }

    return asyncio.run(go())


def test_all_servers_list_their_tools_and_resources(tmp_path) -> None:
    total = 0
    for name, expected in EXPECTED_TOOLS.items():
        out = session(name, tmp_path, [], read=tuple(RESOURCES) if name == "nvh-post" else ())
        assert set(out["tools"]) == expected
        total += len(out["tools"])
        for tool in out["tools"].values():
            assert len(tool.description) > 200, f"{tool.name} docstring too short for the agent"
        if name == "nvh-post":
            assert out["resources"] == RESOURCES
            assert "measured, DOE step 7" in out["texts"]["nvh://notes/parameter_sensitivity"]
            assert json.loads(out["texts"]["nvh://results/baseline"])["modes"][0]["label"]
            assert json.loads(out["texts"]["nvh://targets/examples"])["examples"]
    assert total == 15


@pytest.mark.gmsh  # the mesh error path needs Gmsh
@pytest.mark.freecad
def test_error_paths_are_actionable(tmp_path) -> None:
    cad = session(
        "nvh-cad",
        tmp_path,
        [
            ("build_design", {"params": {"rib_count": 7}}),
            ("build_design", {"params": {"thickness": 5}}),
            ("get_parameter_schema", {}),
        ],
    )["results"]
    assert cad[0][0] and "rib_count=7 is out of range [0, 6]" in cad[0][1]
    assert cad[1][0] and "valid names" in cad[1][1]
    assert not cad[2][0] and len(cad[2][1]["parameters"]) == 12
    mesh = session(
        "nvh-mesh",
        tmp_path,
        [
            ("mesh_design", {"design_id": "design-nope"}),
            ("mesh_design", {"design_id": "d", "element_size_mm": 50}),
        ],
    )
    assert "unknown design id 'design-nope'" in mesh["results"][0][1]
    assert "element_size_mm=50.0 out of range [1.0, 10.0] mm" in mesh["results"][1][1]
    solver = session("nvh-solver", tmp_path, [("run_modal", {"mesh_id": "mesh-nope"})])
    assert "unknown mesh id" in solver["results"][0][1]
    post = session(
        "nvh-post",
        tmp_path,
        [
            ("evaluate_targets", {"run_id": "modal-nope", "targets": {"f1_min_hz": 1}}),
            ("evaluate_design", {"params": {}, "targets": {"f1_minimum": 3}}),
        ],
    )["results"]
    assert "unknown run id" in post[0][1] and "unknown target 'f1_minimum'" in post[1][1]
    from nvh_agent.registry import JsonRegistry

    calls = JsonRegistry(tmp_path).calls()
    assert [c["status"] for c in calls].count("error") == 7
    assert any(c["tool"] == "get_parameter_schema" and c["status"] == "ok" for c in calls)


@pytest.mark.freecad
@pytest.mark.gmsh
def test_cad_and_mesh_tools_over_stdio(tmp_path) -> None:
    cad = session(
        "nvh-cad",
        tmp_path,
        [
            ("build_design", {"params": {}, "name": "default"}),
            (
                "build_design",
                {"params": {"base_thickness": 1.0, "web_thickness": 1.0, "rib_thickness": 1.0}},
            ),
            ("build_design", {"params": {}}),
            ("list_designs", {}),
        ],
    )["results"]
    assert not any(err for err, _ in cad)
    default, thin, again, listing = (r for _, r in cad)
    assert default["mass_kg"] == pytest.approx(0.4216, abs=1e-4)
    assert Path(default["preview_png"]).is_file() and not default["cached"]
    assert again["cached"] and again["design_id"] == default["design_id"]
    assert {d["design_id"] for d in listing} == {default["design_id"], thin["design_id"]}
    mesh = session(
        "nvh-mesh",
        tmp_path,
        [
            ("mesh_design", {"design_id": default["design_id"], "element_size_mm": COARSE}),
            ("mesh_design", {"design_id": thin["design_id"], "element_size_mm": 10.0}),
        ],
    )["results"]
    (_, ok), (_, bad) = mesh
    assert ok["passed"] and ok["n_nodes"] > 1000 and Path(ok["deck_path"]).is_file()
    assert not bad["passed"] and bad["deck_path"] is None
    assert "reduce element_size" in bad["suggestion"] and bad["problems"]
    solver = session("nvh-solver", tmp_path, [("run_modal", {"mesh_id": bad["mesh_id"]})])
    assert "failed quality" in solver["results"][0][1]


@pytest.mark.solver
@pytest.mark.freecad
@pytest.mark.gmsh
@pytest.mark.ccx
def test_every_tool_end_to_end_over_stdio(tmp_path) -> None:
    (_, d1), (_, d2) = session(
        "nvh-cad",
        tmp_path,
        [
            ("build_design", {"params": {}, "name": "default"}),
            (
                "build_design",
                {"params": {"base_thickness": 5.0, "web_thickness": 5.0}, "name": "wall 5"},
            ),
        ],
    )["results"]
    (_, m1), (_, m2) = session(
        "nvh-mesh",
        tmp_path,
        [
            ("mesh_design", {"design_id": d1["design_id"], "element_size_mm": COARSE}),
            ("mesh_design", {"design_id": d2["design_id"], "element_size_mm": COARSE}),
        ],
    )["results"]
    res = session(
        "nvh-solver",
        tmp_path,
        [
            ("estimate_cost", {"mesh_id": m1["mesh_id"], "n_modes": 6}),
            ("run_modal", {"mesh_id": m1["mesh_id"], "n_modes": 6}),
            ("run_modal", {"mesh_id": m1["mesh_id"], "n_modes": 6}),
            ("estimate_cost", {"mesh_id": m2["mesh_id"], "n_modes": 6}),
            ("estimate_cost", {"mesh_id": m1["mesh_id"], "n_modes": 6}),
        ],
    )["results"]
    assert not any(err for err, _ in res), res
    est0, r1, r1_again, est2, est1 = (r for _, r in res)
    assert est0["expected_wall_time_s"] is None and est0["basis"]["n_runs"] == 0
    assert not r1["cached"] and r1_again["cached"] and r1_again["run_id"] == r1["run_id"]
    assert len(r1["frequencies_hz"]) == 6 and r1["mode_labels"][0] == "fore_aft_1"
    assert est2["expected_wall_time_s"] > 0 and est1["cached"]
    post = session(
        "nvh-post",
        tmp_path,
        [
            (
                "evaluate_design",
                {
                    "params": {"base_thickness": 5.0, "web_thickness": 5.0},
                    "targets": TARGETS,
                    "baseline_run_id": r1["run_id"],
                    "element_size_mm": COARSE,
                    "n_modes": 6,
                },
            ),
            ("evaluate_targets", {"run_id": r1["run_id"], "targets": {"f1_min_hz": 200}}),
            ("compare_runs", {"baseline_run_id": r1["run_id"], "run_id": r1["run_id"]}),
            ("generate_report", {"run_ids": [r1["run_id"]], "targets": {"f1_min_hz": 200}}),
        ],
    )["results"]
    assert not any(err for err, _ in post), post
    ev, targets, same, report = (r for _, r in post)
    assert ev["cached"] == {"design": True, "mesh": True, "run": False}
    assert ev["mesh"]["n_nodes"] == m2["n_nodes"]
    assert ev["frequencies_hz"][0] > r1["frequencies_hz"][0]  # thicker wall, stiffer
    assert [c["name"] for c in ev["evaluation"]["criteria"]] == list(TARGETS)
    assert ev["comparison"]["pairs"][0]["mac"] > 0.9
    assert targets["passed"] is True
    assert all(p["mac"] == pytest.approx(1.0, abs=1e-3) for p in same["pairs"])
    assert Path(report["reports"][0]["path"]).is_file()
    assert len(json.dumps(ev)) < 8000  # compact: no mode-shape arrays
    from nvh_agent.registry import JsonRegistry

    reg = JsonRegistry(tmp_path)
    tools_called = {c["tool"] for c in reg.calls() if c["status"] == "ok"}
    assert tools_called == {
        "build_design",
        "mesh_design",
        "run_modal",
        "estimate_cost",
        "evaluate_design",
        "evaluate_targets",
        "compare_runs",
        "generate_report",
    }
    assert len(reg.list("run")) == 2 and len(reg.list("report")) == 1


@pytest.mark.solver
@pytest.mark.freecad
@pytest.mark.gmsh
@pytest.mark.ccx
def test_parallel_solves_wait_for_the_lock_and_timeouts(tmp_path, monkeypatch) -> None:
    from nvh_agent import pipeline
    from nvh_agent.filelock import FileLock

    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    ws = pipeline.open_workspace()
    meshes = []
    for t in (4.0, 4.5, 5.0):
        d = pipeline.build_design({"base_thickness": t}, ws=ws)
        meshes.append(pipeline.mesh_design(d["design_id"], COARSE, ws=ws)["mesh_id"])
    # held lock -> "solver busy" after timeout_s
    with FileLock(ws.solver_lock), pytest.raises(pipeline.StageFailedError, match="solver busy"):
        pipeline.run_modal(meshes[2], 6, timeout_s=1.0, ws=ws)
    results: dict[str, dict] = {}

    def solve(mid: str) -> None:
        results[mid] = pipeline.run_modal(mid, 6, ws=ws)

    threads = [threading.Thread(target=solve, args=(m,)) for m in meshes[:2]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    waits = sorted(r["lock_wait_s"] for r in results.values())
    assert waits[0] < 0.5 and waits[1] > 0.5  # second solve waited for the first
    assert waits[1] >= 0.8 * min(r["wall_time_s"] for r in results.values())
    # real ccx timeout on a finer mesh
    fine = pipeline.mesh_design(pipeline.build_design({}, ws=ws)["design_id"], 3.0, ws=ws)
    with pytest.raises(pipeline.StageFailedError, match=r"ccx exceeded timeout_s=1.0 s"):
        pipeline.run_modal(fine["mesh_id"], 10, timeout_s=1.0, ws=ws)


@pytest.mark.solver
@pytest.mark.freecad
@pytest.mark.gmsh
@pytest.mark.ccx
def test_unchanged_servers_on_the_duckdb_backend(tmp_path) -> None:
    from nvh_agent.data.duckdb_registry import DuckDbRegistry

    ((_, design),) = session(
        "nvh-cad", tmp_path, [("build_design", {"params": {}})], backend="duckdb"
    )["results"]
    ((_, mesh),) = session(
        "nvh-mesh",
        tmp_path,
        [("mesh_design", {"design_id": design["design_id"], "element_size_mm": COARSE})],
        backend="duckdb",
    )["results"]
    (_, run), (_, ev), (err, msg) = session(
        "nvh-solver",
        tmp_path,
        [
            ("run_modal", {"mesh_id": mesh["mesh_id"], "n_modes": 6}),
            ("estimate_cost", {"mesh_id": mesh["mesh_id"]}),
            ("run_modal", {"mesh_id": "mesh-nope"}),
        ],
        backend="duckdb",
    )["results"]
    assert run["frequencies_hz"][0] == pytest.approx(262.24, rel=0.01)  # step-4 value at 6 mm
    assert "expected_wall_time_s" in ev and err and "unknown mesh id" in msg
    reg = DuckDbRegistry(tmp_path)
    row = reg.query("SELECT * FROM runs").iloc[0]
    assert row["status"] == "ok" and row["label_1"] == "fore_aft_1" and row["f6"] > 0
    assert row["cad_time_s"] > 0 and row["mesh_time_s"] > 0 and row["total_time_s"] > 0
    assert len(reg.query("SELECT * FROM run_modes")) == 6
    calls = reg.calls()
    assert [c["tool"] for c in calls] == [
        "build_design",
        "mesh_design",
        "run_modal",
        "estimate_cost",
        "run_modal",
    ]
    assert calls[-1]["status"] == "error"
    assert not (tmp_path / "registry" / "index.json").exists()
