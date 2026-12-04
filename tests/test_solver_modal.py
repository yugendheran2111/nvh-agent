"""Modal step, run id, cache and thread handling (unit tests, no ccx)."""

import json
from pathlib import Path

import pytest

from nvh_agent.solver import ccx as ccx_mod
from nvh_agent.solver.ccx import CcxRun, default_threads, physical_core_count
from nvh_agent.solver.modal import (
    RunResult,
    add_frequency_step,
    compute_run_id,
    frequency_step_lines,
    load_deck_meta,
)

META = {
    "design": {"base_thickness": 4.0, "rib_count": 2},
    "element_type": "C3D10",
    "element_size_mm": 3.0,
    "refinement": 0.5,
    "fixed_nset": "BOLT_HOLES",
    "part_elset": "BRACKET",
    "material": {"name": "STEEL", "density_t_mm3": 7.85e-9},
}


def test_frequency_step_contents() -> None:
    lines = frequency_step_lines("mesh.inp", 12, fixed_nset="CLAMPED", part_elset="PART")
    text = "\n".join(lines)
    assert "*INCLUDE, INPUT=mesh.inp" in lines
    assert "CLAMPED, 1, 3" in lines
    assert lines[lines.index("*FREQUENCY") + 1] == "12"
    assert "*NODE FILE\nU" in text
    assert "*EL PRINT, ELSET=PART, TOTALS=ONLY\nEMAS" in text
    assert lines.index("*BOUNDARY") < lines.index("*STEP") < lines.index("*END STEP")


def test_n_modes_must_be_positive() -> None:
    with pytest.raises(ValueError, match="n_modes"):
        frequency_step_lines("mesh.inp", 0)


def test_add_frequency_step_reads_set_names_from_meta(tmp_path) -> None:
    deck = tmp_path / "beam.inp"
    deck.write_text("*NODE\n")
    (tmp_path / "beam.meta.json").write_text(
        json.dumps({"fixed_nset": "CLAMPED", "part_elset": "BRACKET"})
    )
    out = add_frequency_step(deck, 5)
    assert out.name == "beam_modal.inp"
    assert "CLAMPED, 1, 3" in out.read_text().splitlines()


def test_run_id_is_deterministic_and_input_sensitive() -> None:
    rid = compute_run_id(META, 10)
    assert rid == compute_run_id(json.loads(json.dumps(META)), 10)
    assert rid.startswith("modal-") and len(rid) == len("modal-") + 12
    assert compute_run_id(META, 12) != rid
    assert compute_run_id({**META, "element_size_mm": 2.0}, 10) != rid
    other_design = {**META, "design": {"base_thickness": 5.0, "rib_count": 2}}
    assert compute_run_id(other_design, 10) != rid


def test_missing_meta_gives_clear_error(tmp_path) -> None:
    deck = tmp_path / "x.inp"
    deck.write_text("*NODE\n")
    with pytest.raises(FileNotFoundError, match="write_ccx_deck"):
        load_deck_meta(deck)


def test_run_result_json_roundtrip(tmp_path) -> None:
    r = RunResult(
        run_id="modal-abc",
        status="ok",
        n_modes=2,
        frequencies=[10.0, 20.0],
        wall_time_s=1.5,
        run_dir=tmp_path,
        dat_path=tmp_path / "modal.dat",
        frd_path=tmp_path / "modal.frd",
        sta_path=tmp_path / "modal.sta",
        log_path=tmp_path / "ccx.log",
        modes_path=tmp_path / "modes.npz",
        mass_ccx_t=1.0e-4,
    )
    back = RunResult.from_json(json.loads(json.dumps(r.to_json())), tmp_path)
    assert back.cached and back.ok
    assert back.frequencies == [10.0, 20.0]
    assert back.dat_path == tmp_path / "modal.dat"


def test_job_finished_alone_is_not_success(tmp_path) -> None:
    run = CcxRun(job_dir=tmp_path, job_name="j", returncode=0, wall_time_s=0.1, finished=True)
    assert run.ok
    run.missing_outputs = [".frd"]
    assert not run.ok


def test_threads_default_to_physical_cores_minus_one(monkeypatch) -> None:
    monkeypatch.delenv("NVH_CCX_THREADS", raising=False)
    assert physical_core_count() >= 1
    assert default_threads() == max(1, physical_core_count() - 1)
    monkeypatch.setenv("NVH_CCX_THREADS", "3")
    assert default_threads() == 3


def test_run_ccx_sets_thread_env(monkeypatch, tmp_path) -> None:
    """The thread count reaches ccx through OMP_NUM_THREADS / CCX_NPROC_EQUATION_SOLVER."""
    seen = {}

    def fake_run(cmd, cwd, env, **kwargs):
        seen.update(
            cwd=Path(cwd), omp=env["OMP_NUM_THREADS"], nproc=env["CCX_NPROC_EQUATION_SOLVER"]
        )
        for suffix in (".dat", ".sta"):
            (Path(cwd) / f"job{suffix}").write_text("x")

        class Proc:
            returncode = 0
            stdout = " Job finished\n"
            stderr = ""

        return Proc()

    monkeypatch.setattr(ccx_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(ccx_mod, "find_ccx", lambda: Path("ccx"))
    deck = tmp_path / "job.inp"
    deck.write_text("*NODE\n")
    run = ccx_mod.run_ccx(deck, threads=4)
    assert run.ok and run.threads == 4
    assert seen == {"cwd": tmp_path.resolve(), "omp": "4", "nproc": "4"}
