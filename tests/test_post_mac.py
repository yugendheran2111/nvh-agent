"""Tests for MAC, mode tracking, nearest-node mapping and the sensor grid."""

import numpy as np
import pytest

from nvh_agent.cad.params import BracketParams, hole_centers
from nvh_agent.cad.variants import DEMO_VARIANTS
from nvh_agent.post.mac import (
    GOOD_MAC,
    mac_matrix,
    nearest_node_shapes,
    plot_mac_heatmap,
    sensor_grid,
    track_modes,
)

RNG = np.random.default_rng(0)


def _orthonormal_modes(m: int, n_points: int) -> np.ndarray:
    """m mutually orthogonal synthetic mode shapes of shape [m, n_points, 3]."""
    q, _ = np.linalg.qr(RNG.normal(size=(3 * n_points, m)))
    return q.T.reshape(m, n_points, 3)


def test_mac_of_mode_with_itself_is_one() -> None:
    phi = RNG.normal(size=(5, 40, 3))
    assert np.allclose(np.diag(mac_matrix(phi, phi)), 1.0)


def test_mac_of_orthogonal_modes_is_zero() -> None:
    phi = _orthonormal_modes(4, 30)
    mac = mac_matrix(phi, phi)
    assert np.allclose(mac, np.eye(4), atol=1e-12)


def test_mac_invariant_to_scaling_and_sign() -> None:
    a = RNG.normal(size=(3, 20, 3))
    b = RNG.normal(size=(4, 20, 3))
    scale = np.array([-2.5, 1e-3, 7.0])[:, None, None]
    assert np.allclose(mac_matrix(a * scale, b), mac_matrix(a, b))
    assert np.allclose(mac_matrix(a, -b), mac_matrix(a, b))
    assert np.all((mac_matrix(a, b) >= 0) & (mac_matrix(a, b) <= 1 + 1e-12))


def test_mac_rejects_different_dof_counts() -> None:
    with pytest.raises(ValueError, match="DOF count"):
        mac_matrix(np.ones((2, 10, 3)), np.ones((2, 11, 3)))


def test_mac_of_zero_mode_is_zero_not_nan() -> None:
    a = np.zeros((1, 5, 3))
    assert mac_matrix(a, np.ones((1, 5, 3)))[0, 0] == 0.0


def test_tracking_detects_swapped_pair() -> None:
    phi = _orthonormal_modes(4, 25)
    variant = phi[[0, 2, 1, 3]] * np.array([1.0, -3.0, 0.5, 2.0])[:, None, None]
    mac = mac_matrix(phi, variant)
    pairs = track_modes(mac, [100, 200, 300, 400], [110, 205, 290, 420])
    assert [(p.baseline_mode, p.variant_mode) for p in pairs] == [(1, 1), (2, 3), (3, 2), (4, 4)]
    assert [p.switched for p in pairs] == [False, True, True, False]
    assert all(p.good and p.mac == pytest.approx(1.0) for p in pairs)
    assert pairs[1].shift_pct == pytest.approx(100 * (290 - 200) / 200)


def test_tracking_flags_poor_match_without_switch() -> None:
    phi = _orthonormal_modes(3, 25)
    variant = phi.copy()
    variant[2] = 0.5 * phi[2] + 0.9 * _orthonormal_modes(4, 25)[3]  # MAC well below 0.7
    pairs = track_modes(mac_matrix(phi, variant), [1, 2, 3], [1, 2, 3])
    assert [p.good for p in pairs] == [True, True, False]
    assert pairs[2].mac < GOOD_MAC
    assert not any(p.switched for p in pairs)


def test_nearest_node_mapping_same_mesh_gives_mac_one() -> None:
    coords = RNG.uniform(0, 50, size=(200, 3))
    shapes = RNG.normal(size=(3, 200, 3))
    perm = RNG.permutation(200)
    mapped, dist = nearest_node_shapes(coords[perm], shapes[:, perm], coords)
    assert np.allclose(dist, 0.0)
    assert np.allclose(np.diag(mac_matrix(shapes, mapped)), 1.0)


def test_sensor_grid_is_consistent_across_variants() -> None:
    grids = {n: sensor_grid(p.to_dict()) for n, p in DEMO_VARIANTS.items()}
    ref = grids["default"]
    assert len(ref.points) == 96
    assert (ref.surface == "base").sum() == 48
    for g in grids.values():
        assert np.array_equal(g.uv, ref.uv)
        assert np.array_equal(g.surface, ref.surface)


@pytest.mark.parametrize("name", list(DEMO_VARIANTS))
def test_sensor_grid_avoids_holes_lip_and_fillet(name: str) -> None:
    p: BracketParams = DEMO_VARIANTS[name]
    g = sensor_grid(p.to_dict())
    tb, tw = p.base_thickness, p.web_thickness
    base = g.points[g.surface == "base"]
    web = g.points[g.surface == "web"]
    assert np.allclose(base[:, 2], tb / 2) and np.allclose(web[:, 0], tw / 2)
    assert base[:, 0].min() > tw + p.fillet_radius and web[:, 2].min() > tb + p.fillet_radius
    top = p.web_height - (tw if p.flange_width > 0 else 0.0)
    assert web[:, 2].max() < top
    for cx, cy in hole_centers(p):
        d = np.hypot(base[:, 0] - cx, base[:, 1] - cy)
        assert d.min() > p.hole_diameter  # at least one radius clear of the hole edge


def test_heatmap_writes_png(tmp_path) -> None:
    phi = _orthonormal_modes(3, 10)
    mac = mac_matrix(phi, phi[[1, 0, 2]])
    pairs = track_modes(mac, [1, 2, 3], [1, 2, 3])
    out = plot_mac_heatmap(mac, tmp_path / "m.png", ["a", "b", "c"], ["d", "e", "f"], "t", pairs)
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.freecad
@pytest.mark.parametrize("name", list(DEMO_VARIANTS))
def test_sensor_grid_points_inside_cad_solid(cad_variants, name: str) -> None:
    from nvh_agent.cad.freecad_env import import_freecad

    freecad, part = import_freecad()
    shape = part.read(str(cad_variants[name]["step"]))
    pts = sensor_grid(DEMO_VARIANTS[name].to_dict()).points
    inside = [shape.isInside(freecad.Vector(*map(float, q)), 1e-6, False) for q in pts]
    assert all(inside), f"{inside.count(False)} points outside the {name} solid"


@pytest.mark.gmsh
@pytest.mark.parametrize("name", list(DEMO_VARIANTS))
def test_sensor_grid_points_inside_mesh(demo_meshes, name: str) -> None:
    from nvh_agent.mesh.ccx_reader import DeckMesh
    from nvh_agent.post.mac import sample_shapes
    from nvh_agent.post.run_data import RunModes

    mesh = demo_meshes[name]
    deck = DeckMesh(mesh.node_ids, mesh.coords, mesh.element_ids, mesh.connectivity, "C3D10")
    # linear field u = x: quadratic interpolation must reproduce it exactly
    shapes = np.zeros((1, len(mesh.node_ids), 3))
    shapes[0, :, 0] = mesh.coords[:, 0]
    modes = RunModes(result=None, mesh=deck, shapes=shapes, frequencies=np.ones(1))
    pts = sensor_grid(DEMO_VARIANTS[name].to_dict()).points
    sampled, valid = sample_shapes(modes, pts)
    assert valid.all()
    # exact up to the float32 storage of the VTK probe (~6e-5 mm at 80 mm)
    assert np.allclose(sampled[0, :, 0], pts[:, 0], atol=1e-3)
