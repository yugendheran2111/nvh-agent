"""Harness guard rails: solver budget, envelope, approval, dry run; request parsing."""

import asyncio

from nvh_agent.agent.guards import StudyGuard, envelope_violations, search_violations
from nvh_agent.agent.request import parse_request

ENV = {"base_length": 80.0, "base_width": 80.0, "web_height": 70.0, "hole_count": 2,
       "hole_diameter": 8.5}  # fmt: skip
EVAL = "mcp__nvh-post__evaluate_design"
RUN = "mcp__nvh-solver__run_modal"
SUGGEST = "mcp__nvh-surrogate__suggest_designs"
PARETO = "mcp__nvh-surrogate__pareto_front"


def _hook(guard: StudyGuard, tool: str, args: dict) -> dict:
    out = asyncio.run(guard.pre_tool_use({"tool_name": tool, "tool_input": args}, "id", None))
    return out["hookSpecificOutput"]


def test_budget_hook_denies_the_n_plus_first_fe_call() -> None:
    guard = StudyGuard(fixed=ENV, budget=3)
    decisions = [_hook(guard, EVAL if i % 2 else RUN,
                       {"params": {"base_thickness": 4 + i}} if i % 2 else {"mesh_id": "m"})
                 for i in range(4)]  # fmt: skip
    assert [d["permissionDecision"] for d in decisions] == ["allow"] * 3 + ["deny"]
    assert "solver budget used (3 of 3" in decisions[3]["permissionDecisionReason"]
    assert guard.fe_calls == 3 and guard.denied == 1
    # non-FE tools stay allowed after the budget is used
    assert _hook(guard, "mcp__nvh-post__compare_runs", {})["permissionDecision"] == "allow"
    assert _hook(guard, SUGGEST, {"fixed_params": ENV})["permissionDecision"] == "allow"


def test_envelope_guard_denies_fixed_param_change() -> None:
    guard = StudyGuard(fixed=ENV, budget=8)
    d = _hook(guard, EVAL, {"params": {"base_thickness": 6, "base_length": 70}})
    assert d["permissionDecision"] == "deny"
    assert "base_length=70 (given) but it is fixed at 80" in d["permissionDecisionReason"]
    assert guard.fe_calls == 0  # a denied call does not use the budget
    # free parameters only (fixed ones defaulted or repeated): allowed
    assert _hook(guard, EVAL, {"params": {"base_thickness": 6, **ENV}})["permissionDecision"] \
        == "allow"  # fmt: skip
    assert _hook(guard, "mcp__nvh-cad__build_design",
                 {"params": {"hole_count": 4}})["permissionDecision"] == "deny"  # fmt: skip
    # surrogate searches must hold the envelope
    assert _hook(guard, SUGGEST, {"targets": {}})["permissionDecision"] == "deny"
    assert _hook(guard, SUGGEST, {"fixed_params": {**ENV, "web_height": 60}})[
        "permissionDecision"] == "deny"  # fmt: skip
    assert _hook(guard, PARETO, {"objective": "f1", "fixed_params": {}})["permissionDecision"] \
        == "deny"  # fmt: skip


def test_envelope_guard_follows_registered_meshes_and_defaults() -> None:
    designs = {"d-in": {**ENV, "base_thickness": 6}, "d-out": {**ENV, "web_height": 50}}
    meshes = {"m-in": "d-in", "m-out": "d-out"}
    guard = StudyGuard(fixed=ENV, budget=8, design_lookup=designs.get, mesh_lookup=meshes.get,
                       search_default_fixed=ENV)  # fmt: skip
    assert _hook(guard, RUN, {"mesh_id": "m-out"})["permissionDecision"] == "deny"
    assert _hook(guard, RUN, {"mesh_id": "m-in"})["permissionDecision"] == "allow"
    assert _hook(guard, "mcp__nvh-mesh__mesh_design",
                 {"design_id": "d-out"})["permissionDecision"] == "deny"  # fmt: skip
    # pareto_front without fixed_params holds the envelope by default
    assert _hook(guard, PARETO, {"objective": "f1"})["permissionDecision"] == "allow"
    assert search_violations(None, ENV, None)  # suggest_designs default = whole space
    assert envelope_violations({}, ENV) == []  # default bracket is inside the envelope


def test_other_tools_dry_run_and_approval() -> None:
    guard = StudyGuard(fixed={}, budget=8)
    assert _hook(guard, "mcp__other__x", {})["permissionDecision"] == "deny"
    assert _hook(guard, "StructuredOutput", {})["permissionDecision"] == "allow"
    dry = StudyGuard(fixed={}, budget=0, dry_run=True)
    assert "dry run" in _hook(dry, EVAL, {"params": {}})["permissionDecisionReason"]
    assert _hook(dry, "mcp__nvh-surrogate__predict", {})["permissionDecision"] == "allow"
    asked = []

    def approver(prompt: str) -> bool:
        asked.append(prompt)
        return len(asked) == 1  # approve call 2, refuse call 3

    guard = StudyGuard(fixed={}, budget=8, approve_above=1, approver=approver)
    out = [_hook(guard, EVAL, {"params": {"base_thickness": t}})["permissionDecision"]
           for t in (4, 5, 6)]  # fmt: skip
    assert out == ["allow", "allow", "deny"] and len(asked) == 2 and guard.fe_calls == 2
    assert "FE call 2 of budget 8" in asked[0]


def test_parse_study_requests() -> None:
    a = parse_request("raise f1 of the default bracket to at least 350 Hz with at most 15% "
                      "added mass, outer dimensions and bolt pattern fixed")  # fmt: skip
    assert a.targets == {"f1_min_hz": 350, "mass_increase_max_pct": 15}
    assert a.fixed == ENV
    b = parse_request("Keep modes 1-6 out of 1168-1427 Hz with f1 >= 260 Hz and mass <= 0 %, "
                      "packaging envelope fixed.")  # fmt: skip
    assert b.targets == {"band_avoid_hz": [1168, 1427], "up_to_mode": 6, "f1_min_hz": 260,
                         "mass_increase_max_pct": 0}  # fmt: skip
    assert b.fixed == ENV
    c = parse_request("f1 >= 800 Hz, mass <= 0 %, envelope fixed")
    assert c.targets == {"f1_min_hz": 800, "mass_increase_max_pct": 0} and c.fixed == ENV
    d = parse_request("Raise the first mode of this bracket above 45 Hz with less than 5% "
                      "added mass.")  # fmt: skip
    assert d.targets == {"f1_min_hz": 45, "mass_increase_max_pct": 5} and d.fixed == {}
    u = parse_request("f1 ≥ 300 Hz, avoid 1168–1427 Hz up to modes 1–6")  # noqa: RUF001 - unicode on purpose
    assert u.targets == {"f1_min_hz": 300, "band_avoid_hz": [1168, 1427], "up_to_mode": 6}
    e = parse_request("f2 at most 600 Hz, no added mass, outer dimensions fixed")
    assert e.targets == {"f2_max_hz": 600, "mass_increase_max_pct": 0}
    assert set(e.fixed) == {"base_length", "base_width", "web_height"}
