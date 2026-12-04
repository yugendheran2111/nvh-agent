"""Gmsh meshing tests on the demo variants (need FreeCAD and Gmsh)."""

import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh", reason="Gmsh not available")

from nvh_agent.cad.variants import DEMO_VARIANTS  # noqa: E402
from nvh_agent.mesh.features import load_feature_tags  # noqa: E402
from nvh_agent.mesh.mesher import (  # noqa: E402
    GMSH_TET10,
    HoleMatchError,
    mesh_convergence,
    mesh_step,
)
from nvh_agent.mesh.quality import MeshQualityError, QualityLimits, quality_problems  # noqa: E402
from nvh_agent.mesh.tet10 import gmsh_to_ccx_permutation  # noqa: E402

pytestmark = [pytest.mark.gmsh, pytest.mark.freecad]

VARIANTS = sorted(DEMO_VARIANTS)


def test_installed_gmsh_tet10_order_needs_last_two_midside_nodes_swapped() -> None:
    gmsh.initialize(["-noenv"], readConfigFiles=False, interruptible=False)
    try:
        local = gmsh.model.mesh.getElementProperties(GMSH_TET10)[4]
    finally:
        gmsh.finalize()
    assert gmsh_to_ccx_permutation(np.reshape(local, (-1, 3))).tolist() == [
        0, 1, 2, 3, 4, 5, 6, 7, 9, 8,
    ]  # fmt: skip


@pytest.mark.parametrize("name", VARIANTS)
def test_matched_hole_surfaces_equal_tag_count(name, demo_meshes, cad_variants) -> None:
    tags = load_feature_tags(cad_variants[name]["tags"])
    mesh = demo_meshes[name]
    assert sum(len(s) for s in mesh.hole_surfaces.values()) == tags.hole_face_count
    assert sorted(mesh.hole_surfaces) == list(range(DEMO_VARIANTS[name].hole_count))


@pytest.mark.parametrize("name", VARIANTS)
def test_fixed_node_sets_nonempty_and_on_hole_walls(name, demo_meshes, cad_variants) -> None:
    mesh = demo_meshes[name]
    tags = load_feature_tags(cad_variants[name]["tags"])
    assert len(mesh.fixed_node_ids) > 0
    for hole in tags.holes:
        ids = mesh.hole_node_sets[hole.index]
        assert len(ids) > 0
        xyz = mesh.coords[np.searchsorted(mesh.node_ids, ids)]
        assert np.allclose(hole.distance_to_axis(xyz), hole.radius, atol=1e-6)


@pytest.mark.parametrize("name", VARIANTS)
def test_default_quality_within_limits(name, demo_meshes) -> None:
    q = demo_meshes[name].quality
    assert quality_problems(q) == []
    assert q.min_scaled_jacobian > 0.3
    assert q.min_gamma > 0.1


@pytest.mark.parametrize("name", VARIANTS)
def test_curved_mesh_volume_matches_cad(name, demo_meshes, cad_variants) -> None:
    """Integrating C3D10 in CalculiX node order reproduces the CAD volume."""
    vol = demo_meshes[name].quality.mesh_volume
    assert vol == pytest.approx(cad_variants[name]["volume"], rel=1e-5)


def test_all_elements_are_c3d10_positively_oriented(demo_meshes) -> None:
    mesh = demo_meshes["default"]
    assert mesh.element_type == "C3D10"
    assert mesh.connectivity.shape[1] == 10
    assert mesh.source["elements_flipped"] == 0


def test_finer_element_size_gives_more_elements(cad_variants) -> None:
    v = cad_variants["no_ribs_no_lip"]
    rows = mesh_convergence(v["step"], v["tags"], [6.0, 4.0, 3.0])
    counts = [r["n_elements"] for r in rows]
    assert counts[0] < counts[1] < counts[2]
    assert all(r["usable"] for r in rows)


def test_refinement_adds_elements(cad_variants) -> None:
    v = cad_variants["default"]
    coarse = mesh_step(v["step"], v["tags"], 4.0, refinement=None)
    refined = mesh_step(v["step"], v["tags"], 4.0, refinement=0.5)
    assert refined.quality.n_elements > coarse.quality.n_elements


def _rewrite_tags(src, dst, mutate) -> None:
    data = json.loads(src.read_text())
    mutate(data)
    dst.write_text(json.dumps(data))


def test_extra_hole_in_tags_fails_clearly(cad_variants, tmp_path) -> None:
    v = cad_variants["default"]
    bad = tmp_path / "bad.tags.json"

    def add_hole(d: dict) -> None:
        extra = dict(d["bolt_holes"][0], hole_index=2, axis_origin=[40.0, 40.0, 0.0])
        d["bolt_holes"].append(extra)

    _rewrite_tags(v["tags"], bad, add_hole)
    with pytest.raises(
        HoleMatchError, match=r"matched 2 .* lists 3 .*holes without a match: \[2\]"
    ):
        mesh_step(v["step"], bad, 3.0)


def test_wrong_hole_radius_fails_clearly(cad_variants, tmp_path) -> None:
    v = cad_variants["default"]
    bad = tmp_path / "bad.tags.json"

    def shrink(d: dict) -> None:
        for h in d["bolt_holes"]:
            h["radius"] = 3.0

    _rewrite_tags(v["tags"], bad, shrink)
    with pytest.raises(HoleMatchError, match="matched 0 bolt-hole surfaces"):
        mesh_step(v["step"], bad, 3.0)


def test_unusable_mesh_raises_with_suggestion(cad_variants) -> None:
    v = cad_variants["default"]
    with pytest.raises(MeshQualityError, match="Suggestion: increase element_size") as exc:
        mesh_step(v["step"], v["tags"], 6.0, limits=QualityLimits(max_elements=100))
    assert exc.value.report.n_elements > 100


@pytest.mark.parametrize(
    ("kwargs", "msg"),
    [
        ({"element_size": 0.0}, "element_size"),
        ({"element_size": 3.0, "order": 3}, "order"),
        ({"element_size": 3.0, "refinement": 0.0}, "refinement"),
    ],
)
def test_invalid_arguments_raise(cad_variants, kwargs, msg) -> None:
    v = cad_variants["default"]
    with pytest.raises(ValueError, match=msg):
        mesh_step(v["step"], v["tags"], **kwargs)
