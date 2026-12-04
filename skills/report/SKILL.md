---
name: report
description: What the engineer-facing study report must contain and how to produce the HTML report.
---

# Report: engineer-facing summary

## HTML report

- Call `generate_report(run_ids=["modal-0bb46087782c", <chosen run id>], targets=<targets>)`
  once, at the end, for the chosen design.
- Put the returned `path` into `report_path` of the final answer.
- If the study ends without any FE run (for example a dry run), leave `report_path` empty.

## Markdown summary (`summary_markdown` in the final answer)

Use only numbers from FE tool results (`evaluate_design`, `evaluate_targets`,
`compare_runs`). Label any surrogate number as "predicted". The summary must contain, in
this order:

1. **Outcome:** one line, success / not feasible / budget exhausted, with the decisive
   number (for example "f1 = 498.1 Hz >= 350 Hz at -14.9 % mass").
2. **Chosen design:** run id, and the parameter changes vs the baseline as a table
   (parameter | baseline | chosen). List only the changed parameters.
3. **FE-verified frequencies:** f1-f6 of the baseline and the chosen design, with labels.
4. **Mass:** baseline and chosen mass in kg, and the change in %.
5. **Targets:** one row per criterion with value, limit, pass/fail and margin (from the
   `evaluation` of the chosen run).
6. **Side effects on modes 1-6:** the MAC-tracked pairs (baseline mode → new mode, MAC,
   frequency shift %).
   - Flag every mode that drops by more than 10 %.
   - Flag every mode switch (`switched`) and every unmatched baseline mode.
   - Say "none" if there are none.
7. **Solver runs used:** n of budget, with the run ids, and how the surrogate predictions
   compared with FE for the target outputs (error in %).
8. **Infeasible or budget-exhausted studies only:** the best achievable value, the gap, and
   what would have to change.
9. **Limitations:** this exact line:
   "Limitations: modal analysis only - no stress, durability or manufacturability check."

Keep it short: tables over prose, no repetition.
