"""Tests for bracket parameter validation (no FreeCAD needed)."""

from dataclasses import replace

import pytest

from nvh_agent.cad.params import (
    PARAM_RANGES,
    BracketParams,
    hole_centers,
    rib_legs,
    rib_y_positions,
)


def test_defaults_are_valid() -> None:
    BracketParams()


@pytest.mark.parametrize("name", sorted(PARAM_RANGES))
def test_below_range_raises(name: str) -> None:
    lo, _ = PARAM_RANGES[name]
    with pytest.raises(ValueError, match=name):
        BracketParams(**{name: lo - 1})


@pytest.mark.parametrize("name", sorted(PARAM_RANGES))
def test_above_range_raises(name: str) -> None:
    _, hi = PARAM_RANGES[name]
    with pytest.raises(ValueError, match=name):
        BracketParams(**{name: hi + 1})


@pytest.mark.parametrize("name", ["rib_count", "hole_count"])
def test_integer_params_reject_fractions(name: str) -> None:
    with pytest.raises(ValueError, match="integer"):
        BracketParams(**{name: 2.5})


@pytest.mark.parametrize("value", ["5", None, True])
def test_non_numeric_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="must be a number"):
        BracketParams(wall_thickness=value)  # type: ignore[arg-type]


def test_holes_that_do_not_fit_raise() -> None:
    with pytest.raises(ValueError, match="do not fit"):
        BracketParams(base_width=40.0, hole_count=4, hole_diameter=8.5)


def test_lip_thinner_than_wall_raises() -> None:
    with pytest.raises(ValueError, match="flange_width"):
        BracketParams(flange_width=3.0, wall_thickness=4.0)


def test_excessive_fillet_raises() -> None:
    with pytest.raises(ValueError, match="fillet_radius"):
        BracketParams(base_length=40.0, fillet_radius=20.0, hole_diameter=8.5)


def test_layout_holes_and_ribs_do_not_overlap() -> None:
    p = BracketParams(rib_count=6, rib_height_ratio=0.95, hole_count=4)
    rib_end_x = p.wall_thickness + rib_legs(p)[0]
    for x, _ in hole_centers(p):
        assert x - p.hole_diameter / 2 > rib_end_x
    ys = rib_y_positions(p)
    assert all(0 < y < p.base_width - p.rib_thickness for y in ys)


def test_params_are_immutable() -> None:
    p = BracketParams()
    with pytest.raises(AttributeError):
        p.wall_thickness = 5.0  # type: ignore[misc]
    assert replace(p, wall_thickness=5.0).wall_thickness == 5.0
