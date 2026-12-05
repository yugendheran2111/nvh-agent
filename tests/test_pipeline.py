"""Tool-layer unit tests that need no FreeCAD, Gmsh or ccx (fixture records)."""

import json
import os
from pathlib import Path

import pytest

from nvh_agent import knowledge, pipeline
from nvh_agent.cad.params import PARAM_RANGES
from nvh_agent.mcp_support import audited
from nvh_agent.pipeline import InvalidInputError, StageFailedError
from nvh_agent.post.targets import validate_targets
from nvh_agent.solver.ccx import env_path_dirs, env_with_conda_paths


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    return pipeline.open_workspace()


def test_parameter_schema_covers_every_parameter() -> None:
    schema = pipeline.parameter_schema()
    names = [p["name"] for p in schema["parameters"]]
    assert names == list(PARAM_RANGES)
    by = {p["name"]: p for p in schema["parameters"]}
    assert by["base_thickness"] == {
        "name": "base_thickness",
        "unit": "mm",
        "type": "number",
        "default": 4.0,
        "min": 1.0,
        "max": 15.0,
        "description": "Thickness of the base flange (along z).",
    }
    assert by["rib_count"]["type"] == "integer" and by["rib_count"]["unit"] == "count"
    assert "bolt-hole keep-out" in by["rib_height_ratio"]["description"]  # continuation line
    assert all(p["description"] for p in schema["parameters"])
    assert len(schema["constraints"]) == 6


def test_out_of_range_parameter_is_actionable() -> None:
    with pytest.raises(InvalidInputError, match=r"rib_count=7 is out of range \[0, 6\]"):
        pipeline.make_params({"rib_count": 7})


def test_unknown_parameter_lists_valid_names() -> None:
    with pytest.raises(InvalidInputError, match=r"unknown parameter.*'thickness'.*base_thickness"):
        pipeline.make_params({"thickness": 5})


def test_infeasible_combination_is_explained() -> None:
    with pytest.raises(InvalidInputError, match=r"base_thickness=10.0 is too thick"):
        pipeline.make_params({"base_thickness": 10.0, "base_width": 25.0})


def test_legacy_wall_thickness_input_explains_the_split() -> None:
    with pytest.raises(InvalidInputError, match=r"split into base_thickness.*base_thickness=5"):
        pipeline.make_params({"wall_thickness": 5})


def test_design_id_is_a_stable_content_hash() -> None:
    a = pipeline.design_id(pipeline.make_params({"base_thickness": 5, "rib_count": 2.0}))
    b = pipeline.design_id(pipeline.make_params({"base_thickness": 5.0}))
    c = pipeline.design_id(pipeline.make_params({"base_thickness": 5.5}))
    assert a == b != c and a.startswith("design-") and len(a) == len("design-") + 12
    assert pipeline.mesh_id(a, 3.0) == pipeline.mesh_id(a, 3) != pipeline.mesh_id(a, 2.0)


@pytest.mark.gmsh  # pipeline.mesh_design imports the mesher (gmsh)
def test_missing_ids_name_the_kind(ws) -> None:
    with pytest.raises(InvalidInputError, match="unknown design id 'design-nope'"):
        pipeline.mesh_design("design-nope", ws=ws)
    with pytest.raises(InvalidInputError, match="unknown mesh id"):
        pipeline.run_modal("mesh-nope", ws=ws)
    with pytest.raises(InvalidInputError, match="unknown run id"):
        pipeline.evaluate_targets("modal-nope", {"f1_min_hz": 1}, ws=ws)
    with pytest.raises(InvalidInputError, match="unknown mesh id"):
        pipeline.estimate_cost("mesh-nope", ws=ws)


@pytest.mark.gmsh
def test_ranges_are_checked_before_lookup(ws) -> None:
    with pytest.raises(InvalidInputError, match=r"element_size_mm=0.2 out of range \[1.0, 10.0\]"):
        pipeline.mesh_design("design-x", 0.2, ws=ws)
    with pytest.raises(InvalidInputError, match=r"n_modes=0 out of range \[1, 30\]"):
        pipeline.run_modal("mesh-x", 0, ws=ws)
    with pytest.raises(InvalidInputError, match=r"n_modes=2.5 must be an integer"):
        pipeline.run_modal("mesh-x", 2.5, ws=ws)


def test_failed_mesh_cannot_be_solved(ws) -> None:
    ws.registry.register(
        "mesh",
        "mesh-bad",
        {
            "design_id": "design-x",
            "passed": False,
            "n_nodes": 10,
            "problems": ["sliver elements: min gamma 0.005 < 0.01"],
            "suggestion": "reduce element_size to about 1.0 mm",
        },
    )
    with pytest.raises(InvalidInputError, match=r"failed quality.*reduce element_size"):
        pipeline.run_modal("mesh-bad", ws=ws)


def test_ccx_failure_points_to_log(ws, monkeypatch, tmp_path) -> None:
    from nvh_agent.solver import modal

    deck = tmp_path / "mesh.inp"
    deck.write_text("*NODE\n")
    ws.registry.register(
        "mesh",
        "mesh-ok",
        {
            "design_id": "design-x",
            "passed": True,
            "n_nodes": 10,
            "deck_path": str(deck),
            "element_size_mm": 3.0,
        },
    )
    failed = modal.RunResult(
        run_id="modal-x",
        status="failed",
        n_modes=10,
        frequencies=[],
        wall_time_s=1.0,
        run_dir=tmp_path,
        dat_path=tmp_path / "a",
        frd_path=tmp_path / "b",
        sta_path=tmp_path / "c",
        log_path=tmp_path / "ccx.log",
        modes_path=tmp_path / "d",
        problems=["*ERROR in e_c3d: nonpositive jacobian"],
    )
    monkeypatch.setattr(modal, "cached_run", lambda *a, **k: None)
    monkeypatch.setattr(modal, "run_modal", lambda *a, **k: failed)
    with pytest.raises(
        StageFailedError, match=r"ccx failed .*nonpositive jacobian; see log at .*ccx.log"
    ):
        pipeline.run_modal("mesh-ok", ws=ws)


