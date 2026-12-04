"""End-to-end modal runs with CalculiX: validation, mass consistency, cache.

Marked ``solver`` (and gmsh / ccx); skipped when the tools are missing.
"""

import json
import time

import numpy as np
import pytest

pytest.importorskip("gmsh", reason="Gmsh not available")

from nvh_agent.mesh.box import mesh_box
from nvh_agent.mesh.ccx_deck import meta_path, write_ccx_deck
from nvh_agent.mesh.mesher import mesh_step
from nvh_agent.solver.ccx import CcxError, find_ccx
from nvh_agent.solver.modal import MASS_TOLERANCE, SolverError, run_modal
from nvh_agent.solver.validation import (
    CantileverSpec,
    analytical_frequency,
    identify_mode,
    run_cantilever,
)

try:
    find_ccx()
    HAVE_CCX = True
except CcxError:
    HAVE_CCX = False

pytestmark = [
    pytest.mark.solver,
    pytest.mark.gmsh,
    pytest.mark.ccx,
    pytest.mark.skipif(not HAVE_CCX, reason="ccx not available"),
]

SPEC = CantileverSpec()  # 300 x 10 x 6 mm
FINEST = 2.0  # mm, finest size of the validation study


@pytest.fixture(scope="module")
def beam_deck(tmp_path_factory):
    """Coarse cantilever deck (6 mm) for fast run/cache tests."""
    mesh = mesh_box(SPEC.length, SPEC.width, SPEC.height, 6.0)
    return write_ccx_deck(mesh, tmp_path_factory.mktemp("beam") / "beam_6mm.inp")


@pytest.fixture(scope="module")
def validation(tmp_path_factory):
    """Cantilever solved on the finest validation mesh."""
    return run_cantilever(SPEC, FINEST, tmp_path_factory.mktemp("cantilever"))


@pytest.mark.parametrize("key", ["f1_z", "f1_y"])
def test_cantilever_f1_within_1pct_on_finest_mesh(validation, key) -> None:
    assert abs(validation["targets"][key]["rel_error"]) < 0.01


@pytest.mark.parametrize("key", ["f2_z", "f2_y"])
def test_cantilever_f2_within_1pct_on_finest_mesh(validation, key) -> None:
    assert abs(validation["targets"][key]["rel_error"]) < 0.01


def test_cantilever_targets_are_distinct_modes_identified_by_shape(validation) -> None:
    t = validation["targets"]
    indices = [t[k]["mode_index"] for k in ("f1_z", "f1_y", "f2_z", "f2_y")]
    assert len(set(indices)) == 4
    # weak direction (h = 6 mm, deflection along z) comes first
    assert t["f1_z"]["fe_hz"] < t["f1_y"]["fe_hz"]
    assert all(t[k]["dominance"] > 0.9 for k in t)


def test_analytical_reference_values() -> None:
    """Hand formula f1 = 1.875^2/(2 pi L^2) sqrt(E I / (rho A)) for both directions."""
    for direction, inertia in (("z", 10 * 6**3 / 12), ("y", 6 * 10**3 / 12)):
        by_hand = (
            1.8751040687**2 / (2 * np.pi * 300**2) * np.sqrt(210000 * inertia / (7.85e-9 * 60))
        )
        assert analytical_frequency(SPEC, direction, 1) == pytest.approx(by_hand, rel=1e-9)


def test_identify_mode_on_synthetic_shapes() -> None:
    x = np.linspace(0, SPEC.length, 61)
    yz = [(0, 0), (SPEC.width, 0), (0, SPEC.height), (SPEC.width, SPEC.height)]
    coords = np.array([(xi, y, z) for xi in x for y, z in yz])
    xi = coords[:, 0] / SPEC.length
    second = np.sin(2 * np.pi * xi) * xi  # one sign change -> order 2
    shape_y2 = np.column_stack([0 * xi, second, 0 * xi])
    m = identify_mode(coords, shape_y2, SPEC, 0, 1.0)
    assert (m.kind, m.direction, m.order) == ("bending", "y", 2)
    dy, dz = coords[:, 1] - SPEC.width / 2, coords[:, 2] - SPEC.height / 2
    twist = np.column_stack([0 * xi, -dz * xi, dy * xi])
    assert identify_mode(coords, twist, SPEC, 1, 2.0).kind == "torsion"


