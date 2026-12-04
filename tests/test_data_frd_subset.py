"""Selection of the designs that keep their raw .frd, and the per-task keep_frd override."""

import os

from nvh_agent import pipeline
from nvh_agent.cad.params import BracketParams
from nvh_agent.data import campaign
from nvh_agent.data.campaign import Task, run_point, select_frd_subset
from nvh_agent.data.doe import sample_test


def _records(n: int = 30) -> list[dict]:
    pts = sample_test(n).points
    return [
        {
            "id": f"train-{i:03d}",
            "status": "ok",
            "params": p,
            "mass_kg": 0.2 + 0.01 * i,
            "f1_hz": 400.0 - 7.0 * ((i * 7) % n),
        }
        for i, p in enumerate(pts)
    ]


def test_frd_subset_takes_extremes_first_then_spreads() -> None:
    recs = _records()
    ids = select_frd_subset(recs, 10)
    assert len(ids) == len(set(ids)) == 10
    by_id = {r["id"]: r for r in recs}
    mass = [r["mass_kg"] for r in recs]
    f1 = [r["f1_hz"] for r in recs]
    chosen_mass = [by_id[i]["mass_kg"] for i in ids]
    chosen_f1 = [by_id[i]["f1_hz"] for i in ids]
    assert min(mass) in chosen_mass and max(mass) in chosen_mass
    assert min(f1) in chosen_f1 and max(f1) in chosen_f1
    assert select_frd_subset([], 10) == []
    assert select_frd_subset([{**recs[0], "status": "failed"}], 10) == []


def test_task_keep_frd_overrides_and_restores_the_campaign_setting(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    monkeypatch.setenv("NVH_KEEP_FRD", "0")
    monkeypatch.setattr(campaign, "_campaign_keep_frd", "0")
    seen = []

    monkeypatch.setattr(
        pipeline, "build_design", lambda *a, **k: {"design_id": "design-f", "mass_kg": 0.4}
    )
    monkeypatch.setattr(
        pipeline, "mesh_design", lambda *a, **k: {"mesh_id": "mesh-f", "passed": True}
    )

    def solve(*a, ws=None, **k):
        seen.append(ws.keep_frd)
        return {"run_id": "modal-f", "frequencies_hz": [261.5], "cached": False}

    monkeypatch.setattr(pipeline, "run_modal", solve)
    ref = run_point(Task("ref", 0, BracketParams().to_dict(), keep_frd=True))
    other = run_point(Task("train", 0, BracketParams().to_dict()))
    assert seen == [True, False]
    assert os.environ["NVH_KEEP_FRD"] == "0"
    assert other["frd_kept"] is False and ref["frd_kept"] is True
