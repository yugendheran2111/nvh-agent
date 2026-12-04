"""Tests for member assignment, rigid fit and mode classification (synthetic)."""

import numpy as np
import pytest

from nvh_agent.cad.params import BracketParams
from nvh_agent.post.modes import bracket_members, classify_modes, rigid_fit

P = BracketParams()  # default bracket, no FreeCAD needed
DESIGN = P.to_dict()


def _bracket_cloud(step: float = 2.0) -> np.ndarray:
    """Points filling base, web and lip boxes of the default bracket (no ribs)."""
    t = P.base_thickness  # = web_thickness for the default
    boxes = [
        ((0, P.base_length), (0, t)),  # base: x range, z range
        ((0, t), (t, P.web_height)),  # web
        ((t, P.flange_width), (P.web_height - t, P.web_height)),  # lip
    ]
    pts = []
    y = np.arange(0, P.base_width + 1e-9, step)
    for (x0, x1), (z0, z1) in boxes:
        x = np.linspace(x0, x1, max(2, round((x1 - x0) / step) + 1))
        z = np.linspace(z0, z1, max(2, round((z1 - z0) / step) + 1))
        pts.append(np.stack(np.meshgrid(x, y, z, indexing="ij"), -1).reshape(-1, 3))
    return np.unique(np.round(np.vstack(pts), 9), axis=0)


COORDS = _bracket_cloud()
W = np.ones(len(COORDS))


def test_members_partition_the_nodes() -> None:
    m = bracket_members(COORDS, DESIGN)
    total = sum(mask.astype(int) for mask in m.values())
    assert np.all(total == 1)
    assert m["lip"].any() and m["base"].any() and m["web"].any()
    assert np.all(COORDS[m["lip"], 2] >= P.web_height - P.web_thickness - 1e-9)


def test_members_without_lip_or_ribs_are_empty() -> None:
    design = {**DESIGN, "rib_count": 0, "flange_width": 0.0, "fillet_radius": 0.0}
    m = bracket_members(COORDS, design)
    assert not m["lip"].any() and not m["ribs"].any()


def test_rigid_fit_recovers_rigid_motion() -> None:
    rng = np.random.default_rng(1)
    pts = rng.uniform(-10, 10, size=(50, 3))
    a, theta = np.array([0.1, -0.2, 0.3]), np.array([0.01, 0.02, -0.03])
    c = pts.mean(axis=0)
    u = a + np.cross(theta, pts - c)
    fa, ft, rss = rigid_fit(pts, u, np.ones(len(pts)))
    assert np.allclose(fa, a) and np.allclose(ft, theta) and rss < 1e-20


def _labels(shapes: list[np.ndarray], eff: list[list[float]]) -> list:
    return classify_modes(
        COORDS,
        np.stack(shapes),
        np.arange(1, len(shapes) + 1) * 100.0,
        W,
        DESIGN,
        np.array(eff, dtype=float),
    )


def _base_bending() -> np.ndarray:
    """Base flange bends (z), web moves almost rigidly with the corner."""
    u = np.zeros_like(COORDS)
    x = COORDS[:, 0]
    u[:, 2] = np.where(COORDS[:, 2] <= P.base_thickness, np.sin(np.pi * x / P.base_length), 0)
    return u


def _twist_about_z() -> np.ndarray:
    """Web top rotates about z, growing with height; base at rest."""
    u = np.zeros_like(COORDS)
    h = np.clip((COORDS[:, 2] - P.base_thickness) / P.web_height, 0, None)
    yc = COORDS[:, 1] - P.base_width / 2
    u[:, 0] = -h * yc  # ends of the top move opposite in x
    return u


def test_classifies_global_families_by_effective_mass() -> None:
    labs = _labels(
        [_base_bending(), _base_bending(), _base_bending()],
        [[16, 0, 42], [0, 28, 0], [7, 0, 5]],
    )
    assert [lab.label for lab in labs] == ["fore_aft_1", "lateral_1", "fore_aft_2"]
    assert labs[0].flexing_member == "base"
    assert labs[2].cum_eff_mass_pct == pytest.approx((23.0, 28.0, 47.0))


def test_classifies_torsion_and_local_mode() -> None:
    labs = _labels([_twist_about_z(), _base_bending()], [[0, 0.9, 0], [0.5, 0, 0.5]])
    assert labs[0].family == "torsion_z"
    assert labs[1].family == "local_base"
    assert labs[1].label == "local_base_1"
    assert set(labs[0].member_share) == {"base", "web", "lip"}  # no ribs in the cloud
    assert sum(labs[0].member_share.values()) == pytest.approx(1.0, abs=1e-3)


def test_label_dict_is_json_ready() -> None:
    import json

    lab = _labels([_base_bending()], [[16, 0, 42]])[0]
    data = json.loads(json.dumps(lab.to_dict()))
    assert data["label"] == "fore_aft_1" and data["mode"] == 1
