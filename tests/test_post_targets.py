"""Tests for target evaluation (pure, synthetic run results)."""

from pathlib import Path

import pytest

from nvh_agent.post.targets import evaluate_targets
from nvh_agent.solver.modal import RunResult


def _run(
    freqs: list[float],
    mass_t: float | None = 4.0e-4,
    run_id: str = "r",
    labels: list[dict] | None = None,
) -> RunResult:
    p = Path("x")
    return RunResult(
        run_id=run_id,
        status="ok",
        n_modes=len(freqs),
        frequencies=freqs,
        wall_time_s=1.0,
        run_dir=p,
        dat_path=p,
        frd_path=p,
        sta_path=p,
        log_path=p,
        modes_path=p,
        mass_ccx_t=mass_t,
        mass_expected_t=mass_t,
        mode_labels=labels or [],
    )


FREQS = [261.5, 479.5, 1297.3, 1574.4, 3472.9, 4323.9]


def test_frequency_exactly_on_min_limit_passes_with_zero_margin() -> None:
    c = evaluate_targets(_run(FREQS), {"f1_min_hz": 261.5}).criteria[0]
    assert c.status == "pass" and c.margin == 0.0 and c.margin_pct == 0.0


def test_frequency_below_min_fails_with_negative_margin() -> None:
    ev = evaluate_targets(_run(FREQS), {"f1_min_hz": 320})
    c = ev.criteria[0]
    assert not ev.passed and c.status == "fail"
    assert c.margin == pytest.approx(261.5 - 320)
    assert c.margin_pct == pytest.approx(100 * (261.5 - 320) / 320)


def test_max_limit_is_inclusive() -> None:
    ev = evaluate_targets(_run(FREQS), {"f2_max_hz": 479.5, "f3_max_hz": 1297.0})
    assert [c.status for c in ev.criteria] == ["pass", "fail"]


def test_mode_not_computed_is_error() -> None:
    c = evaluate_targets(_run(FREQS), {"f9_min_hz": 100}).criteria[0]
    assert c.status == "error" and c.value is None and "not computed" in c.message


def test_label_based_target_uses_mode_labels() -> None:
    labels = [{"mode": 4, "label": "torsion_z_1"}]
    ev = evaluate_targets(
        _run(FREQS, labels=labels),
        {"f_min_hz": [{"mode": "torsion_z_1", "hz": 1500}, {"mode": "missing_1", "hz": 1}]},
    )
    assert ev.criteria[0].status == "pass" and ev.criteria[0].value == 1574.4
    assert ev.criteria[1].status == "error"


def test_missing_baseline_gives_error_not_pass() -> None:
    ev = evaluate_targets(_run(FREQS), {"mass_increase_max_pct": 15})
    c = ev.criteria[0]
    assert c.status == "error" and "baseline" in c.message
    assert not ev.passed
    assert ev.baseline_run_id is None


def test_mass_increase_exactly_on_limit_passes() -> None:
    base = _run(FREQS, mass_t=4.0e-4, run_id="b")
    var = _run(FREQS, mass_t=4.6e-4, run_id="v")  # +15 %
    c = evaluate_targets(var, {"mass_increase_max_pct": 15}, baseline=base).criteria[0]
    assert c.value == pytest.approx(15.0)
    assert c.status == "pass"
    assert c.margin == pytest.approx(0.0, abs=1e-9)


def test_mass_increase_over_limit_fails() -> None:
    base, var = _run(FREQS, 4.0e-4, "b"), _run(FREQS, 6.0e-4, "v")
    ev = evaluate_targets(var, {"f1_min_hz": 250, "mass_increase_max_pct": 15}, baseline=base)
    assert [c.status for c in ev.criteria] == ["pass", "fail"]
    assert ev.criteria[1].value == pytest.approx(50.0)
    assert ev.to_dict()["baseline_run_id"] == "b" and ev.to_dict()["passed"] is False


def test_mass_max_kg_converts_tonnes() -> None:
    c = evaluate_targets(_run(FREQS, mass_t=4.0e-4), {"mass_max_kg": 0.4}).criteria[0]
    assert c.value == pytest.approx(0.4) and c.status == "pass"


def test_band_avoid_pass_and_margin_to_nearest_edge() -> None:
    c = evaluate_targets(_run(FREQS), {"band_avoid_hz": [1350, 1500], "up_to_mode": 6}).criteria[0]
    assert c.status == "pass"
    assert c.margin == pytest.approx(1350 - 1297.3)
    assert "mode 3" in c.message


def test_band_avoid_fails_inside_and_on_edge() -> None:
    inside = evaluate_targets(_run(FREQS), {"band_avoid_hz": [1200, 1400]}).criteria[0]
    assert inside.status == "fail" and inside.margin < 0 and "[3]" in inside.message
    edge = evaluate_targets(_run(FREQS), {"band_avoid_hz": [1297.3, 1400]}).criteria[0]
    assert edge.status == "fail" and edge.margin == 0.0


def test_band_up_to_mode_ignores_higher_modes() -> None:
    c = evaluate_targets(_run(FREQS), {"band_avoid_hz": [3000, 3500], "up_to_mode": 4}).criteria
    assert c[0].status == "pass"
    over = evaluate_targets(_run(FREQS), {"band_avoid_hz": [3000, 3500], "up_to_mode": 8})
    assert over.criteria[0].status == "error"


def test_unknown_and_malformed_targets_raise() -> None:
    with pytest.raises(ValueError, match="unknown target"):
        evaluate_targets(_run(FREQS), {"f1_minimum": 1})
    with pytest.raises(ValueError, match="lo < hi"):
        evaluate_targets(_run(FREQS), {"band_avoid_hz": [10, 5]})
    with pytest.raises(ValueError, match="up_to_mode"):
        evaluate_targets(_run(FREQS), {"up_to_mode": 3})
