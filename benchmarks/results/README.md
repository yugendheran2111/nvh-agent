# Benchmark records (step 10)

Copies of the measured records in `runs/bench/` (gitignored), taken after the final regrade on
2026-12-05. See `docs/benchmark.md`.

- `results.jsonl`: every attempt record, append-only. The latest record per `key` counts:
  `benchmarks.runner.read_results`.
- `results_as_run.jsonl`, `summary_as_run.json`: the state before re-labelling, graded with
  the labels set before the runs.
- `summary.json`, `tables.md`: the final summary (`scripts/bench_report.py`).
- `ground_truth_search.json`: the FE ground-truth search, per family.
- `thin_web_probe.json`: the 8-run probe of 1 mm web designs (DOE set `gtx`).
- `mesh_check.json`: the 3.0 / 2.0 / 1.5 mm mesh check of the thin-web designs.
- `summary_after_fix.json`, `tables_after_fix.md`: the after-fix runs of d3 and d4 (records
  tagged `after-fix` in `results.jsonl`), kept out of the main tables.