def test_bracket_mass_matches_cad_within_tolerance(cad_variants, tmp_path) -> None:
    v = cad_variants["default"]
    deck = write_ccx_deck(mesh_step(v["step"], v["tags"], 6.0), tmp_path / "default.inp")
    r = run_modal(deck, 6, runs_root=tmp_path / "runs")
    assert r.ok, r.problems
    assert r.mass_expected_t == pytest.approx(v["volume"] * 7.85e-9)
    assert abs(r.mass_rel_error) < MASS_TOLERANCE
    assert np.all(np.diff(r.frequencies) >= 0) and r.frequencies[0] > 0


def test_mass_check_catches_unit_mistake(beam_deck, tmp_path) -> None:
    """A deck whose mass is 1000x off (kg/mm^3 vs t/mm^3 style error) must fail."""
    deck = tmp_path / beam_deck.name
    deck.write_text(beam_deck.read_text().replace("7.85e-09", "7.85e-06"))
    meta = json.loads(meta_path(beam_deck).read_text())
    meta_path(deck).write_text(json.dumps({**meta, "design": {"tampered": True}}))
    r = run_modal(deck, 3, runs_root=tmp_path / "runs", check=False)
    assert r.status == "failed"
    assert any("check units" in p for p in r.problems)
    with pytest.raises(SolverError, match="CAD mass"):
        run_modal(deck, 3, runs_root=tmp_path / "runs2", use_cache=False)


def test_run_outputs_verified_and_saved(beam_deck, tmp_path) -> None:
    r = run_modal(beam_deck, 10, runs_root=tmp_path)
    assert r.ok and not r.cached
    assert r.run_dir == tmp_path / r.run_id
    for p in (r.dat_path, r.frd_path, r.sta_path, r.log_path, r.modes_path):
        assert p.is_file() and p.stat().st_size > 0
    node_ids, disp = r.load_modes()
    meta = json.loads(meta_path(beam_deck).read_text())
    assert disp.shape == (10, meta["n_nodes"], 3)
    assert len(node_ids) == meta["n_nodes"]
    assert len(r.participation) == 10 and len(r.effective_mass) == 10


def test_cache_hit_and_invalidation(beam_deck, tmp_path) -> None:
    first = run_modal(beam_deck, 10, runs_root=tmp_path)
    t0 = time.perf_counter()
    again = run_modal(beam_deck, 10, runs_root=tmp_path)
    assert again.cached and again.run_id == first.run_id
    assert again.frequencies == first.frequencies
    assert time.perf_counter() - t0 < 5.0
    first.modes_path.unlink()  # broken cache -> recomputed
    fresh = run_modal(beam_deck, 10, runs_root=tmp_path)
    assert not fresh.cached and fresh.ok
    assert fresh.frequencies == pytest.approx(first.frequencies, rel=1e-9)
    other = run_modal(beam_deck, 4, runs_root=tmp_path)  # different n_modes, new run id
    assert other.run_id != first.run_id and not other.cached


def test_drop_frd_keeps_a_usable_cached_run(beam_deck, tmp_path) -> None:
    r = run_modal(beam_deck, 6, runs_root=tmp_path, keep_frd=False)
    assert r.ok and not r.frd_path.exists() and r.modes_path.is_file()
    _node_ids, disp = r.load_modes()
    assert disp.dtype == np.float32 and disp.shape[0] == 6
    again = run_modal(beam_deck, 6, runs_root=tmp_path)
    assert again.cached and again.frequencies == r.frequencies
