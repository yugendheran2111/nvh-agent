"""Command line: ``nvh-agent "<request>" [options]``.

Example::

    nvh-agent "raise f1 of the default bracket to at least 350 Hz with at most 15% added
    mass, outer dimensions and bolt pattern fixed" --solver-budget 8

Exit code 0 when the study's claim was verified against the registry, 1 for a
claim mismatch or an unverifiable / failed study, 2 for usage errors.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from nvh_agent.agent import config as cfgmod
from nvh_agent.agent.config import StudyConfig


def _fix(text: str) -> tuple[str, float]:
    """``name=value`` -> (name, value)."""
    name, sep, value = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError(f"--fix needs name=value, got {text!r}")
    return name.strip(), float(value)


def build_parser() -> argparse.ArgumentParser:
    """Argument parser."""
    p = argparse.ArgumentParser(prog="nvh-agent", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("request", help="plain-language request (quote it)")
    p.add_argument(
        "--solver-budget",
        type=int,
        default=cfgmod.DEFAULT_SOLVER_BUDGET,
        help="FE calls allowed (evaluate_design + run_modal), default %(default)s",
    )
    p.add_argument("--max-turns", type=int, default=cfgmod.DEFAULT_MAX_TURNS)
    p.add_argument("--model", default=cfgmod.DEFAULT_MODEL)
    p.add_argument(
        "--effort", default=cfgmod.DEFAULT_EFFORT, choices=("low", "medium", "high", "xhigh", "max")
    )
    p.add_argument(
        "--max-cost",
        type=float,
        default=cfgmod.DEFAULT_MAX_COST_USD,
        help="hard cost cap in USD (SDK max_budget_usd), default %(default)s",
    )
    p.add_argument(
        "--approve-above",
        type=int,
        metavar="N",
        help="ask on the console before FE call N+1 (and every later one)",
    )
    p.add_argument("--dry-run", action="store_true", help="surrogate only, no FE")
    p.add_argument("--targets", help="target dict as JSON (overrides the parsed targets)")
    p.add_argument(
        "--fix",
        type=_fix,
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="fix a parameter (adds to / overrides the parsed envelope)",
    )
    p.add_argument(
        "--auth",
        choices=cfgmod.AUTH_MODES,
        default=cfgmod.DEFAULT_AUTH,
        help="login (default, personal use): your Claude Code login; every API-key variable "
        "is removed from the CLI environment. api-key: ANTHROPIC_API_KEY from env or .env, "
        "billed per token",
    )
    p.add_argument(
        "--min-wall",
        type=float,
        default=None,
        help="minimum wall thickness in mm (default: parsed from the request)",
    )
    p.add_argument("--baseline-run", default=cfgmod.BASELINE_RUN_ID,
                   help="registered run to start from (default: the default bracket); the "
                   "envelope is fixed at its values")  # fmt: skip
    p.add_argument("--study-id", help="fixed study id (default: generated)")
    p.add_argument("--no-log", action="store_true", help="do not write the DuckDB studies row")
    return p  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    """Run one study from the command line."""
    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL), see envsetup
    from nvh_agent.agent.harness import run_study

    args = build_parser().parse_args(argv)
    try:
        targets = json.loads(args.targets) if args.targets else None
    except json.JSONDecodeError as exc:
        print(f"--targets is not JSON: {exc}", file=sys.stderr)
        return 2
    cfg = StudyConfig(
        request=args.request, model=args.model, effort=args.effort,
        solver_budget=args.solver_budget, max_turns=args.max_turns, max_cost_usd=args.max_cost,
        approve_above=args.approve_above, dry_run=args.dry_run, targets=targets,
        fixed=dict(args.fix), auth=args.auth, study_id=args.study_id,
        baseline_run_id=args.baseline_run,
        min_wall_mm=args.min_wall,
    )  # fmt: skip
    try:
        cfgmod.auth_env(cfg.auth)
    except cfgmod.AuthError as exc:
        print(f"auth: {exc}", file=sys.stderr)
        return 2
    res = asyncio.run(run_study(cfg, log=not args.no_log))
    print(json.dumps({k: getattr(res, k) for k in (
        "study_id", "status", "verified_status", "solver_runs", "tool_calls", "turns",
        "cost_usd", "wall_time_s", "report_path", "error")}, indent=1))  # fmt: skip
    return 0 if res.verified_status == "verified" else 1


if __name__ == "__main__":
    sys.exit(main())
