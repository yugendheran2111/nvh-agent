"""DOE sampler (ranges, constraints, stratification), campaign resume and failure records."""

from collections import Counter

import numpy as np
import pytest

from nvh_agent import pipeline
from nvh_agent.cad.params import PARAM_RANGES, BracketParams
from nvh_agent.data import campaign
from nvh_agent.data.campaign import Task, pending_tasks, run_point
from nvh_agent.data.doe import (
    CANDIDATE_FACTOR,
    DOE_RANGES,
    HOLE_LEVELS,
    LIP_THRESHOLD,
    RIB_LEVELS,
    default_position,
    doe_problems,
    maximin_select,
    normalize,
    sample_test,
    sample_train,
)


@pytest.fixture(scope="module")
def train():
    return sample_train(300)


@pytest.fixture(scope="module")
def test_set():
    return sample_test(60)


def test_doe_ranges_lie_inside_the_cad_ranges() -> None:
    for name, (lo, hi) in DOE_RANGES.items():
        cad_lo, cad_hi = PARAM_RANGES[name]
        assert cad_lo <= lo < hi <= cad_hi, name


def test_points_respect_ranges_and_constraints(train, test_set) -> None:
    for sample in (train, test_set):
        for p in sample.points:
            assert set(p) == set(PARAM_RANGES)
            assert doe_problems(p) == []
            BracketParams(**p)  # CAD constraints hold
            for name, (lo, hi) in DOE_RANGES.items():
                if name == "flange_width" and p[name] == 0:
                    continue
                assert lo <= p[name] <= hi, (name, p[name])
            assert p["flange_width"] == 0 or p["flange_width"] >= LIP_THRESHOLD
            assert p["rib_count"] in RIB_LEVELS and p["hole_count"] in HOLE_LEVELS


def test_rib_count_is_stratified(train, test_set) -> None:
    for sample, n in ((train, 300), (test_set, 60)):
        counts = Counter(p["rib_count"] for p in sample.points)
        assert sorted(counts) == list(RIB_LEVELS)
        assert max(counts.values()) - min(counts.values()) <= 1
        assert sum(counts.values()) == n == len(sample.points)


def test_marginals_cover_the_ranges(train) -> None:
    """Maximin selection spreads points: every continuous parameter fills all 5 bins."""
    for name, (lo, hi) in DOE_RANGES.items():
        v = np.array(
            [p[name] for p in train.points if not (name == "flange_width" and p[name] == 0)]
        )
        hist, _ = np.histogram(
            v, bins=5, range=(lo if name != "flange_width" else LIP_THRESHOLD, hi)
        )
        assert hist.min() >= 15, (name, hist)
    assert {p["hole_count"] for p in train.points} == set(HOLE_LEVELS)


def test_filter_statistics(train, test_set) -> None:
    for s, n in ((train, 300), (test_set, 60)):
        assert s.n_candidates >= CANDIDATE_FACTOR * n
        assert len(s.points) <= s.n_valid < s.n_candidates
        assert 0 < s.rejection_rate < 0.9
        assert set(s.filtered) <= {
            "cad",
            "fillet_vs_wall",
            "rib_gap",
            "rib_foot",
            "holes_outside_flange",
            "lip_size",
        }
    summary = train.summary()
    assert summary["n_points"] == 300 and summary["rejection_rate"] == round(
        train.rejection_rate, 4
    )


def test_maximin_beats_random_selection(train) -> None:
    """The selected set is better spread than a random valid subset of the same size."""
    x = np.array([normalize(p) for p in train.points])
    rng = np.random.default_rng(0)
    rand = rng.random((300, x.shape[1]))
    d_rand = np.linalg.norm(rand[:, None] - rand[None], axis=2)
    np.fill_diagonal(d_rand, np.inf)
    assert train.min_distance > d_rand.min()


def test_maximin_select_respects_quotas() -> None:
    rng = np.random.default_rng(1)
    x = rng.random((200, 3))
    strata = rng.integers(0, 3, 200)
    idx = maximin_select(x, strata, {0: 5, 1: 3, 2: 0}, rng)
    assert Counter(strata[idx].tolist()) == {0: 5, 1: 3} and len(set(idx)) == 8
    with pytest.raises(ValueError, match="quota"):
        maximin_select(x[:3], strata[:3], {0: 10}, rng)


def test_sampling_is_reproducible_and_sets_differ(train, test_set) -> None:
    assert sample_train(300).points == train.points
    assert sample_test(60).points == test_set.points
    keys = {tuple(sorted(p.items())) for p in train.points}
    assert not keys & {tuple(sorted(p.items())) for p in test_set.points}
    assert train.seed != test_set.seed


