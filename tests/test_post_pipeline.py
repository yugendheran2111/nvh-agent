"""End to end: coarse default bracket -> ccx -> labels in result.json -> report."""

import json

import numpy as np
import pytest

pytest.importorskip("gmsh", reason="Gmsh not available")

from nvh_agent.mesh.ccx_deck import write_ccx_deck
from nvh_agent.mesh.mesher import mesh_step
from nvh_agent.solver.ccx import CcxError, find_ccx
from nvh_agent.solver.modal import RESULT_JSON, run_modal

try:
    find_ccx()
    HAVE_CCX = True
except CcxError:
    HAVE_CCX = False

pytestmark = [
    pytest.mark.solver,
    pytest.mark.gmsh,
    pytest.mark.ccx,
    pytest.mark.freecad,
    pytest.mark.skipif(not HAVE_CCX, reason="ccx not available"),
]


@pytest.fixture(scope="module")
def coarse_run(cad_variants, tmp_path_factory):
    """Default bracket at 6 mm, 6 modes."""
    v = cad_variants["default"]
    mesh = mesh_step(v["step"], v["tags"], 6.0)
    out = tmp_path_factory.mktemp("post run")
    deck = write_ccx_deck(mesh, out / "decks" / "default_6mm.inp")
    return run_modal(deck, 6, runs_root=out / "runs")


def test_label_run_stores_labels_in_result_json(coarse_run) -> None:
    from nvh_agent.post.modes import label_run
    from nvh_agent.post.run_data import load_run

    labels = label_run(coarse_run)
    stored = json.loads((coarse_run.run_dir / RESULT_JSON).read_text())["mode_labels"]
    assert [d["label"] for d in stored] == [lab.label for lab in labels]
    assert load_run(coarse_run.run_dir).mode_labels == stored
    assert coarse_run.mode_labels == stored
    # measured on the 3 mm mesh: fore-aft, lateral, fore-aft, torsion (same shapes at 6 mm)
    assert [lab.family for lab in labels[:4]] == ["fore_aft", "lateral", "fore_aft", "torsion_z"]
    cum = np.array([lab.cum_eff_mass_pct for lab in labels])
    assert np.all(np.diff(cum, axis=0) >= -1e-12) and np.all(cum < 100)


def test_report_of_run_against_itself(coarse_run, tmp_path) -> None:
    from nvh_agent.post.report import make_report

    summary = make_report(
        coarse_run.run_dir,
        coarse_run.run_dir,
        ("a", "b"),
        {"f1_min_hz": 100, "mass_increase_max_pct": 0},
        tmp_path / "rep",
        n_modes=3,
        gif_mode=None,
    )
    assert np.allclose(summary["mac_diagonal"], 1.0)
    assert not any(p["switched"] for p in summary["pairs"])
    assert summary["evaluation"]["passed"] is True
    html = (tmp_path / "rep" / "report.html").read_text(encoding="utf-8")
    assert html.count("data:image/png;base64") == 2 + 2 * 3
