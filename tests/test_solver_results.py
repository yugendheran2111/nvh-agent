"""Parser tests on a checked-in ccx result fixture (no ccx needed).

Fixture: tests/fixtures/ccx_cube - one C3D8 steel cube (10 mm), base nodes
1-4 fixed, 3 modes, *EL PRINT EMAS. Generated with ccx 2.24.
"""

from pathlib import Path

import numpy as np
import pytest

from nvh_agent.solver.results import (
    ModalDat,
    ResultParseError,
    modal_sanity_problems,
    parse_dat_modal,
    parse_frd_modes,
)

FIX = Path(__file__).parent / "fixtures" / "ccx_cube"
DAT, FRD = FIX / "cube.dat", FIX / "cube.frd"
CUBE_MASS_T = 1000.0 * 7.85e-9  # 10 mm cube of steel


def test_dat_eigenvalues_and_frequencies() -> None:
    dat = parse_dat_modal(DAT)
    assert dat.frequencies.tolist() == pytest.approx([0.6526197e5, 0.6526197e5, 0.8842374e5])
    assert dat.eigenvalues.tolist() == pytest.approx([0.1681435e12, 0.1681435e12, 0.3086722e12])
    # frequency [Hz] = sqrt(eigenvalue) / (2 pi)
    assert dat.frequencies == pytest.approx(np.sqrt(dat.eigenvalues) / (2 * np.pi), rel=1e-6)


def test_dat_participation_and_effective_mass_tables() -> None:
    dat = parse_dat_modal(DAT)
    assert dat.participation.shape == (3, 6)
    assert dat.effective_mass.shape == (3, 6)
    assert dat.participation[0, 1] == pytest.approx(-0.1557940e-2)
    assert dat.effective_mass[1, 0] == pytest.approx(0.2427176e-5)
    assert dat.total_effective_mass[0] == pytest.approx(0.2616667e-5)


def test_dat_total_mass_matches_cube_mass() -> None:
    dat = parse_dat_modal(DAT)
    assert dat.total_mass == pytest.approx(CUBE_MASS_T, rel=1e-6)
    assert dat.center_of_gravity == pytest.approx((5.0, 5.0, 5.0))


def test_frd_mode_shapes() -> None:
    modes = parse_frd_modes(FRD)
    assert modes.node_ids.tolist() == list(range(1, 9))
    assert modes.displacements.shape == (3, 8, 3)
    assert modes.frequencies == pytest.approx([65261.97018, 65261.97018, 88423.74], rel=1e-6)
    assert np.all(modes.displacements[:, :4] == 0.0)  # fixed base nodes


def test_frd_fixed_width_values_that_touch() -> None:
    """Record ' -1         5-1.58889E+01-5.89818E+02-2.48206E+02' has no separators."""
    modes = parse_frd_modes(FRD)
    assert modes.displacements[0, 4].tolist() == pytest.approx([-15.8889, -589.818, -248.206])


def test_fixture_passes_sanity_checks() -> None:
    assert modal_sanity_problems(parse_dat_modal(DAT), 3, parse_frd_modes(FRD)) == []


def test_sanity_flags_count_sign_order_and_frd_mismatch() -> None:
    base = parse_dat_modal(DAT)
    assert any("expected 4" in p for p in modal_sanity_problems(base, 4))
    neg = ModalDat(eigenvalues=np.array([-1.0, 4.0]), frequencies=np.array([0.0, 0.3]))
    assert any("negative eigenvalues" in p for p in modal_sanity_problems(neg, 2))
    unsorted = ModalDat(eigenvalues=np.array([4.0, 1.0]), frequencies=np.array([0.3, 0.16]))
    assert any("not sorted" in p for p in modal_sanity_problems(unsorted, 2))
    modes = parse_frd_modes(FRD)
    modes.frequencies = modes.frequencies * 1.01
    assert any("disagree" in p for p in modal_sanity_problems(base, 3, modes))


def test_dat_without_eigenvalues_raises(tmp_path) -> None:
    bad = tmp_path / "x.dat"
    bad.write_text("\n S T E P 1\n\n nothing here\n")
    with pytest.raises(ResultParseError, match="no eigenvalue table"):
        parse_dat_modal(bad)


def test_frd_without_disp_raises(tmp_path) -> None:
    bad = tmp_path / "x.frd"
    bad.write_text("    1C\n 9999\n")
    with pytest.raises(ResultParseError, match="no DISP"):
        parse_frd_modes(bad)
