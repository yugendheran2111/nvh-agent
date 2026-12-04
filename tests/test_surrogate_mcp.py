"""nvh-surrogate over stdio, launched exactly as configured in .mcp.json.

Uses the committed current model (models/current.json); skipped without one.
"""

import pytest
from test_mcp_servers import session

from nvh_agent.surrogate import search, store

TOOLS = {"model_info", "predict", "suggest_designs", "pareto_front", "exact_mass"}

pytestmark = pytest.mark.skipif(
    not (store.models_dir() / store.CURRENT_FILE).is_file(), reason="no trained surrogate"
)


def test_surrogate_tools_over_stdio(tmp_path) -> None:
    calls = [
        ("model_info", {}),
        ("predict", {"params": {}}),
        ("predict", {"params": {"base_thickness": 12.0}}),
        (
            "suggest_designs",
            {
                "targets": {"f1_min_hz": 300, "mass_increase_max_pct": 15},
                "fixed_params": search.ENVELOPE_FIXED,
                "n": 3,
            },
        ),
        ("pareto_front", {"objective": "web_mode", "n_points": 6}),
        ("suggest_designs", {"targets": {"f1_minimum": 3}}),
        ("suggest_designs", {"targets": {"f1_min_hz": 300}, "fixed_params": {"base_length": 200}}),
        ("predict", {"params": {"wall_thickness": 4}}),
    ]
    out = session("nvh-surrogate", tmp_path, calls, read=("nvh://surrogate/accuracy",))
    assert set(out["tools"]) == TOOLS
    assert out["resources"] == {"nvh://surrogate/accuracy"}
    for tool in out["tools"].values():
        assert len(tool.description) > 200, tool.name
    res = out["results"]
    assert not any(err for err, _ in res[:5])
    info, default, outside, sug, front = (r for _, r in res[:5])
    assert info["model_version"] == store.current_name()
    names = [o["name"] for o in info["outputs"]]
    assert names[:6] == ["f1", "f2", "f3", "f4", "f5", "f6"] and "web_mode" in names
    assert info["valid_ranges"]["base_thickness"]["range"] == [2.0, 8.0]
    p = default["predictions"]
    assert p["f1"]["lo95"] <= p["f1"]["value"] <= p["f1"]["hi95"]
    assert 200 < p["f1"]["value"] < 330 and 0.40 < p["mass"]["value"] < 0.44
    assert default["warnings"] == []
    assert any("base_thickness=12" in w for w in outside["warnings"]) and outside["note"]
    assert sug["feasible"] and len(sug["designs"]) == 3
    assert all(d["params"]["base_length"] == 80 for d in sug["designs"])
    assert front["fixed"] == search.ENVELOPE_FIXED and len(front["points"]) <= 6
    (e1, m1), (e2, m2), (e3, m3) = res[5:]
    assert e1 and "unknown target 'f1_minimum'" in m1
    assert e2 and "outside the surrogate's training range" in m2
    assert e3 and "wall_thickness" in m3
    text = out["texts"]["nvh://surrogate/accuracy"]
    assert "MAPE" in text and "evaluate_design" in text


@pytest.mark.freecad
def test_exact_mass_over_stdio(tmp_path) -> None:
    out = session("nvh-surrogate", tmp_path, [("exact_mass", {"params": {}})])
    err, r = out["results"][0]
    assert not err
    assert r["mass_kg"] == pytest.approx(0.4216, abs=1e-4)
    assert abs(r["surrogate_error_pct"]) < 5
