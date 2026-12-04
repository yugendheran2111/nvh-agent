---
name: design-change
description: Strategy for changing the bracket to meet NVH targets inside a packaging envelope - surrogate screening, FE verification, local search, stopping and infeasibility.
---

# Design change: from targets to an FE-verified design

The FE solver is the only source of results. The surrogate is a screening tool.

## a) Packaging envelope: never change fixed parameters

- The study context lists the fixed parameters and their values. The usual envelope fixes:
  - base_length 80, base_width 80 and web_height 70 mm (outer dimensions);
  - hole_count 2 and hole_diameter 8.5 mm (bolt pattern).
- Free parameters: base_thickness, web_thickness, rib_count, rib_thickness,
  rib_height_ratio, flange_width (0 = no lip) and fillet_radius.
- **Pass the fixed values explicitly in every call:**
  - `params` of `evaluate_design` and `build_design`;
  - `fixed_params` of `suggest_designs` and `pareto_front`.
- The harness denies any call that would change a fixed parameter.

## b) Screen with nvh-surrogate (free, instant)

1. MCP resources (such as `nvh://surrogate/accuracy`) cannot be read in this harness;
   the trust table in section c carries the accuracy you need.
2. `pareto_front(objective="f1", fixed_params=<envelope>)` shows the best f1 achievable at
   each mass. Do this for whichever output the target is on.
3. `suggest_designs(targets, fixed_params=<envelope>, n=5)` returns the lightest candidates
   that meet the targets with the 95 % interval as a safety margin. Use the targets from the
   study context; the default baseline mass is the reference for `mass_increase_max_pct`.
4. `predict(params)` checks a hand-made design.

## c) Trust table

| output / target | surrogate use |
|---|---|
| f1, f2, lateral_1, mass | OK for screening and ranking (hold-out error about 2-5 %) |
| f3-f6, fore_aft_2 | direction only (5-8 %) |
| web_mode, lateral_2 | do not rely on them (20-40 %); FE decides |
| any band_avoid target | FE must decide; the surrogate only proposes candidates |

## d) Verify with FE

- Run `evaluate_design(params, targets, baseline_run_id="modal-0bb46087782c")` on the top
  2-3 candidates, best first.
  - Each call costs one unit of the solver budget, about 20 s.
  - The result has the target evaluation (pass/fail and margin per criterion), the
    frequencies, the labels and the MAC comparison with the baseline.
- After each FE result, compare it with the surrogate prediction for the target outputs.
  - **If an error is above 5 %, say so** in your notes.
  - In that case, prefer an FE-guided local search: small steps on the strongest lever from
    the parameter-sensitivity note, starting from the best FE design.
  - The levers: f1 / lateral_1 → base_thickness (+), with a thin web (about 2 mm) and no
    lip. Web mode → web_thickness, rib_height_ratio, rib_count, lip. Band → move the
    offending mode out of the band with its own lever, then re-check all of modes 1-6.
- Never repeat a design that was already evaluated. The result is cached, but the call
  still counts against the budget.
- If a call is denied by the harness (budget, envelope), read the message and adapt.
  Do not retry the same call.

## e) When to stop

- **Success:** stop as soon as one FE run passes every target. Prefer the lighter design if
  two pass, and say why if you prefer another.
- **Budget:** stop when the solver budget is used. Report the best FE design and how far it
  is from the targets.
- **Infeasible:** stop when the request is infeasible (see f).

## f) Infeasibility

1. If the `pareto_front` upper bounds (`hi95`) are below the target with a clear margin
   inside the envelope and the mass allowance, the target is very likely out of reach.
2. Confirm with 1-2 FE runs of the best front points near the mass limit.
3. Then report **"not feasible within the envelope"**, with:
   - the best FE-achieved value and its run id;
   - the gap to the target;
   - what would have to change: for example a larger mass allowance (give the FE- or
     front-based value it would need), or freeing an envelope dimension (base_length or
     web_height; shorter / lower raises f1, see the sensitivity note).
4. **Never claim success without an FE pass.** A surrogate prediction is not a result.

## Final answer

Return the structured final answer the harness asks for:
- status (success / infeasible / budget_exhausted / error);
- the chosen run id (the FE run you recommend: the passing one, or the best one);
- the baseline run id;
- the targets;
- the claimed FE results of the chosen run;
- the report path (from `generate_report`);
- the engineer-facing summary in Markdown (see the report skill).
