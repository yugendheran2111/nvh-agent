---
name: modal-check
description: Establish the modal baseline of the bracket, know which modes matter, read mode labels and mode switches, and write targets in the format the tools accept.
---

# Modal check: baseline, modes and targets

## 1. Baseline: reuse the registered default run

- The default bracket is already solved and registered:
  - run id **`modal-0bb46087782c`** (C3D10 at 3.0 mm, steel, bolt holes fixed, 10 modes);
  - mass 0.42159 kg;
  - f1-f6 = 261.54, 479.47, 1297.32, 1574.43, 3472.90, 4323.93 Hz;
  - labels = fore_aft_1, lateral_1, fore_aft_2, torsion_z_1, fore_aft_3, lateral_2.
- **Do not re-solve the baseline.** Use the run id directly:
  - as `baseline_run_id` in `evaluate_design`, `evaluate_targets`, `compare_runs` and `generate_report`;
  - `evaluate_targets(run_id="modal-0bb46087782c", targets=..., baseline_run_id="modal-0bb46087782c")` shows how far the baseline is from the targets, at no solver cost.
- If the request names another baseline design, the study context says so. Then the
  baseline is the first `evaluate_design` call, and it counts against the solver budget.

## 2. Which modes matter

- **Mode 1 is always fore_aft_1.** It is the base flange bending between the corner and the
  bolt line, with the web rocking fore-aft. "f1" and "the first mode" mean this mode.
- **Mode 2 is lateral_1 in 96 % of designs.** It is side-to-side rocking of the web.
- **Modes 3 and up change order between designs.** Only 20 % of designs keep the default
  order over modes 1-6. Common changes:
  - torsion_z_1 comes before fore_aft_2;
  - fore_aft_3 and lateral_2 swap;
  - local_web_1 or local_base_1 appears among modes 5-6.
- **Refer to modes 3 and up by label, not by index.** The "web mode" is the first mode whose
  deformation sits mostly in the web; in the default bracket it is fore_aft_2 (mode 3).
- **Index targets (`f3_min_hz`) and band targets use the sorted spectrum.** That is what a
  customer means by "keep modes 1-6 out of a band", whatever the mode labels are.

## 3. Mode switching: how to check it

- `evaluate_design` with `baseline_run_id` returns a `comparison`: tracked mode pairs with
  MAC, frequency shift %, `switched_modes` and `unmatched_baseline_modes`.
  `compare_runs(baseline_run_id, run_id)` returns the same for two existing runs.
- **MAC >= 0.7 is a good match.**
  - A pair with `switched: true` means the two modes changed frequency order.
  - An unmatched baseline mode means its shape has no counterpart among the new modes 1-6.
    It moved above mode 6 or changed character.
- Before you reason about "f3 went up", check that mode 3 is still the same shape (label + MAC).

## 4. Target format (dict passed to the tools)

| request wording | target dict |
|---|---|
| f1 at least 350 Hz | `{"f1_min_hz": 350}` |
| at most +15 % mass vs baseline | `{"mass_increase_max_pct": 15}` (needs `baseline_run_id`) |
| no added mass | `{"mass_increase_max_pct": 0}` |
| part mass at most 0.5 kg | `{"mass_max_kg": 0.5}` |
| keep modes 1-6 out of 1168-1427 Hz | `{"band_avoid_hz": [1168, 1427], "up_to_mode": 6}` |
| first torsion mode at least 1700 Hz | `{"f_min_hz": {"mode": "torsion_z_1", "hz": 1700}}` |
| web mode at least 1400 Hz | `{"f_min_hz": {"mode": 3, "hz": 1400}}` only if the label check confirms it is the web mode; otherwise use the label |

- Limits are inclusive.
- A mode exactly on a band edge counts as inside the band, and fails.
- Combine keys in one dict. For example, case (b) of the benchmark is
  `{"band_avoid_hz": [1168, 1427], "up_to_mode": 6, "f1_min_hz": 260, "mass_increase_max_pct": 0}`.
- Use exactly the targets given in the study context (the harness parsed them from the
  request). If the context lists none, derive them from the request with this table and
  state them in the final answer.
