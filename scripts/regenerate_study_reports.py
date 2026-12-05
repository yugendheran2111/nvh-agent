"""Rewrite the harness section of study reports (no model call, no FE run).

    python scripts/regenerate_study_reports.py                  # docs/examples/agent_*
    python scripts/regenerate_study_reports.py runs/studies/study-...

The agent's summary (everything before the "Harness verification" rule) is
kept verbatim. The harness section (check table, registry target evaluation,
MAC side-effect table of modes 1-6) is recomputed with the current code from
the study's ``study.json`` and the registry. Used after the step-9 fix of the
"drop > 10 %" flag (now only on good MAC matches). The MAC tables come from
the cached runs (``sensor_modes.npz``), so nothing is solved.

For a folder under docs/examples the study.json is read from
``runs/studies/<study_id>/`` (the study id is the report's first heading); the
regenerated report is written to both places.
"""

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MARK = "\n---\n\n## Harness verification"


def regenerate(report_md: Path, study_json: Path) -> str:
    """New report text: the agent part of ``report_md`` + a fresh harness section."""
    from nvh_agent.agent.harness import harness_section
    from nvh_agent.agent.verify import Verification

    text = report_md.read_text(encoding="utf-8")
    if MARK not in text:
        raise ValueError(f"{report_md}: no harness section")
    head = text.split(MARK, 1)[0]
    study = json.loads(study_json.read_text(encoding="utf-8"))
    v = Verification(**study["verification"])
    chosen = (study.get("answer") or {}).get("chosen_run_id")
    baseline = (study.get("header") or {}).get("baseline_run_id") or "modal-0bb46087782c"
    return head.rstrip("\n") + "\n" + harness_section(v, chosen, baseline)


def main() -> None:
    """Regenerate the given study folders (default: the docs examples)."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("folders", nargs="*", type=Path)
    args = p.parse_args()
    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)

    folders = args.folders or [
        f
        for f in sorted((REPO / "docs" / "examples").glob("agent_*"))
        if (f / "report.md").is_file()
    ]
    for folder in folders:
        report = folder / "report.md"
        first = report.read_text(encoding="utf-8").splitlines()[0]
        m = re.match(r"# (study-\S+)", first)
        if not m:
            sys.exit(f"{report}: first line is not '# study-...'")
        study_dir = REPO / "runs" / "studies" / m.group(1)
        new = regenerate(report, study_dir / "study.json")
        targets = {report, study_dir / "report.md"}
        for path in targets:
            if path.is_file():
                path.write_text(new, encoding="utf-8")
        n_drop = new.count("drop > 10 %")
        print(f"{folder.name}: {m.group(1)} regenerated ({n_drop} 'drop > 10 %' flags)")


if __name__ == "__main__":
    main()
