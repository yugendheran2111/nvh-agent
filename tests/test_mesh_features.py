"""Tests for geometric cylinder matching and tag-file parsing (pure numpy)."""

import json

import numpy as np
import pytest

from nvh_agent.mesh.features import Cylinder, load_feature_tags, match_surfaces


def _ring(cx: float, cy: float, r: float, z0: float = 0.0, z1: float = 4.0) -> np.ndarray:
    """Points on a vertical cylinder wall."""
    th, z = np.meshgrid(np.linspace(0, 2 * np.pi, 9), np.linspace(z0, z1, 3))
    return np.column_stack([cx + r * np.cos(th).ravel(), cy + r * np.sin(th).ravel(), z.ravel()])


HOLE0 = Cylinder((10.0, 20.0, 0.0), (0.0, 0.0, 1.0), 4.25, "hole", 0)
HOLE1 = Cylinder((10.0, 60.0, 0.0), (0.0, 0.0, 1.0), 4.25, "hole", 1)


def test_distance_to_axis() -> None:
    d = HOLE0.distance_to_axis(np.array([[10.0, 20.0, 5.0], [13.0, 24.0, -2.0]]))
    assert d == pytest.approx([0.0, 5.0])


def test_matching_by_geometry_not_by_id() -> None:
    samples = {
        7: _ring(10.0, 60.0, 4.25),  # hole 1
        3: _ring(10.0, 20.0, 4.25),  # hole 0
        5: _ring(10.0, 20.0, 5.0),  # same axis, wrong radius
        9: np.array([[0.0, 0.0, 4.0], [80.0, 0.0, 4.0], [0.0, 80.0, 4.0]]),  # plane
    }
    assert match_surfaces(samples, (HOLE0, HOLE1)) == {0: [3], 1: [7]}


def test_small_offset_beyond_tolerance_is_rejected() -> None:
    assert not HOLE0.contains(_ring(10.01, 20.0, 4.25))
    assert HOLE0.contains(_ring(10.0, 20.0, 4.2500001))


def _tag_file(tmp_path, holes: list[dict], fillets: list[dict] | None = None):
    path = tmp_path / "part.tags.json"
    data = {"bolt_holes": holes, "params": {"fillet_radius": 4.0}}
    if fillets is not None:
        data["fillets"] = fillets
    path.write_text(json.dumps(data))
    return path


def test_load_tags_schema2(tmp_path) -> None:
    holes = [
        {"hole_index": 1, "center": [1, 2], "radius": 3, "axis": [0, 0, 1],
         "axis_origin": [1, 2, 0.5]},
        {"hole_index": 0, "center": [5, 6], "radius": 3, "axis": [0, 0, 1],
         "axis_origin": [5, 6, 0.5]},
    ]  # fmt: skip
    fillets = [{"axis_origin": [8, 0, 8], "axis": [0, 1, 0], "radius": 4}]
    tags = load_feature_tags(_tag_file(tmp_path, holes, fillets))
    assert [h.index for h in tags.holes] == [0, 1]
    assert tags.holes[0].origin == (5, 6, 0.5)
    assert tags.hole_face_count == 2
    assert tags.fillets[0].radius == 4.0


def test_load_tags_schema1_backfills_axis_origin(tmp_path) -> None:
    holes = [{"hole_index": 0, "center": [5, 6], "radius": 3, "axis": [0, 0, 1]}]
    tags = load_feature_tags(_tag_file(tmp_path, holes))
    assert tags.holes[0].origin == (5, 6, 0.0)
    assert tags.fillets == ()


def test_tag_file_without_holes_raises(tmp_path) -> None:
    with pytest.raises(ValueError, match="no bolt_holes"):
        load_feature_tags(_tag_file(tmp_path, []))
