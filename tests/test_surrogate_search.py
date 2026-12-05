"""Target checks, Pareto sort and design suggestions on the surrogate."""

import statistics
import time

import numpy as np
import pytest

from nvh_agent.data.doe import DISCRETE, DOE_RANGES, doe_problems
from nvh_agent.surrogate import search, store
from nvh_agent.surrogate.surrogate import Prediction


def _pred(f: list[list[float]], mass: list[float], rel: float = 0.05) -> Prediction:
    """Fake prediction: f1..f6 + mass with +-rel intervals."""
    med = np.column_stack([np.array(f), np.array(mass)])
    outs = ["f1", "f2", "f3", "f4", "f5", "f6", "mass"]
    return Prediction(outs, med, med * (1 - rel), med * (1 + rel), np.full(med.shape, rel / 2))


def test_check_targets_is_conservative() -> None:
    pred = _pred([[330, 500, 1300, 1600, 3000, 4000], [310, 500, 1100, 1500, 3000, 4000]],
                 [0.44, 0.44])  # fmt: skip
    r = search.check_targets({"f1_min_hz": 300, "mass_increase_max_pct": 15}, pred)
    # design 0: lower bound 313.5 >= 300; design 1: lower bound 294.5 < 300 (median passes)
    assert r["safe"].tolist() == [True, False] and r["median_ok"].tolist() == [True, True]
    band = search.check_targets({"band_avoid_hz": [1200, 1400], "up_to_mode": 6}, pred)
    # design 0: f3 = 1300 inside; design 1: f3 interval up to 1155, f4 from 1425: clear
    assert band["safe"].tolist() == [False, True]
    band3 = search.check_targets({"band_avoid_hz": [1200, 1400], "up_to_mode": 2}, pred)
    assert band3["safe"].all()
    lab = search.check_targets({"f_max_hz": {"mode": 3, "hz": 1250}}, pred)
    assert lab["safe"].tolist() == [False, True]
    with pytest.raises(search.SearchInputError, match="unknown target"):
        search.check_targets({"f1_minimum": 3}, pred)
    with pytest.raises(search.SearchInputError, match="not predicted"):
        search.check_targets({"f_min_hz": {"mode": "torsion_z_1", "hz": 1}}, pred)


def test_non_dominated() -> None:
    cost = np.array([1.0, 2.0, 2.0, 3.0, 0.5, 4.0])
    gain = np.array([10.0, 12.0, 11.0, 11.5, 5.0, 20.0])
    assert search.non_dominated(cost, gain).tolist() == [4, 0, 1, 5]


@pytest.fixture(scope="module")
def sur():
    try:
        return store.load_surrogate()
    except store.ModelNotFoundError:
        pytest.skip("no trained surrogate in models/")


#: Budget for a warm suggest_designs call, s. The MCP server answers in about 0.2 s
#: on the dev machine (step 8); the generous limit absorbs slow or shared CI runners
#: while still catching a lost candidate cache (a cold build takes several seconds).
WARM_CALL_BUDGET_S = 3.0


def test_suggest_designs_respects_fixed_params_and_ranges(sur) -> None:
    targets = {"f1_min_hz": 300, "mass_increase_max_pct": 15}
    # the first call may build the cached envelope candidate set (cold, several
    # seconds; the MCP server does this in its warm-up before serving), so it is
    # not timed
    out = search.suggest_designs(sur, targets, search.ENVELOPE_FIXED, n=5)
    assert out["feasible"] and 1 <= len(out["designs"]) <= 5
    masses = [d["predicted"]["mass"]["value"] for d in out["designs"]]
    assert masses == sorted(masses)
    for d in out["designs"]:
        p = d["params"]
        assert {k: p[k] for k in search.ENVELOPE_FIXED} == search.ENVELOPE_FIXED
        for k, (lo, hi) in DOE_RANGES.items():
            assert lo - 1e-9 <= p[k] <= hi + 1e-9 or (k == "flange_width" and p[k] == 0)
        assert p["rib_count"] in DISCRETE["rib_count"]
        assert not doe_problems(p)
        assert d["meets_with_margin"] and d["predicted"]["f1"]["lo95"] >= 300
        assert d["predicted"]["mass"]["hi95"] <= search.DEFAULT_MASS_KG * 1.15 + 1e-9
    # warm calls (cached candidates): the median of 3 stays within WARM_CALL_BUDGET_S
    times = []
    for _ in range(3):
        t0 = time.perf_counter()
        search.suggest_designs(sur, targets, search.ENVELOPE_FIXED, n=3)
        times.append(time.perf_counter() - t0)
    assert statistics.median(times) < WARM_CALL_BUDGET_S, times


def test_suggest_designs_reports_infeasible_targets(sur) -> None:
    out = search.suggest_designs(sur, {"f1_min_hz": 5000}, search.ENVELOPE_FIXED, n=2)
    assert not out["feasible"] and "no candidate" in out["message"]
    assert all(not d["meets_with_margin"] for d in out["designs"])


def test_pareto_front_is_monotone(sur) -> None:
    fr = search.pareto_front(sur, "f1", None, n_points=10)
    assert fr["fixed"] == search.ENVELOPE_FIXED and 3 <= len(fr["points"]) <= 10
    m = [p["predicted"]["mass"]["value"] for p in fr["points"]]
    f = [p["predicted"]["f1"]["value"] for p in fr["points"]]
    assert m == sorted(m) and f == sorted(f)
    with pytest.raises(search.SearchInputError, match="objective"):
        search.pareto_front(sur, "mass")
