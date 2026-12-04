"""Run the step-9 agent studies one after another (easy, band avoid, infeasible).

    python scripts/run_studies.py [--only easy] [--model claude-opus-5-5] [--auth login]
    python scripts/run_studies.py --parse-only

Each study is a full ``nvh_agent.agent.harness.run_study`` (solver budget 8,
cost cap 3 USD by default). The studies run sequentially. If a study hits a
plan usage / rate limit the script stops there (no retry) and keeps what
exists. Writes runs/studies/step9_summary.json.
"""

import argparse
import asyncio
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STUDIES = {
    "easy": "Raise f1 of the default bracket to at least 350 Hz with at most 15% added mass; "
    "packaging envelope fixed (outer dimensions and bolt pattern).",
    "band_avoid": "Keep modes 1-6 out of 1168-1427 Hz with f1 >= 260 Hz and mass <= 0 %; "
    "packaging envelope fixed (outer dimensions and bolt pattern).",
    "infeasible": "Raise f1 of the default bracket to at least 800 Hz with mass <= 0 %; "
    "packaging envelope fixed (outer dimensions and bolt pattern).",
}
KEYS = (
    "study_id", "status", "verified_status", "solver_runs", "new_solves", "tool_calls",
    "denied_calls", "turns", "usage", "cost_usd", "wall_time_s", "error", "report_path",
)  # fmt: skip


def main() -> None:
    """Parse arguments, run the studies, write the summary."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("--only", choices=list(STUDIES), action="append")
    p.add_argument("--model", default="claude-opus-5-5")
    p.add_argument("--auth", default="login", choices=("login", "api-key"))
    p.add_argument("--max-cost", type=float, default=3.0)
    p.add_argument("--solver-budget", type=int, default=8)
    p.add_argument("--parse-only", action="store_true", help="show the parsed targets and stop")
    args = p.parse_args()

    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)
    from nvh_agent.agent.config import StudyConfig
    from nvh_agent.agent.harness import run_study
    from nvh_agent.agent.request import parse_request

    names = args.only or list(STUDIES)
    for name in names:
        parsed = parse_request(STUDIES[name])
        print(f"{name}: targets {parsed.targets}, fixed {parsed.fixed}")
    if args.parse_only:
        return
    out_path = REPO / "runs" / "studies" / "step9_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    summary = json.loads(out_path.read_text()) if out_path.is_file() else {}
    for name in names:
        print(f"\n=== study {name} ===")
        cfg = StudyConfig(request=STUDIES[name], model=args.model, auth=args.auth,
                          max_cost_usd=args.max_cost, solver_budget=args.solver_budget)  # fmt: skip
        res = asyncio.run(run_study(cfg))
        summary[name] = {"request": STUDIES[name], "model": args.model, "auth": args.auth,
                         **{k: getattr(res, k) for k in KEYS}}  # fmt: skip
        out_path.write_text(json.dumps(summary, indent=1, default=str))
        if res.error and "rate limit" in res.error:
            print(f"stopping: {res.error}")
            break
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    main()
