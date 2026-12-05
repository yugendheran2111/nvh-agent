"""Run the step-10 benchmark (sequential, resumable).

    python scripts/run_benchmark.py --baseline                     # scripted optimiser, groups a-e
    python scripts/run_benchmark.py --list                         # attempts still to run
    python scripts/run_benchmark.py --resume                       # agent studies, both models
    python scripts/run_benchmark.py --resume --models claude-sonnet-5-5 --only a1-easy

Agent studies use ``--auth login`` only (subscription login; every API-key
variable is removed from the CLI environment by the harness). Each attempt is
one harness study (``runs/studies/bench-...``) graded by
``benchmarks.checker``; records go to ``runs/bench/results.jsonl``. A plan
usage / rate limit stops the series immediately; rerun with ``--resume``
later to continue where it stopped.
"""

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")


def main() -> None:
    """Parse arguments and run."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    p.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--only", nargs="+", help="task ids")
    p.add_argument("--groups", nargs="+", help="task groups (a-f)")
    p.add_argument("--resume", action="store_true", help="skip completed attempts")
    p.add_argument("--max-cost", type=float, default=3.0, help="per-study SDK cost cap (USD)")
    p.add_argument("--max-studies", type=int, help="stop after this many agent studies")
    p.add_argument("--baseline", action="store_true", help="run the scripted optimiser instead")
    p.add_argument("--list", action="store_true", help="show pending attempts and stop")
    p.add_argument(
        "--regrade",
        action="store_true",
        help="grade the finished agent studies again from study.json (no model, no FE)",
    )
    p.add_argument("--results", type=Path, default=None)
    p.add_argument(
        "--tag",
        default=None,
        help='label stored in every new record, e.g. "after-fix" (reported separately)',
    )
    args = p.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import yaml

    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL)
    from benchmarks import runner
    from benchmarks.tasks import load_tasks
    from nvh_agent.agent.verify import registry_access

    results = args.results or runner.RESULTS
    gt = yaml.safe_load((REPO / "benchmarks" / "ground_truth.yaml").read_text(encoding="utf-8"))
    labels = gt.get("tasks", {})
    tasks = [t for t in load_tasks() if (not args.only or t["id"] in args.only)
             and (not args.groups or t["group"] in args.groups)]  # fmt: skip
    missing = [t["id"] for t in tasks if t["id"] not in labels]
    if missing:
        sys.exit(f"tasks without a ground-truth label (run bench_ground_truth.py --label): "
                 f"{missing}")  # fmt: skip
    by_id = {t["id"]: t for t in tasks}
    access = registry_access()

    if args.regrade:
        for rec in runner.read_results(results):
            if rec["task_id"] not in by_id:
                continue
            regrade = (runner.regrade_baseline_record if rec["model"] == runner.BASELINE_MODEL
                       else runner.regrade_agent_record)  # fmt: skip
            new = regrade(rec, by_id[rec["task_id"]], labels[rec["task_id"]], access)
            runner.append_result(new, results)
            g = new["grade"]
            print(f"{rec['key']:<44} success {g['success']} ({g['reason']})")
        return

    if args.baseline:
        from benchmarks.baseline_optimizer import registry_tools

        tools = registry_tools()
        for t in tasks:
            if t["group"] == "f":
                print(f"{t['id']}: skipped (the optimiser does not read requests)")
                continue
            rec = runner.run_baseline_attempt(t, labels[t["id"]], tools, access)
            runner.append_result(rec, results)
            g = rec["grade"]
            print(f"{t['id']:<26} {rec['status']:<17} FE {rec['fe_runs']}  success "
                  f"{g['success']}  ({g['reason']})")  # fmt: skip
        return

    keys = runner.pending(runner.plan(tasks, args.models, args.reps),
                          runner.read_results(results), args.resume)  # fmt: skip
    keys = [k for k in keys if k.model != runner.BASELINE_MODEL]
    print(f"{len(keys)} agent studies pending")
    if args.list:
        for k in keys:
            print("  ", k.as_id())
        return
    from nvh_agent.agent.harness import run_study

    for n, k in enumerate(keys, 1):
        if args.max_studies and n > args.max_studies:
            print(f"stopping after --max-studies {args.max_studies}")
            break
        print(f"\n=== [{n}/{len(keys)}] {k.as_id()} ===", flush=True)
        rec = runner.run_agent_attempt(by_id[k.task_id], labels[k.task_id], k, args.max_cost,
                                       run_study, access)  # fmt: skip
        if args.tag:
            rec["tag"] = args.tag
        runner.append_result(rec, results)
        g = rec["grade"]
        print(f"-> {rec['status']} / {g['verified_status']}, success {g['success']} "
              f"({g['reason']}), FE {rec['fe_runs']}, turns {rec['turns']}, "
              f"cost {rec['cost_usd']}, {rec['wall_time_s']} s", flush=True)  # fmt: skip
        if rec["error"] and "rate limit" in rec["error"]:
            print(f"stopping: {rec['error']}. Resume later with --resume.")
            break


if __name__ == "__main__":
    main()