def test_default_design_is_inside_the_ranges() -> None:
    pos = default_position()
    on_bound = [k for k, v in pos.items() if v["on_bound"]]
    assert on_bound == ["hole_count"]  # 2 holes = lowest level the CAD model allows
    assert doe_problems(BracketParams().to_dict()) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"fillet_radius": 7.0, "base_thickness": 6.0, "web_thickness": 3.0}, "fillet_vs_wall"),
        ({"fillet_radius": 0.5}, "fillet_vs_wall"),
        ({"rib_count": 6, "rib_thickness": 5.0, "base_width": 80.0}, "rib_gap"),
        ({"base_length": 40.0, "hole_diameter": 12.0, "fillet_radius": 2.0}, "rib_foot"),
        ({"flange_width": 5.0}, "lip_size"),
        ({"rib_count": 7}, "cad"),
    ],
)
def test_constraint_violations_are_named(change, reason) -> None:
    p = BracketParams().to_dict()
    assert doe_problems(p) == []  # the default bracket is a valid DOE point
    p.update(change)
    assert any(prob.startswith(reason) for prob in doe_problems(p))


# ---------------------------------------------------------------- campaign


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    return pipeline.open_workspace()


def test_resume_skips_finished_points(ws) -> None:
    tasks = [Task("train", i, {"rib_count": 0}) for i in range(4)]
    ws.registry.register("doe_point", "train-000", {"status": "ok"})
    ws.registry.register("doe_point", "train-001", {"status": "failed"})
    ws.registry.register("doe_point", "train-002", {"status": "running"})
    assert [t.index for t in pending_tasks(tasks)] == [2, 3]
    assert [t.index for t in pending_tasks(tasks, retry_failed=True)] == [1, 2, 3]


def _fake_design(params, name=None, ws=None):
    return {"design_id": "design-f", "mass_kg": 0.5}


def test_failures_are_recorded_with_stage(ws, monkeypatch) -> None:
    def cad_fails(params, name=None, ws=None):
        raise ValueError("degenerate solid")

    monkeypatch.setattr(pipeline, "build_design", cad_fails)
    rec = run_point(Task("train", 0, {}), ws=ws)
    assert (rec["status"], rec["failure_stage"]) == ("failed", "cad")
    assert "degenerate solid" in rec["failure_reason"] and rec["time_s"]["total"] >= 0

    monkeypatch.setattr(pipeline, "build_design", _fake_design)
    monkeypatch.setattr(
        pipeline,
        "mesh_design",
        lambda *a, **k: {"mesh_id": "mesh-f", "passed": False, "problems": ["min gamma 0.005"]},
    )
    rec = run_point(Task("train", 1, {}), ws=ws)
    assert rec["failure_stage"] == "mesh_quality" and "gamma" in rec["failure_reason"]

    monkeypatch.setattr(
        pipeline, "mesh_design", lambda *a, **k: {"mesh_id": "mesh-f", "passed": True}
    )

    def timeout(*a, **k):
        raise pipeline.StageFailedError("ccx exceeded timeout_s=5 s on mesh-f")

    monkeypatch.setattr(pipeline, "run_modal", timeout)
    rec = run_point(Task("train", 2, {}), ws=ws)
    assert rec["failure_stage"] == "timeout"

    def ccx_fails(*a, **k):
        raise pipeline.StageFailedError("ccx failed on mesh-f: nonpositive jacobian")

    monkeypatch.setattr(pipeline, "run_modal", ccx_fails)
    assert run_point(Task("train", 3, {}), ws=ws)["failure_stage"] == "ccx"

    monkeypatch.setattr(
        pipeline,
        "run_modal",
        lambda *a, **k: {"run_id": "modal-f", "frequencies_hz": [300.0], "cached": False},
    )
    rec = run_point(Task("train", 4, {}), ws=ws)
    assert rec["status"] == "ok" and rec["run_id"] == "modal-f" and rec["f1_hz"] == 300.0
    stored = {r["id"]: r["failure_stage"] for r in ws.registry.list("doe_point")}
    assert stored == {
        "train-000": "cad",
        "train-001": "mesh_quality",
        "train-002": "timeout",
        "train-003": "ccx",
        "train-004": None,
    }
    assert pending_tasks([Task("train", i, {}) for i in range(6)])[0].index == 5


def test_format_seconds() -> None:
    assert campaign._fmt_s(65) == "1m05s" and campaign._fmt_s(3725) == "1h02m"


def test_disk_usage_counts_hard_links_once(tmp_path) -> None:
    import os

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "deck").write_bytes(b"x" * 1000)
    os.link(tmp_path / "a" / "deck", tmp_path / "b" / "deck")
    (tmp_path / "b" / "own").write_bytes(b"y" * 10)
    sizes = campaign.disk_usage([tmp_path / "a", tmp_path / "b", tmp_path / "missing"])
    assert list(sizes.values()) == [1000, 10, 0]
