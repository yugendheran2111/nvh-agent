"""Tests for mesh quality aggregation and diagnostics (pure numpy)."""

import numpy as np
import pytest

from nvh_agent.mesh.quality import (
    MeshQualityError,
    QualityLimits,
    quality_problems,
    suggest_fix,
    summarize_quality,
)

PARAMS = {"fillet_radius": 2.0, "hole_diameter": 8.5, "base_thickness": 4.0, "web_thickness": 4.0}


def _report(sj, gamma, limits=None):
    n = len(sj)
    return summarize_quality(
        np.asarray(sj), np.asarray(gamma), np.full(n, 2.0), np.ones(n), 3 * n, limits
    )


def test_summary_statistics() -> None:
    r = _report([1.0, 0.5, 0.2, 0.9], [0.8, 0.1, 0.6, 0.7])
    assert r.n_elements == 4
    assert r.n_nodes == 12
    assert r.min_scaled_jacobian == 0.2
    assert r.mean_scaled_jacobian == pytest.approx(0.65)
    assert r.pct_poor_scaled_jacobian == 25.0
    assert r.pct_poor_gamma == 25.0
    assert r.mesh_volume == 4.0


def test_good_mesh_has_no_problems() -> None:
    assert quality_problems(_report([0.9] * 100, [0.7] * 100)) == []


def test_inverted_element_is_reported() -> None:
    problems = quality_problems(_report([0.9] * 99 + [-0.1], [0.7] * 100))
    assert any("inverted" in p for p in problems)


def test_sliver_and_poor_fraction_are_reported() -> None:
    problems = quality_problems(_report([0.9] * 90 + [0.2] * 10, [0.7] * 99 + [0.001]))
    assert any("sliver" in p for p in problems)
    assert any("poor elements" in p for p in problems)


def test_too_many_elements_suggests_coarser_mesh() -> None:
    r = _report([0.9] * 10, [0.7] * 10, QualityLimits(max_elements=5))
    assert "exceed max_elements" in quality_problems(r)[0]
    assert "increase element_size" in suggest_fix(r, 3.0, 0.0, 0.0, PARAMS)


def test_small_fillet_suggestion() -> None:
    r = _report([0.9] * 9 + [-0.2], [0.7] * 10)
    msg = suggest_fix(r, 3.0, bad_near_fillet=1.0, bad_near_hole=0.0, params=PARAMS)
    assert "fillet_radius=2.0 mm is too small for element_size=3.0 mm" in msg


def test_hole_suggestion() -> None:
    r = _report([0.9] * 9 + [-0.2], [0.7] * 10)
    msg = suggest_fix(r, 3.0, bad_near_fillet=0.0, bad_near_hole=0.8, params=PARAMS)
    assert "hole_diameter" in msg and "reduce element_size" in msg


def test_error_message_contains_problems_and_suggestion() -> None:
    r = _report([0.9] * 9 + [-0.2], [0.7] * 10)
    err = MeshQualityError(r, quality_problems(r), "reduce element_size")
    assert "mesh is unusable" in str(err)
    assert "inverted" in str(err)
    assert "Suggestion: reduce element_size" in str(err)
