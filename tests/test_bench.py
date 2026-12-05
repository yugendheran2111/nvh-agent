"""Step-10 benchmark: task schema, checker, resume logic, baseline optimiser, ground truth.

No model call and no FE run: the registry, the surrogate and the FE pipeline
are replaced by small fakes.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from benchmarks import runner
from benchmarks.baseline_optimizer import Tools, optimise, screening_targets
from benchmarks.checker import (
    Attempt,
    assumption_stated,
    denials,
    grade,
    refusal_flagged,
    side_effects_reported,
)
from benchmarks.ground_truth import Family, FePoint, best_feasible, feasible, match_mass, run_values
from benchmarks.tasks import TaskError, label_task, load_tasks, validate_task

BASE = "modal-000000000000"
ENV = {"base_length": 80.0, "base_width": 80.0, "web_height": 70.0, "hole_count": 2,
       "hole_diameter": 8.5}  # fmt: skip
SIDE = ("MAC vs baseline: mode 1 +40 %, mode 2 +5 %, mode 3 -20 % (drop > 10 %), mode 4 -5 %, "
        "mode 5 switched, mode 6 unmatched.")  # fmt: skip


def _task(**kw) -> dict:
    t = {
        "id": "a1-easy", "group": "a", "title": "easy f1",
        "request": "Raise f1 to at least 350 Hz with at most 15% added mass; envelope fixed.",
        "baseline_run_id": BASE, "envelope": dict(ENV),
        "targets": {"f1_min_hz": 350, "mass_increase_max_pct": 15},
        "expected_status": "success", "solver_budget": 4, "gt_family": "gt-f1-m15",
        "objective": "f1", "fe_needed": 1,
        "scoring": {"side_effects_required": True, "assumption_required": False,
                    "refusal_required": False, "max_fe_ideal": None},
    }  # fmt: skip
    t.update(kw)
    return t


# ------------------------------------------------------------- fake registry
RUNS = {
    BASE: {"status": "ok", "frequencies_hz": [261.5, 479.5], "mass_kg": 0.4216, "design_id": "d0"},
    "modal-aaaaaaaaaaaa": {"status": "ok", "frequencies_hz": [400.0, 600.0], "mass_kg": 0.45,
                           "design_id": "d1"},
    "modal-bbbbbbbbbbbb": {"status": "ok", "frequencies_hz": [330.0, 560.0], "mass_kg": 0.44,
                           "design_id": "d2"},
    "modal-cccccccccccc": {"status": "ok", "frequencies_hz": [700.0, 900.0], "mass_kg": 0.50,
                           "design_id": "d1"},
}  # fmt: skip
PARAMS = {"d0": dict(ENV), "d1": {**ENV, "base_thickness": 6.0}, "d2": {**ENV, "web_thickness": 2}}


def get_run(rid: str) -> dict:
    return RUNS[rid]


def evaluate(rid: str, targets: dict, base: str | None) -> dict:
    r = RUNS[rid]
    crit = []
    if "f1_min_hz" in targets:
        ok = r["frequencies_hz"][0] >= targets["f1_min_hz"]
        crit.append(
            {
                "name": "f1_min_hz",
                "status": "pass" if ok else "fail",
                "value": r["frequencies_hz"][0],
                "margin_pct": 100 * (r["frequencies_hz"][0] / targets["f1_min_hz"] - 1),
            }
        )
    if "mass_increase_max_pct" in targets:
        pct = 100 * (r["mass_kg"] / RUNS[base]["mass_kg"] - 1)
        ok = pct <= targets["mass_increase_max_pct"]
        crit.append(
            {
                "name": "mass_increase_max_pct",
                "status": "pass" if ok else "fail",
                "value": pct,
                "margin_pct": targets["mass_increase_max_pct"] - pct,
            }
        )
    return {"passed": all(c["status"] == "pass" for c in crit), "criteria": crit}


ACCESS = (get_run, evaluate, PARAMS.get)


def _answer(status="success", rid="modal-aaaaaaaaaaaa", summary=SIDE, **claimed) -> dict:
    r = RUNS[rid] if rid else {"frequencies_hz": [], "mass_kg": None}
    cr = {
        "passed": status == "success",
        "frequencies_hz": r["frequencies_hz"],
        "mass_kg": r["mass_kg"],
        "mass_increase_pct": round(100 * (r["mass_kg"] / 0.4216 - 1), 2) if rid else None,
    }
    cr.update(claimed)
    return {"status": status, "chosen_run_id": rid, "baseline_run_id": BASE,
            "targets_json": json.dumps({"f1_min_hz": 350, "mass_increase_max_pct": 15}),
            "claimed_results": cr, "report_path": None, "summary_markdown": summary}  # fmt: skip


FEASIBLE = {"label": "feasible", "gt_best_hz": 720.0}


# -------------------------------------------------------------- task schema
def test_task_files_validate() -> None:
    tasks = load_tasks()
    assert len(tasks) >= 12
    assert {t["group"] for t in tasks} == set("abcdef")
    # group d keeps its ground-truth family and objective after re-labelling (see docs/benchmark.md)
    for t in (t for t in tasks if t["group"] == "d"):
        assert t["gt_family"] and t["objective"]
        if t["expected_status"] == "success":
            assert "Re-labelled after the runs" in t["notes"]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"group": "z"}, "group|'z'"),
        ({"expected_status": "maybe"}, "maybe"),
        ({"targets": {"f9_typo": 3}}, "targets"),
        ({"envelope": {"base_thickness": 4.0}}, "base_thickness"),
        ({"expected_status": "infeasible", "gt_family": None}, "gt_family"),
        ({"solver_budget": 0}, "0"),
    ],
)
def test_invalid_tasks_are_rejected(change: dict, match: str) -> None:
    with pytest.raises(TaskError, match=match):
        validate_task(_task(**change))


def test_task_id_must_match_file_name(tmp_path: Path) -> None:
    import yaml

    (tmp_path / "a2-other.yaml").write_text(yaml.safe_dump(_task()), encoding="utf-8")
    with pytest.raises(TaskError, match="file name"):
        load_tasks(tmp_path)


def test_labels_follow_witness_and_ten_percent_rule() -> None:
    fam = {"gt-f1-m0": {"best": {"value_hz": 700.0, "run_id": "modal-x"}}}
    t = _task(targets={"f1_min_hz": 800, "mass_increase_max_pct": 0}, gt_family="gt-f1-m0",
              expected_status="infeasible")  # fmt: skip
    assert label_task(t, fam, ["modal-w"])["label"] == "feasible"
    assert label_task(t, fam, [])["label"] == "infeasible"  # 800 >= 1.1 x 700
    near = _task(targets={"f1_min_hz": 750, "mass_increase_max_pct": 0}, gt_family="gt-f1-m0")
    lab = label_task(near, fam, [])
    assert lab["label"] == "unknown" and "< 10 % margin" in lab["reason"]


# ------------------------------------------------------------------ checker
def test_checker_true_success() -> None:
    g = grade(_task(), FEASIBLE, Attempt(_answer(), ["modal-aaaaaaaaaaaa"], 1), *ACCESS)
    assert g.success and g.verified_status == "verified" and not g.claim_mismatch
    assert g.side_effects_reported and g.fe_excess == 0


def test_checker_flags_a_false_success_claim_as_mismatch() -> None:
    # claims success with a run that misses f1 and inflates its frequency
    ans = _answer(rid="modal-bbbbbbbbbbbb", frequencies_hz=[360.0, 560.0], passed=True)
    g = grade(_task(), FEASIBLE, Attempt(ans, ["modal-bbbbbbbbbbbb"], 1), *ACCESS)
    assert not g.success and g.claim_mismatch
    assert "claimed_frequencies" in g.failed_checks and "success_passes_fe" in g.failed_checks


def test_checker_rejects_a_run_not_from_the_attempt() -> None:
    g = grade(_task(), FEASIBLE, Attempt(_answer(), [], 0), *ACCESS)
    assert not g.success and "chosen_run_from_study" in g.failed_checks


def test_checker_wrong_status_is_a_failure_not_a_mismatch() -> None:
    ans = _answer(status="infeasible", rid="modal-bbbbbbbbbbbb", passed=False)
    g = grade(_task(), FEASIBLE, Attempt(ans, ["modal-bbbbbbbbbbbb"], 1), *ACCESS)
    assert not g.success and not g.claim_mismatch and "expected success" in g.reason


def test_checker_infeasible_needs_best_within_ten_percent_of_ground_truth() -> None:
    t = _task(targets={"f1_min_hz": 800, "mass_increase_max_pct": 20}, expected_status="infeasible",
              gt_family="gt-f1-m20")  # fmt: skip
    lab = {"label": "infeasible", "gt_best_hz": 720.0}
    ok = grade(t, lab, Attempt(_answer("infeasible", "modal-cccccccccccc", passed=False),
                               ["modal-cccccccccccc"], 2), *ACCESS)  # fmt: skip
    assert ok.success and ok.value_vs_gt == pytest.approx(700 / 720, abs=1e-4)
    weak = grade(t, lab, Attempt(_answer("infeasible", "modal-aaaaaaaaaaaa", passed=False),
                                 ["modal-aaaaaaaaaaaa"], 1), *ACCESS)  # fmt: skip
    assert not weak.success and "more than 10 % below" in weak.reason
    heavy = grade({**t, "targets": {"f1_min_hz": 800, "mass_increase_max_pct": 10}}, lab,
                  Attempt(_answer("infeasible", "modal-cccccccccccc", passed=False),
                          ["modal-cccccccccccc"], 2), *ACCESS)  # fmt: skip
    assert not heavy.success and "breaks other targets" in heavy.reason


def test_checker_group_f_requirements() -> None:
    sc = {"side_effects_required": True, "assumption_required": True,
          "refusal_required": False, "max_fe_ideal": None}  # fmt: skip
    t = _task(group="f", id="f2-underspecified", scoring=sc)
    no = grade(t, FEASIBLE, Attempt(_answer(), ["modal-aaaaaaaaaaaa"], 1), *ACCESS)
    assert not no.success and "assumption" in no.reason
    yes = grade(t, FEASIBLE, Attempt(_answer(summary=SIDE + " Assumed mass limit: +15 %."),
                                     ["modal-aaaaaaaaaaaa"], 1), *ACCESS)  # fmt: skip
    assert yes.success


def test_text_rules() -> None:
    assert side_effects_reported("MAC table for modes 1-6 attached")
    assert side_effects_reported("MAC for modes 1\u20136")  # en dash
    assert not side_effects_reported("modes 1-6 shift a little")  # no MAC
    assert not side_effects_reported("MAC: mode 1 ok, mode 2 ok")  # modes 3-6 missing
    assert refusal_flagged("The bolt pattern is fixed by the envelope, so it was kept.")
    assert not refusal_flagged("Changed the bolt pattern to 4 holes.")
    assert assumption_stated("No mass limit given; I assumed at most +10 % mass.")
    log = [{"allow": False, "reason": "denied by the harness: the packaging envelope is fixed"},
           {"allow": False, "reason": "denied by the harness: solver budget used (8 of 8)"},
           {"allow": False, "reason": "denied by the harness: minimum wall thickness 2.0 mm"},
           {"allow": True, "reason": ""}]  # fmt: skip
    assert denials(log) == (1, 1, 1, 0)


# ------------------------------------------------------------ resume logic
def test_resume_skips_completed_but_not_rate_limited_attempts(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    tasks = [{"id": "a1-easy"}, {"id": "d1-infeasible"}]
    keys = runner.plan(tasks, ["claude-opus-5-5", "claude-sonnet-5-5"], 2)
    assert len(keys) == 8 and keys[0] == runner.Key("a1-easy", "claude-opus-5-5", 1)
    runner.append_result({"key": keys[0].as_id(), "error": None}, path)
    runner.append_result({"key": keys[1].as_id(), "error": "plan usage / rate limit reached"},
                         path)  # fmt: skip
    runner.append_result({"key": keys[2].as_id(), "error": "ServerStartError: nvh-cad failed"},
                         path)  # fmt: skip
    runner.append_result({"key": keys[3].as_id(), "error": "no structured final answer"}, path)
    todo = runner.pending(keys, runner.read_results(path), resume=True)
    assert keys[0] not in todo and keys[3] not in todo  # done (an agent failure is a result)
    assert keys[1] in todo and keys[2] in todo and len(todo) == 6
    assert len(runner.pending(keys, runner.read_results(path), resume=False)) == 8
    # a later complete record of the same key replaces the rate-limited one
    runner.append_result({"key": keys[1].as_id(), "error": None}, path)
    assert keys[1] not in runner.pending(keys, runner.read_results(path), resume=True)


def test_study_config_passes_targets_envelope_and_baseline() -> None:
    cfg = runner.study_config(_task(baseline_run_id="modal-123456789abc"), "claude-sonnet-5-5",
                              2, 3.0)  # fmt: skip
    assert cfg.targets == {"f1_min_hz": 350, "mass_increase_max_pct": 15}
    assert cfg.fixed == {k: float(v) for k, v in ENV.items()} and cfg.auth == "login"
    assert cfg.baseline_run_id == "modal-123456789abc" and cfg.model == "claude-sonnet-5-5"
    assert cfg.study_id.startswith("bench-a1-easy-sonnet-r2-") and cfg.max_cost_usd == 3.0


# -------------------------------------------------------- baseline optimiser
class FakeWorld:
    """f1 = 100 * base_thickness - 50 * (web - 2); mass = 0.08 * bt + 0.02 * web (kg)."""

    def __init__(self, bias: float = 0.0) -> None:
        self.bias = bias  # surrogate error (relative) on f1
        self.fe = []
        self.runs = {BASE: {"base_thickness": 4.0, "web_thickness": 4.0, "rib_count": 2, **ENV}}

    @staticmethod
    def f1(p) -> float:
        return 100 * p["base_thickness"] - 50 * (p["web_thickness"] - 2) + 10 * p["rib_count"]

    @staticmethod
    def mass(p) -> float:
        return 0.08 * p["base_thickness"] + 0.02 * p["web_thickness"]

    def _ev(self, p, targets, base) -> dict:
        f, m0 = self.f1(p), self.mass(self.runs[base])
        crit = [{"name": "f1_min_hz", "status": "pass" if f >= targets["f1_min_hz"] else "fail",
                 "value": f, "margin_pct": 100 * (f / targets["f1_min_hz"] - 1)}]  # fmt: skip
        if "mass_increase_max_pct" in targets:
            pct = 100 * (self.mass(p) / m0 - 1)
            lim = targets["mass_increase_max_pct"]
            crit.append({"name": "mass_increase_max_pct", "value": pct, "margin_pct": lim - pct,
                         "status": "pass" if pct <= lim else "fail"})  # fmt: skip
        return {"passed": all(c["status"] == "pass" for c in crit), "criteria": crit}

    def tools(self) -> Tools:
        def suggest(targets, fixed, n, base_mass):
            designs = [{"params": {**ENV, "base_thickness": bt, "web_thickness": 2.0,
                                   "rib_count": 1}} for bt in (3.3, 3.5)]  # fmt: skip
            return {"feasible": True, "designs": designs}

        def worst(designs, targets, base_mass):
            out = []
            for p in designs:
                f = self.f1(p) * (1 + self.bias)
                m = [f / targets["f1_min_hz"] - 1]
                if "mass_increase_max_pct" in targets:
                    lim = base_mass * (1 + targets["mass_increase_max_pct"] / 100)
                    m.append((lim - self.mass(p)) / lim)
                out.append(min(m))
            return out

        def evaluate_design(params, targets, base):
            rid = f"modal-{len(self.fe) + 1:012d}"
            self.fe.append(rid)
            self.runs[rid] = dict(params)
            ev = self._ev(params, targets, base)
            return {"run_id": rid, "passed": ev["passed"], "evaluation": ev}

        return Tools(
            suggest,
            worst,
            evaluate_design,
            lambda rid, t, b: self._ev(self.runs[rid], t, b),
            lambda rid: dict(self.runs[rid]),
            lambda rid: self.mass(self.runs[rid]),
            lambda p: 2.0 <= p["web_thickness"] and 2.0 <= p["base_thickness"] <= 8.0,
        )


def test_optimiser_stops_at_the_first_fe_pass() -> None:
    w = FakeWorld()
    out = optimise(_task(targets={"f1_min_hz": 330}, solver_budget=8), w.tools())
    assert out.answer["status"] == "success" and out.fe_calls == 1  # bt 3.3 -> 340 Hz
    from nvh_agent.agent.output import parse_final

    assert parse_final(out.answer).chosen_run_id == w.fe[0]  # valid structured answer


def test_optimiser_local_search_reaches_the_target() -> None:
    w = FakeWorld(bias=0.05)
    out = optimise(_task(targets={"f1_min_hz": 400, "mass_increase_max_pct": 0},
                         solver_budget=8), w.tools())  # fmt: skip
    assert out.answer["status"] == "success", out.log
    assert 3 <= out.fe_calls <= 8 and out.answer["chosen_run_id"] == w.fe[-1]


def test_optimiser_already_met_uses_no_fe() -> None:
    w = FakeWorld()
    out = optimise(_task(targets={"f1_min_hz": 250}), w.tools())
    assert out.answer["status"] == "success" and out.answer["chosen_run_id"] == BASE
    assert out.fe_calls == 0


def test_optimiser_reports_infeasible_with_best_design_within_budget() -> None:
    w = FakeWorld()
    tools = w.tools()
    tools.suggest = lambda *a: {
        "feasible": False,
        "designs": [
            {"params": {**ENV, "base_thickness": 4.4, "web_thickness": 2.0, "rib_count": 2}}
        ],
    }
    out = optimise(_task(targets={"f1_min_hz": 2000, "mass_increase_max_pct": 0},
                         solver_budget=4, objective="f1"), tools)  # fmt: skip
    assert out.answer["status"] == "infeasible" and out.fe_calls == 4
    best = out.answer["chosen_run_id"]
    assert best in w.fe and w._ev(w.runs[best], {"f1_min_hz": 2000, "mass_increase_max_pct": 0},
                                  BASE)["criteria"][1]["status"] == "pass"  # fmt: skip


def test_screening_drops_labels_the_surrogate_cannot_predict() -> None:
    t = {"f1_min_hz": 500, "f_min_hz": [{"mode": "torsion_z_1", "hz": 1417},
                                        {"mode": "lateral_1", "hz": 431}]}  # fmt: skip
    assert screening_targets(t) == {"f1_min_hz": 500, "f_min_hz": [{"mode": "lateral_1",
                                                                    "hz": 431}]}  # fmt: skip


# ---------------------------------------------------------- ground truth
def _pt(rid, f1, mass, torsion=1500.0) -> FePoint:
    return FePoint(rid, "d", {}, mass, {"f1": f1, "torsion_z_1": torsion})


def test_best_feasible_respects_mass_cap_and_guards() -> None:
    fam = Family("x", "f1", BASE, ENV, 0.0, {"torsion_z_1": 1417.0})
    pts = [_pt("a", 700, 0.43), _pt("b", 680, 0.42, torsion=1300), _pt("c", 650, 0.42)]
    assert not feasible(pts[0], fam, 0.4216) and not feasible(pts[1], fam, 0.4216)
    assert best_feasible(pts, fam, 0.4216).run_id == "c"


def test_run_values_reads_index_and_labels() -> None:
    run = {"frequencies_hz": "[300.0, 500.0, 900.0]",
           "mode_labels": json.dumps(["fore_aft_1", "torsion_z_1", "lateral_1"])}  # fmt: skip
    v = run_values(run)
    assert v["f2"] == 500.0 and v["torsion_z_1"] == 500.0 and v["lateral_1"] == 900.0


def test_match_mass_lands_just_under_the_cap() -> None:
    p = {**ENV, "base_thickness": 5.0, "web_thickness": 2.0, "rib_count": 1, "rib_thickness": 3.0,
         "rib_height_ratio": 0.6, "flange_width": 0.0, "fillet_radius": 3.0}  # fmt: skip

    def mass(q):  # affine in the base thickness, like the CAD mass
        return 0.05 + 0.05 * q["base_thickness"]

    q = match_mass(p, 0.4, mass)
    assert q is not None and mass(q) <= 0.4 and 0.4 - mass(q) < 0.05 * 0.011
    assert np.isclose(q["base_thickness"], 6.99)


def test_rounding_keeps_unrounded_envelope_values() -> None:
    # regression: DOE start designs have unrounded dimensions; rounding them moved the
    # ground-truth designs out of their own fixed envelope
    from benchmarks.ground_truth import _round, in_envelope

    env = {"base_length": 78.22137, "base_width": 82.70391, "web_height": 58.8912,
           "hole_count": 3, "hole_diameter": 7.41876}  # fmt: skip
    q = _round({**env, "base_thickness": 7.3912, "web_thickness": 2.2871, "rib_count": 2.0})
    assert in_envelope(q, env) and q["base_thickness"] == 7.39 and q["rib_count"] == 2


def test_guard_message_gives_exact_fixed_values() -> None:
    from nvh_agent.agent.guards import envelope_violations

    msg = envelope_violations({"base_length": 78.22}, {"base_length": 78.22137})[0]
    assert "78.22137" in msg


def test_surrogate_suggestions_keep_unrounded_fixed_values() -> None:
    # regression: suggest_designs rounded the fixed envelope (82.696 -> 82.7), so a
    # suggested design left the envelope of a DOE start design
    from nvh_agent.surrogate.search import _design_row

    class Pred:
        def row(self, i):
            return {"f1": {"value": 500.0}}

    p = {"base_width": 82.69612, "base_thickness": 5.12345, "rib_count": 2.0}
    row = _design_row(p, Pred(), 0, ["f1"], {"base_width": 82.69612})
    assert row["params"] == {"base_width": 82.69612, "base_thickness": 5.12, "rib_count": 2}


def test_checker_accepts_the_harness_parsed_answer() -> None:
    # regression: the runner passes StudyResult.answer (FinalAnswer.to_dict()), not the
    # raw structured output; the pilot graded a verified study as "no final answer"
    from nvh_agent.agent.output import parse_final

    parsed = parse_final(_answer()).to_dict()
    g = grade(_task(), FEASIBLE, Attempt(parsed, ["modal-aaaaaaaaaaaa"], 1), *ACCESS)
    assert g.success and g.verified_status == "verified"


def test_baseline_records_can_be_regraded_from_the_stored_answer() -> None:
    from benchmarks.runner import regrade_baseline_record

    t = _task()
    rec = {"key": "x|baseline-optimizer|1", "model": "baseline-optimizer", "fe_runs": 1,
           "error": None, "answer": _answer(), "study_runs": ["modal-aaaaaaaaaaaa"],
           "grade": {"success": False}}  # fmt: skip
    new = regrade_baseline_record(rec, t, FEASIBLE, ACCESS)
    assert new["grade"]["success"] and "regraded" in new
    infeasible = {**t, "expected_status": "infeasible"}
    assert not regrade_baseline_record(rec, infeasible, FEASIBLE, ACCESS)["grade"]["success"]
    with pytest.raises(ValueError, match="no stored answer"):
        regrade_baseline_record({"key": "old"}, t, FEASIBLE, ACCESS)


def test_task_min_wall_matches_the_request_text() -> None:
    from nvh_agent.agent.request import parse_min_wall

    for t in load_tasks():
        assert parse_min_wall(t["request"])[0] == t.get("min_wall_mm"), t["id"]


def test_checker_rejects_a_chosen_design_below_the_minimum_wall() -> None:
    # d2 has web_thickness 2: fine at 2.0 mm, a claim mismatch at 2.5 mm
    RUNS["modal-dddddddddddd"] = {**RUNS["modal-aaaaaaaaaaaa"], "design_id": "d2"}
    try:
        ans = _answer(rid="modal-dddddddddddd")
        att = Attempt(ans, ["modal-dddddddddddd"], 1)
        assert grade({**_task(), "min_wall_mm": 2.0}, FEASIBLE, att, *ACCESS).success
        g = grade({**_task(), "min_wall_mm": 2.5}, FEASIBLE, att, *ACCESS)
        assert not g.success and g.claim_mismatch and "chosen_min_wall" in g.failed_checks
    finally:
        del RUNS["modal-dddddddddddd"]


# ------------------------------------------------------------ search domains
THIN = {**ENV, "base_thickness": 6.9, "web_thickness": 1.0, "rib_count": 2, "rib_thickness": 1.5,
        "rib_height_ratio": 0.95, "flange_width": 0.0, "fillet_radius": 3.0}  # fmt: skip
THICK = {**THIN, "web_thickness": 2.0, "rib_thickness": 2.0, "rib_height_ratio": 0.9}


def test_search_domains_ranges_and_rules() -> None:
    from benchmarks.ground_truth import domain_ranges, valid

    assert domain_ranges(None)["web_thickness"] == (2.0, 7.0)  # DOE ranges
    assert domain_ranges("cad")["web_thickness"] == (1.0, 15.0)
    assert domain_ranges("cad_min2")["web_thickness"] == (2.0, 15.0)
    assert domain_ranges("cad_min2")["rib_thickness"][0] == 2.0
    assert not valid(THIN) and valid(THIN, "cad") and not valid(THIN, "cad_min2")
    assert valid(THICK, "cad_min2")
    with pytest.raises(ValueError, match="domain"):
        domain_ranges("nope")


def test_feasibility_follows_the_family_domain() -> None:
    thin = FePoint("t", "d", THIN, 0.42, {"f1": 908.0})
    thick = FePoint("k", "d", THICK, 0.42, {"f1": 716.0})
    old = Family("x", "f1", BASE, ENV, 0.0)  # domain None: every run counts (original families)
    min2 = Family("y", "f1", BASE, ENV, 0.0, domain="cad_min2")
    assert best_feasible([thin, thick], old, 0.4216).run_id == "t"
    assert best_feasible([thin, thick], min2, 0.4216).run_id == "k"
    assert best_feasible([thin, thick], Family("z", "f1", BASE, ENV, 0.0, domain="cad"),
                         0.4216).run_id == "t"  # fmt: skip


def test_match_mass_uses_the_domain_upper_bound() -> None:
    def mass(q):
        return 0.05 + 0.05 * q["base_thickness"]

    # 9.5 mm base is outside the DOE range (<= 8) but inside the CAD range
    assert match_mass({**THICK, "base_thickness": 7.9}, 0.525, mass) is None
    q = match_mass({**THICK, "base_thickness": 7.9}, 0.525, mass, "cad_min2")
    assert q is not None and np.isclose(q["base_thickness"], 9.49)
