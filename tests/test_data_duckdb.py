"""DuckDB registry: typed tables, long-format run_modes, JSON migration, Parquet export."""

import pandas as pd
import pytest

from nvh_agent.cad.params import PARAM_RANGES
from nvh_agent.data.duckdb_registry import DuckDbRegistry, default_db_path, migrate_json
from nvh_agent.data.export import export_parquet, relativize_paths
from nvh_agent.registry import JsonRegistry

DESIGN = {
    "name": "default",
    "params": {name: float(lo) for name, (lo, _hi) in PARAM_RANGES.items()},
    "volume_mm3": 53706.2,
    "mass_kg": 0.4216,
    "cog_mm": [20.95, 40.0, 21.09],
    "n_bolt_hole_faces": 2,
    "build_time_s": 2.5,
}
MESH = {
    "design_id": "design-a",
    "element_size_mm": 3.0,
    "passed": True,
    "n_elements": 17667,
    "n_nodes": 33329,
    "n_fixed_nodes": 522,
    "quality": {"min_scaled_jacobian": 0.608, "min_gamma": 0.19, "pct_poor": 0.0},
    "problems": [],
    "mesh_time_s": 1.9,
}
RUN = {
    "status": "ok",
    "mesh_id": "mesh-a",
    "design_id": "design-a",
    "n_modes": 3,
    "frequencies_hz": [261.54, 479.47, 1297.32],
    "mode_labels": ["fore_aft_1", "lateral_1", "fore_aft_2"],
    "eff_mass_pct": [[16.6, 0.0, 42.5], [0.0, 28.5, 0.0], [14.9, 0.0, 35.9]],
    "flexing_member": ["base", "base", "web"],
    "mass_kg": 0.4216,
    "wall_time_s": 9.0,
    "post_time_s": 0.8,
    "threads": 5,
}


@pytest.fixture
def reg(tmp_path) -> DuckDbRegistry:
    r = DuckDbRegistry(tmp_path)
    r.register("design", "design-a", DESIGN)
    r.register("mesh", "mesh-a", MESH)
    r.register("run", "modal-a", RUN)
    return r


def test_typed_columns(reg) -> None:
    d = reg.query("SELECT * FROM designs").iloc[0]
    assert d["base_thickness"] == PARAM_RANGES["base_thickness"][0]
    assert d["mass_kg"] == 0.4216 and d["cad_time_s"] == 2.5 and d["cog_z_mm"] == 21.09
    m = reg.query("SELECT * FROM meshes").iloc[0]
    assert m["n_nodes"] == 33329 and m["min_gamma"] == 0.19 and bool(m["passed"])
    r = reg.query("SELECT * FROM runs").iloc[0]
    assert (r["f1"], r["f3"]) == (261.54, 1297.32) and pd.isna(r["f4"])
    assert r["label_2"] == "lateral_1" and r["label_4"] is None
    assert list(r["eff_mass_z_pct"]) == [42.5, 0.0, 35.9]
    # stage times joined from the design and mesh rows
    assert (r["cad_time_s"], r["mesh_time_s"], r["solve_time_s"]) == (2.5, 1.9, 9.0)
    assert r["total_time_s"] == pytest.approx(2.5 + 1.9 + 9.0 + 0.8)
    assert r["status"] == "ok" and r["git_commit"]


def test_run_modes_long_format_is_rewritten(reg) -> None:
    modes = reg.query("SELECT * FROM run_modes ORDER BY mode_index")
    assert list(modes["label"]) == ["fore_aft_1", "lateral_1", "fore_aft_2"]
    assert list(modes["family"]) == ["fore_aft", "lateral", "fore_aft"]
    assert modes.iloc[1]["eff_mass_y_pct"] == 28.5 and modes.iloc[2]["flexing_member"] == "web"
    reg.register("run", "modal-a", {"frequencies_hz": [100.0], "mode_labels": ["lateral_1"]})
    modes = reg.query("SELECT * FROM run_modes")
    assert len(modes) == 1 and modes.iloc[0]["freq_hz"] == 100.0


def test_failed_run_is_queryable(reg) -> None:
    reg.register(
        "run",
        "modal-bad",
        {"status": "failed", "failure_stage": "timeout", "failure_reason": "ccx > 5 s"},
    )
    bad = reg.query("SELECT status, failure_stage FROM runs WHERE id = 'modal-bad'")
    assert tuple(bad.iloc[0]) == ("failed", "timeout")
    assert reg.query("SELECT count(*) AS n FROM run_modes WHERE run_id = 'modal-bad'")["n"][0] == 0


