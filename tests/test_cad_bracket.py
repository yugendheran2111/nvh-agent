"""Geometry tests for the FreeCAD bracket (skipped without FreeCAD)."""

import json
import math
from dataclasses import replace

import pytest

pytest.importorskip("nvh_agent.cad.bracket", reason="FreeCAD not available")

from nvh_agent.cad.bracket import (
    build_bracket,
    compute_mass_properties,
    export_step,
    find_bolt_hole_faces,
    write_face_tags,
)
from nvh_agent.cad.params import BracketParams
from nvh_agent.cad.preview import render_preview
from nvh_agent.units import STEEL

pytestmark = pytest.mark.freecad

DEFAULT = BracketParams()

SMALL = BracketParams(
    base_length=30.0, base_width=20.0, web_height=30.0, base_thickness=1.0, web_thickness=1.0,
    rib_count=0, rib_thickness=1.0, rib_height_ratio=0.1, flange_width=0.0,
    hole_diameter=3.0, hole_count=2, fillet_radius=0.0,
)  # fmt: skip
LARGE = BracketParams(
    base_length=300.0, base_width=300.0, web_height=300.0, base_thickness=15.0, web_thickness=15.0,
    rib_count=6, rib_thickness=15.0, rib_height_ratio=0.95, flange_width=100.0,
    hole_diameter=25.0, hole_count=4, fillet_radius=20.0,
)  # fmt: skip

CASES = {
    "default": DEFAULT,
    "small_extreme": SMALL,
    "large_extreme": LARGE,
    "no_ribs": replace(DEFAULT, rib_count=0),
    "max_ribs": replace(DEFAULT, rib_count=6, rib_thickness=3.0),
    "short_ribs": replace(DEFAULT, rib_height_ratio=0.1),
    "long_ribs": replace(DEFAULT, rib_height_ratio=0.95),
    "no_lip": replace(DEFAULT, flange_width=0.0),
    "no_fillet": replace(DEFAULT, fillet_radius=0.0),
    "four_holes": replace(DEFAULT, hole_count=4),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_valid_single_solid(name: str) -> None:
    shape = build_bracket(CASES[name])
    assert shape.ShapeType == "Solid"
    assert shape.isValid()
    assert shape.Volume > 0


@pytest.mark.parametrize("name", ["base_thickness", "web_thickness"])
def test_mass_increases_with_each_thickness(name: str) -> None:
    masses = [
        compute_mass_properties(build_bracket(replace(DEFAULT, **{name: t})), STEEL.density).mass
        for t in (2.0, 4.0, 6.0)
    ]
    assert masses[0] < masses[1] < masses[2]


def test_unequal_thicknesses_give_the_analytic_volume() -> None:
    """No ribs / fillet: base L x tb, web tw x (h - tb), lip (f - tw) x tw, minus holes."""
    p = replace(DEFAULT, base_thickness=6.0, web_thickness=3.0, rib_count=0, fillet_radius=0.0)
    section = (
        p.base_length * p.base_thickness
        + p.web_thickness * (p.web_height - p.base_thickness)
        + (p.flange_width - p.web_thickness) * p.web_thickness
    )
    holes = p.hole_count * math.pi * (p.hole_diameter / 2) ** 2 * p.base_thickness
    vol = build_bracket(p).Volume
    assert vol == pytest.approx(section * p.base_width - holes, rel=1e-9)


def test_mass_is_volume_times_density() -> None:
    mp = compute_mass_properties(build_bracket(DEFAULT), STEEL.density)
    assert mp.mass == pytest.approx(mp.volume * STEEL.density)


def test_cog_inside_bounding_box() -> None:
    shape = build_bracket(DEFAULT)
    cog = compute_mass_properties(shape, STEEL.density).center_of_gravity
    bb = shape.BoundBox
    assert bb.XMin < cog[0] < bb.XMax
    assert bb.YMin < cog[1] < bb.YMax
    assert bb.ZMin < cog[2] < bb.ZMax


def test_cog_centred_in_width_by_symmetry() -> None:
    cog = compute_mass_properties(build_bracket(DEFAULT), STEEL.density).center_of_gravity
    assert cog[1] == pytest.approx(DEFAULT.base_width / 2, abs=1e-6)


def test_non_positive_density_raises() -> None:
    with pytest.raises(ValueError, match="density"):
        compute_mass_properties(build_bracket(DEFAULT), 0.0)


@pytest.mark.parametrize("hole_count", [2, 3, 4])
def test_every_hole_is_tagged(hole_count: int) -> None:
    p = replace(DEFAULT, hole_count=hole_count)
    tags = find_bolt_hole_faces(build_bracket(p), p)
    assert {t.hole_index for t in tags} == set(range(hole_count))
    assert all(t.face_name.startswith("Face") for t in tags)
    assert all(t.radius == pytest.approx(p.hole_diameter / 2) for t in tags)


def test_step_and_tag_json_written(tmp_path) -> None:
    shape = build_bracket(DEFAULT)
    step = export_step(shape, tmp_path / "bracket.step")
    assert step.stat().st_size > 0
    tag_file = write_face_tags(find_bolt_hole_faces(shape, DEFAULT), DEFAULT, step)
    data = json.loads(tag_file.read_text())
    assert tag_file.name == "bracket.tags.json"
    assert data["params"] == DEFAULT.to_dict()
    assert len({h["hole_index"] for h in data["bolt_holes"]}) == DEFAULT.hole_count


def test_step_roundtrip_preserves_volume(tmp_path) -> None:
    import Part

    shape = build_bracket(DEFAULT)
    step = export_step(shape, tmp_path / "bracket.step")
    reread = Part.read(str(step))
    assert reread.Volume == pytest.approx(shape.Volume, rel=1e-6)


def test_preview_png_written(tmp_path) -> None:
    png = render_preview(build_bracket(DEFAULT), tmp_path / "bracket.png")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