def test_ccx_timeout_is_reported(ws, monkeypatch, tmp_path) -> None:
    import subprocess

    from nvh_agent.solver import modal

    ws.registry.register(
        "mesh",
        "mesh-ok",
        {
            "design_id": "design-x",
            "passed": True,
            "n_nodes": 33329,
            "deck_path": str(tmp_path / "mesh.inp"),
            "element_size_mm": 3.0,
        },
    )

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("ccx", 5)

    monkeypatch.setattr(modal, "cached_run", lambda *a, **k: None)
    monkeypatch.setattr(modal, "run_modal", slow)
    with pytest.raises(StageFailedError, match=r"ccx exceeded timeout_s=5 s .*33329 nodes"):
        pipeline.run_modal("mesh-ok", timeout_s=5, ws=ws)


def test_estimate_cost_fits_power_law(ws) -> None:
    ws.registry.register("mesh", "mesh-new", {"design_id": "d", "passed": False, "n_nodes": 40000})
    est = pipeline.estimate_cost("mesh-new", ws=ws)
    assert est["expected_wall_time_s"] is None and est["basis"]["n_runs"] == 0
    for i, (n, t) in enumerate([(10000, 2.0), (20000, 4.0)]):
        ws.registry.register("run", f"modal-{i}", {"n_nodes": n, "wall_time_s": t})
    est = pipeline.estimate_cost("mesh-new", ws=ws)
    assert est["expected_wall_time_s"] == pytest.approx(8.0, rel=1e-6)
    assert est["basis"]["nodes_range"] == [10000, 20000] and "warning" in est["basis"]


def test_targets_are_validated_before_any_work(ws) -> None:
    with pytest.raises(InvalidInputError, match=r"unknown target 'f1_min'.*supported"):
        pipeline.evaluate_design({}, {"f1_min": 300}, ws=ws)
    with pytest.raises(InvalidInputError, match="unknown run id"):
        pipeline.evaluate_design({}, {"f1_min_hz": 300}, baseline_run_id="modal-x", ws=ws)
    assert ws.registry.list("design") == []  # nothing was built


@pytest.mark.parametrize(
    ("targets", "match"),
    [
        ({"f1_min_hz": "300"}, "needs a number"),
        ({"band_avoid_hz": [1400, 1200]}, "lo < hi"),
        ({"f_min_hz": {"mode": 1}}, '"mode"'),
        ({"up_to_mode": 3}, "only valid together"),
        ([1, 2], "must be a dict"),
    ],
)
def test_validate_targets_errors(targets, match) -> None:
    with pytest.raises(ValueError, match=match):
        validate_targets(targets)


def test_validate_targets_accepts_examples() -> None:
    for ex in knowledge.TARGET_EXAMPLES:
        validate_targets(ex["targets"])


def test_audited_tool_records_and_translates_errors(ws) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    def good(x: int) -> dict:
        return {"x": x}

    def bad(x: int) -> dict:
        raise InvalidInputError(f"x={x} out of range [0, 1]")

    def broken(x: int) -> dict:
        raise RuntimeError("boom")

    assert audited("good", good)(x=1) == {"x": 1}
    with pytest.raises(ToolError, match=r"x=5 out of range \[0, 1\]"):
        audited("bad", bad)(x=5)
    with pytest.raises(ToolError, match="internal error: RuntimeError: boom"):
        audited("broken", broken)(x=0)
    calls = ws.registry.calls()
    assert [(c["tool"], c["status"]) for c in calls] == [
        ("good", "ok"),
        ("bad", "error"),
        ("broken", "error"),
    ]
    assert calls[1]["arguments"] == {"x": 5} and "out of range" in calls[1]["error"]
    assert audited("good", good).__wrapped__ is good  # signature kept for the schema


def test_knowledge_resources_exist() -> None:
    assert "measured, DOE step 7" in knowledge.read_text(knowledge.SENSITIVITY_NOTE)
    assert "f3" in knowledge.read_text(knowledge.INSIGHTS)
    base = knowledge.baseline()
    assert base["run_id"] == "modal-0bb46087782c"
    assert [m["label"] for m in base["modes"][:4]] == [
        "fore_aft_1",
        "lateral_1",
        "fore_aft_2",
        "torsion_z_1",
    ]
    assert base["modes"][0]["frequency_hz"] == 261.54 and base["mass_kg"] == 0.42159
    assert json.loads(json.dumps(knowledge.target_examples()))["examples"]


def test_env_paths_put_conda_dirs_first() -> None:
    dirs = env_path_dirs()
    assert dirs and all(Path(d).is_dir() for d in dirs)
    system = r"C:\Windows\system32" if os.name == "nt" else "/usr/bin"
    env = env_with_conda_paths({"PATH": system})
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == str(dirs[0]) and parts[-1] == system


@pytest.mark.ccx  # needs the conda env layout and ccx
def test_bare_interpreter_with_minimal_path_imports_cleanly(tmp_path) -> None:
    """MCP clients start python.exe without `conda activate`: numpy MKL and ccx must load."""
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "CONDA_PREFIX")}
    env["PATH"] = os.environ.get("SystemRoot", r"C:\Windows") + r"\system32"
    code = (
        "import nvh_agent, numpy as np, shutil; "
        "print(round(float(np.linalg.det(np.eye(3) * 2.0)), 6)); "
        "from nvh_agent.solver.ccx import find_ccx; print(find_ccx())"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0] == "8.0"
