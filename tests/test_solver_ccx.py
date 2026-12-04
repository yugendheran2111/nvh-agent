"""CalculiX runner tests, including the static deck check of a real mesh."""

import pytest

from nvh_agent.mesh.ccx_deck import write_ccx_deck, write_static_check_deck
from nvh_agent.solver.ccx import CcxError, find_ccx, read_node_print, run_ccx


def _have_ccx() -> bool:
    try:
        find_ccx()
    except CcxError:
        return False
    return True


requires_ccx = pytest.mark.skipif(not _have_ccx(), reason="ccx not available")


def test_job_name_with_space_is_rejected(tmp_path) -> None:
    deck = tmp_path / "my deck.inp"
    deck.write_text("*HEADING\n")
    with pytest.raises(ValueError, match="whitespace"):
        run_ccx(deck)


def test_non_inp_is_rejected(tmp_path) -> None:
    with pytest.raises(ValueError, match=r"\.inp"):
        run_ccx(tmp_path / "deck.txt")


def test_missing_ccx_override_raises(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("NVH_CCX", str(tmp_path / "nope.exe"))
    with pytest.raises(CcxError, match="NVH_CCX"):
        find_ccx()


def test_read_node_print(tmp_path) -> None:
    dat = tmp_path / "job.dat"
    dat.write_text(
        "\n displacements (vx,vy,vz) for set LOAD_NODE and time  0.1E+01\n\n"
        "        19  2.557448E-02  3.803363E-03  8.099285E-03\n"
    )
    assert read_node_print(dat) == {19: (2.557448e-02, 3.803363e-03, 8.099285e-03)}


@requires_ccx
@pytest.mark.ccx
@pytest.mark.gmsh
@pytest.mark.freecad
def test_deck_check_runs_clean_in_path_with_spaces(demo_meshes, tmp_path, monkeypatch) -> None:
    """ccx reads the default deck: no errors, fixed bolt holes, +x load -> +x motion.

    The job directory contains spaces and the test process runs from another
    directory, which is where ccx's *INCLUDE resolution would break.
    """
    mesh = demo_meshes["default"]
    job_dir = tmp_path / "deck dir with space"
    deck = write_ccx_deck(mesh, job_dir / "default.inp")
    check = write_static_check_deck(mesh, deck, load=10.0)
    monkeypatch.chdir(tmp_path)
    run = run_ccx(check)
    assert run.ok, run.stdout[-2000:]
    assert run.errors == []
    assert "nonpositive jacobian" not in run.stdout.lower()
    ((ux, _, _),) = read_node_print(run.output(".dat")).values()
    assert 0.0 < ux < 1.0  # mm, small positive deflection along the load


@requires_ccx
@pytest.mark.ccx
@pytest.mark.gmsh
@pytest.mark.freecad
def test_deck_check_catches_gmsh_midside_order(demo_meshes, tmp_path) -> None:
    """Without the 9/10 mid-side swap ccx reports nonpositive Jacobians."""
    import copy

    mesh = copy.deepcopy(demo_meshes["default"])
    mesh.connectivity = mesh.connectivity[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]]
    deck = write_ccx_deck(mesh, tmp_path / "wrong.inp")
    run = run_ccx(write_static_check_deck(mesh, deck), check=False)
    assert not run.ok
    assert any("nonpositive jacobian" in e.lower() for e in run.errors)