def test_get_returns_the_same_record_as_json(tmp_path) -> None:
    js = JsonRegistry(tmp_path / "j").register("run", "modal-a", RUN)
    db = DuckDbRegistry(tmp_path / "d").register("run", "modal-a", RUN)
    strip = lambda r: {k: v for k, v in r.items() if k not in ("created", "updated")}  # noqa: E731
    assert strip(js) == strip(db)
    assert strip(DuckDbRegistry(tmp_path / "d").get("run", "modal-a")) == strip(js)


def test_migration_from_json(tmp_path) -> None:
    src = JsonRegistry(tmp_path)
    src.register("design", "design-a", DESIGN)
    src.register("mesh", "mesh-a", MESH)
    src.register("run", "modal-a", RUN)
    src.register("report", "report-a", {"html": "x.html"})
    src.log_call("build_design", {"params": {}}, 1.5, "ok")
    src.log_call("run_modal", {"mesh_id": "m"}, 0.2, "error", "boom")
    counts = migrate_json(tmp_path)
    assert counts == {"design": 1, "mesh": 1, "run": 1, "report": 1, "tool_calls": 2}
    dst = DuckDbRegistry(tmp_path)
    for kind, rid in (("design", "design-a"), ("run", "modal-a"), ("report", "report-a")):
        assert dst.get(kind, rid) == src.get(kind, rid)  # stamps kept as well
    assert [c["tool"] for c in dst.calls()] == ["build_design", "run_modal"]
    assert dst.calls()[1]["error"] == "boom"
    assert dst.query("SELECT count(*) AS n FROM run_modes")["n"][0] == 3
    again = migrate_json(tmp_path)  # repeatable: no duplicates
    assert again["tool_calls"] == 0 and len(dst.list("run")) == 1 and len(dst.calls()) == 2


def test_parquet_export_round_trip(reg, tmp_path) -> None:
    reg.log_call("build_design", {"params": {"rib_count": 2}}, 0.1, "ok")
    out = tmp_path / "exports"
    counts = export_parquet(reg.db_path, out)
    assert counts["designs"] == 1 and counts["run_modes"] == 3 and counts["tool_calls"] == 1
    for table in ("designs", "meshes", "runs", "run_modes"):
        back = pd.read_parquet(out / f"{table}.parquet")
        orig = reg.query(f"SELECT * FROM {table}")
        assert list(back.columns) == list(orig.columns)
        assert len(back) == len(orig)
    runs = pd.read_parquet(out / "runs.parquet")
    assert list(runs.iloc[0]["eff_mass_x_pct"]) == [16.6, 0.0, 14.9]
    assert runs.iloc[0]["f2"] == 479.47


def test_default_db_path(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("NVH_DUCKDB_PATH", raising=False)
    assert default_db_path(tmp_path) == tmp_path.resolve() / "nvh.duckdb"
    monkeypatch.setenv("NVH_DUCKDB_PATH", str(tmp_path / "x.duckdb"))
    assert default_db_path(tmp_path / "other") == tmp_path / "x.duckdb"


def test_export_missing_db(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="no DuckDB registry"):
        export_parquet(tmp_path / "nope.duckdb", tmp_path)


def test_relativize_paths_plain_and_json(tmp_path) -> None:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    root = r"X:\some dir\repo"
    plain = root + r"\runs\mcp\a.inp"
    record = r'{"step_path": "X:\\some dir\\repo\\runs\\b.step"}'  # JSON-escaped
    tab = pa.table({"p": [plain, "keep"], "n": [1, 2],
                    "j": pa.array([record, "{}"], type=pa.json_())})  # fmt: skip
    f = tmp_path / "t.parquet"
    pq.write_table(tab, f)
    assert relativize_paths(f, root) is True
    out = pq.read_table(f)
    assert out["p"].to_pylist() == [r"runs\mcp\a.inp", "keep"]
    assert out["j"].to_pylist()[0] == r'{"step_path": "runs\\b.step"}'
    assert out["n"].to_pylist() == [1, 2]
    assert relativize_paths(f, root) is False
