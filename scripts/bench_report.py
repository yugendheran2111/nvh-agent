"""Benchmark tables, summary and figures (no model, no FE).

    python scripts/bench_report.py

Reads the latest record of every attempt in ``runs/bench/results.jsonl``, the
tasks and the labels in ``benchmarks/ground_truth.yaml``; writes
``runs/bench/summary.json``, ``runs/bench/tables.md`` and the figures
``docs/img/bench_success_by_group.png``, ``docs/img/bench_fe_runs.png`` and
``docs/img/bench_ground_truth.png``.
"""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "bench"
IMG = REPO / "docs" / "img"


def main() -> None:
    """Summarise and plot."""
    import yaml

    import nvh_agent  # noqa: F401 - conda dirs on PATH (MKL, matplotlib)
    from benchmarks import report, runner
    from benchmarks.tasks import load_tasks

    gt = yaml.safe_load((REPO / "benchmarks" / "ground_truth.yaml").read_text(encoding="utf-8"))
    labels = gt["tasks"]
    tasks = load_tasks()
    all_records = runner.read_results(runner.RESULTS)
    records = [r for r in all_records if not r.get("tag")]
    tagged = [r for r in all_records if r.get("tag")]
    summary = report.summarise(records)
    rows = report.task_table(records, tasks, labels)
    fails = report.failures(records)
    report.write_summary(OUT / "summary.json", summary, rows, fails)
    md = report.markdown_tables(summary, rows)
    (OUT / "tables.md").write_text(md, encoding="utf-8")
    IMG.mkdir(parents=True, exist_ok=True)
    report.plot_success_by_group(summary, IMG / "bench_success_by_group.png")
    report.plot_fe_runs(rows, IMG / "bench_fe_runs.png")
    search = json.loads((OUT / "ground_truth_search.json").read_text(encoding="utf-8"))
    best_all = {n: f.get("best_all_runs") for n, f in gt.get("families", {}).items()}
    report.plot_ground_truth(search, IMG / "bench_ground_truth.png", best_all)
    if tagged:  # e.g. "after fix" runs: reported separately, never merged into the main table
        tag_rows = report.task_table(tagged, [t for t in tasks if any(
            r["task_id"] == t["id"] for r in tagged)], labels)  # fmt: skip
        tag_summary = report.summarise(tagged)
        tag_md = report.markdown_tables(tag_summary, tag_rows)
        report.write_summary(OUT / "summary_after_fix.json", tag_summary, tag_rows,
                             report.failures(tagged))  # fmt: skip
        (OUT / "tables_after_fix.md").write_text(tag_md, encoding="utf-8")
        tags = ", ".join(sorted({r["tag"] for r in tagged}))
        md += f"\n## Tagged runs ({tags})\n\n" + tag_md
    print(md)
    print(f"{len(fails)} failed or mismatched attempts:")
    for f in fails:
        print("  ", json.dumps(f))


if __name__ == "__main__":
    main()
