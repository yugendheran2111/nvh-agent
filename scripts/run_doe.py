"""DOE campaign: sample the training / hold-out sets and run them (resumable).

    python scripts/run_doe.py --set all --jobs 3 --threads 2
    python scripts/run_doe.py --set all --dry-run      # sample, plot marginals, stop

Order: sample both sets (LHS candidates -> constraint filter -> stratified
maximin, see nvh_agent.data.doe), write runs/doe/samples_<set>.json and the
marginal histograms docs/img/doe_marginals_<set>.png; run ref-000 (the
default bracket, .frd kept) and the training set; stop with exit code 3 if
more than --max-fail-pct of the training points failed; run the hold-out
set; finally re-solve ~10 training designs spanning the space (extremes of
mass, f1 and f1/mass, then maximin) with the .frd kept
(runs/doe/frd_kept.json). All other runs delete the .frd after parsing.

Workspace: the default MCP workspace (runs/mcp, override NVH_RUNS_ROOT)
with the DuckDB registry (runs/nvh.duckdb), so the agent later gets cache
hits on DOE designs. All runs at element_size 3.0 mm, 10 modes. Rerunning
the same command resumes: finished points are skipped (--retry-failed
reruns the failed ones). Console log appended to runs/doe/campaign.log.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "doe"
IMG = REPO / "docs" / "img"


def plot_marginals(points: list[dict], name: str, default: dict, path: Path) -> None:
    """Histogram of every sampled parameter after filtering and selection."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from nvh_agent.data.doe import DISCRETE, DOE_RANGES, LIP_THRESHOLD

    ink, ink2, grid, axis, blue = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#257de0"
    plt.rcParams.update(
        {
            "font.size": 8,
            "axes.edgecolor": axis,
            "axes.labelcolor": ink2,
            "axes.titlecolor": ink,
            "xtick.color": ink2,
            "ytick.color": ink2,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )
    names = [*DOE_RANGES, *DISCRETE]
    fig, axes = plt.subplots(3, 4, figsize=(11, 6.8))
    for ax, k in zip(axes.flat, names, strict=False):
        v = [p[k] for p in points]
        if k in DISCRETE:
            levels = DISCRETE[k]
            ax.bar(levels, [v.count(lv) for lv in levels], width=0.7, color=blue,
                   edgecolor="white", linewidth=2)  # fmt: skip
            ax.set_xticks(levels)
        else:
            lo, hi = DOE_RANGES[k]
            if k == "flange_width":
                n0 = v.count(0.0)
                v = [x for x in v if x > 0]
                lo = LIP_THRESHOLD
                ax.set_title(f"{k} (+{n0} without lip)", fontsize=9)
            ax.hist(v, bins=10, range=(lo, hi), color=blue, edgecolor="white", linewidth=1.5)
            ax.set_xlim(DOE_RANGES[k][0] if k != "flange_width" else 0, hi)
        if not ax.get_title():
            ax.set_title(k, fontsize=9)
        ax.axvline(default[k], color=ink, lw=1.2, ls="--")
        ax.grid(axis="y", color=grid, lw=0.6)
        ax.set_axisbelow(True)
    fig.suptitle(
        f"{name} set: marginals after constraint filter + maximin selection "
        f"(n = {len(points)}); dashed = default bracket",
        color=ink,
    )
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def failure_rate(set_name: str) -> tuple[int, int]:
    """(failed, finished) points of one set in the registry."""
    from nvh_agent import pipeline

    recs = [r for r in pipeline.open_workspace().registry.list("doe_point")]
    recs = [r for r in recs if r.get("set_name") == set_name]
    return sum(r.get("status") == "failed" for r in recs), len(recs)


def main() -> None:
    """Sample, run the sets in order with the failure gate, keep the .frd subset."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--set", choices=["train", "test", "all"], default="all")
    parser.add_argument("--n-train", type=int, default=300)
    parser.add_argument("--n-test", type=int, default=60)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=300.0, help="ccx timeout per run [s]")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--max-fail-pct", type=float, default=5.0)
    parser.add_argument("--n-frd", type=int, default=10, help="training designs keeping the .frd")
    parser.add_argument("--dry-run", action="store_true", help="sample and plot only")
    args = parser.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    from nvh_agent.cad.params import BracketParams
    from nvh_agent.data.campaign import (
        Task,
        keep_frd_for,
        pending_tasks,
        run_tasks,
        select_frd_subset,
    )
    from nvh_agent.data.doe import ELEMENT_SIZE, default_position, sample_test, sample_train

    OUT.mkdir(parents=True, exist_ok=True)
    IMG.mkdir(parents=True, exist_ok=True)
    log = (OUT / "campaign.log").open("a", encoding="utf-8")

    def say(line: str) -> None:
        print(line, flush=True)
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        log.flush()

    default = BracketParams().to_dict()
    pos = default_position(default)
    on_bound = [k for k, v in pos.items() if v["on_bound"]]
    say(f"default design inside the DOE ranges; on a bound / end level: {on_bound or 'none'}")
    (OUT / "default_position.json").write_text(json.dumps(pos, indent=1))
    samples = {}
    for name in ("train", "test"):
        sample = sample_train(args.n_train) if name == "train" else sample_test(args.n_test)
        samples[name] = sample
        summary = sample.summary()
        (OUT / f"samples_{name}.json").write_text(
            json.dumps({**summary, "points": sample.points}, indent=1)
        )
        plot_marginals(sample.points, name, default, IMG / f"doe_marginals_{name}.png")
        say(
            f"{name}: {summary['n_points']} selected of {summary['n_valid']} valid / "
            f"{summary['n_candidates']} LHS candidates "
            f"(filtered {100 * summary['rejection_rate']:.1f} %: "
            f"{summary['filtered_by_reason']}), min normalised distance "
            f"{summary['min_normalized_distance']}"
        )
    if args.dry_run:
        return

    run_kw = {
        "jobs": args.jobs,
        "threads": args.threads,
        "keep_frd": False,
        "element_size_mm": ELEMENT_SIZE,
        "n_modes": 10,
        "timeout_s": args.timeout,
        "progress": say,
    }

    def run_set(tasks: list) -> None:
        todo = pending_tasks(tasks, retry_failed=args.retry_failed)
        say(f"{len(tasks) - len(todo)} of {len(tasks)} points already finished; {len(todo)} to run")
        if todo:
            out = run_tasks(todo, **run_kw)
            say(
                f"session: {out['n_ok']} ok, {out['n_failed']} failed in {out['wall_s']:.0f} s "
                f"({out['designs_per_hour']:.1f} designs/h)"
            )

    if args.set in ("train", "all"):
        tasks = [Task("ref", 0, default, keep_frd=True)]
        tasks += [Task("train", i, p) for i, p in enumerate(samples["train"].points)]
        run_set(tasks)
        failed, done = failure_rate("train")
        pct = 100 * failed / max(done, 1)
        say(f"training set: {failed} failed of {done} ({pct:.2f} %)")
        if pct > args.max_fail_pct:
            say(f"STOP: failure rate above {args.max_fail_pct} %; hold-out set not started")
            sys.exit(3)
    if args.set in ("test", "all"):
        run_set([Task("test", i, p) for i, p in enumerate(samples["test"].points)])
        failed, done = failure_rate("test")
        say(f"hold-out set: {failed} failed of {done} ({100 * failed / max(done, 1):.2f} %)")
    if args.set in ("train", "all") and args.n_frd > 0:
        from nvh_agent import pipeline

        recs = [
            r
            for r in pipeline.open_workspace().registry.list("doe_point")
            if r.get("set_name") == "train"
        ]
        if sum(bool(r.get("frd_kept")) for r in recs) >= args.n_frd:
            say("frd subset already kept")
        else:
            ids = select_frd_subset(recs, args.n_frd)
            say(f"re-solving {len(ids)} designs with the .frd kept: {ids}")
            rows = keep_frd_for(ids, threads=5)
            (OUT / "frd_kept.json").write_text(json.dumps(rows, indent=1))
            say(
                f"frd kept; reproduced bit-identically: "
                f"{sum(r['reproduced'] for r in rows)}/{len(rows)}"
            )
    log.close()


if __name__ == "__main__":
    main()
