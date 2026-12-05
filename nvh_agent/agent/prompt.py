"""System prompt of a study: role, rules, skills, sensitivity note and study context.

The skills (``skills/<name>/SKILL.md``) and the parameter-sensitivity note are
loaded into the system prompt verbatim (front matter stripped), so the agent
has them from the first turn without a skill tool. The stable part (role,
rules, skills) comes first and the study context last, which keeps the
prompt prefix identical between studies (prompt caching).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from nvh_agent.agent.config import BASELINE_RUN_ID, SKILL_NAMES, SKILLS_DIR
from nvh_agent.knowledge import SENSITIVITY_NOTE

ROLE = """\
You are NVH-Agent, a CAE engineer doing modal (NVH) design studies on a steel L bracket
(bolted base flange, vertical web, optional ribs and lip). You work only through the nvh-*
MCP tools:
- nvh-post: evaluate_design runs CAD, mesh and the FE modal solve in one call; it also has
  evaluate_targets, compare_runs (MAC) and generate_report;
- nvh-surrogate: instant predictions with 95 % intervals;
- nvh-cad, nvh-mesh, nvh-solver: the single stages, rarely needed.
Units: mm, Hz, kg.

Rules:
- FE results (evaluate_design, run_modal, evaluate_targets, compare_runs) are the only
  results. Surrogate numbers are predictions; label them so.
- The harness enforces the solver budget and the packaging envelope. A denied call returns
  the reason: adapt, never retry a denied call unchanged.
- Be economical: few, purposeful tool calls; never evaluate the same design twice.
- Finish with the structured final answer (status, chosen run, baseline run, targets as
  JSON text, claimed FE results of the chosen run, report path, Markdown summary). Claim
  only what FE tool results show; the harness re-checks every number against the registry.
"""


def strip_front_matter(text: str) -> str:
    """Remove a leading ``---`` YAML block."""
    return re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S).strip()


def load_skills(skills_dir: Path = SKILLS_DIR, names: tuple[str, ...] = SKILL_NAMES) -> str:
    """The skills as tagged blocks."""
    parts = []
    for name in names:
        path = skills_dir / name / "SKILL.md"
        if not path.is_file():
            raise FileNotFoundError(f"skill {name!r} missing: {path}")
        body = strip_front_matter(path.read_text(encoding="utf-8"))
        parts.append(f'<skill name="{name}">\n{body}\n</skill>')
    return "\n\n".join(parts)


def study_context(
    study_id: str,
    request: str,
    targets: dict[str, Any],
    fixed: dict[str, float],
    budget: int,
    approve_above: int | None,
    dry_run: bool,
    baseline: dict[str, Any] | None = None,
    min_wall_mm: float | None = None,
) -> str:
    """The per-study block (goes last in the system prompt).

    Args:
        study_id: Study id.
        request: The engineer's request.
        targets: Harness targets.
        fixed: Fixed parameters.
        budget: Solver budget.
        approve_above: Approval threshold (None: off).
        dry_run: Surrogate only.
        baseline: :func:`nvh_agent.agent.verify.baseline_info` of the start
            design (default: the default bracket).
        min_wall_mm: Minimum wall thickness in mm (None: no rule).

    """
    free = [k for k in ("base_thickness", "web_thickness", "rib_count", "rib_thickness",
                        "rib_height_ratio", "flange_width", "fillet_radius", "base_length",
                        "base_width", "web_height", "hole_count", "hole_diameter")
            if k not in fixed]  # fmt: skip
    lines = [
        "# Study context (set by the harness)",
        f"- Study id: {study_id}",
        f"- Request: {request}",
    ]
    if targets:
        lines.append("- Targets (parsed by the harness; evaluate exactly these and put them in "
                     f"targets_json): {json.dumps(targets)}")  # fmt: skip
    else:
        lines.append("- Targets: the harness could not parse any; derive them from the request "
                     "(modal-check skill, section 4) and state them in targets_json.")  # fmt: skip
    if fixed:
        lines.append(f"- Fixed parameters (packaging envelope, enforced): {json.dumps(fixed)}")
    else:
        lines.append("- Fixed parameters: none (the whole design space is open).")
    if min_wall_mm:
        lines.append(f"- Minimum wall thickness (manufacturing, enforced): {min_wall_mm:g} mm for "
                     "base_thickness, web_thickness, rib_thickness (with ribs) and flange_width "
                     "(with a lip). FE / CAD calls below it are denied; the surrogate's DOE "
                     "ranges already respect it.")  # fmt: skip
    lines += [
        f"- Free parameters: {', '.join(free)}",
        *_baseline_lines(baseline),
        f"- Solver budget: {budget} FE calls (evaluate_design and run_modal count one each, "
        "cached or not; enforced).",
    ]
    if approve_above is not None:
        lines.append(f"- FE calls beyond {approve_above} need the engineer's approval at the "
                     "console; a refusal is final.")  # fmt: skip
    if dry_run:
        lines.append("- DRY RUN: no FE (and no CAD / mesh builds). Use nvh-surrogate only. "
                     "chosen_run_id must be null, claimed_results null / empty, report_path "
                     "null. Use status error if the targets need FE to decide, otherwise "
                     "infeasible or success based on the predictions, and say in the summary "
                     "that nothing is FE-verified.")  # fmt: skip
    return "\n".join(lines)


def _baseline_lines(baseline: dict[str, Any] | None) -> list[str]:
    """Context lines describing the start design."""
    if not baseline or baseline.get("params") is None:
        rid = (baseline or {}).get("run_id", BASELINE_RUN_ID)
        return [f"- Baseline: run {rid} (default bracket, 0.42159 kg, f1 261.54 Hz); "
                "reuse it, do not re-solve it."]  # fmt: skip
    f = baseline["frequencies_hz"]
    return [
        f"- Baseline: run {baseline['run_id']} ({baseline['name']}, NOT the default bracket): "
        f"mass {baseline['mass_kg']} kg, f1-f6 {', '.join(f'{x:g}' for x in f)} Hz. Reuse it, "
        "do not re-solve it. Use this run as baseline_run_id everywhere.",
        f"- Baseline parameters: {json.dumps(baseline['params'])}. Pass ALL parameters to "
        "evaluate_design (missing ones take default-bracket values and would change the "
        "fixed envelope).",
        f"- Mass changes are relative to this baseline: pass baseline_mass_kg="
        f"{baseline['mass_kg']} to suggest_designs; pareto_front's mass_increase_pct is "
        "relative to the default bracket (0.42159 kg), so convert it.",
    ]


def build_system_prompt(context: str, skills_dir: Path = SKILLS_DIR) -> str:
    """Role + rules, skills, sensitivity note, then the study context."""
    note = SENSITIVITY_NOTE.read_text(encoding="utf-8").strip()
    return "\n\n".join([
        ROLE,
        "# Skills",
        load_skills(skills_dir),
        f'<note name="parameter-sensitivity">\n{note}\n</note>',
        context,
    ])  # fmt: skip


def user_prompt(request: str) -> str:
    """The first user message."""
    return (f"{request}\n\nRun the study as described in the skills and finish with the "
            "structured final answer.")  # fmt: skip
