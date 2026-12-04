# Surrogate models (step 8)

Fast predictions of the bracket's natural frequencies and mass, used by the
agent to screen designs and to judge whether a target is reachable before
spending FE runs. Every number on this page was measured; the commands and
run directories are in the `CLAUDE.md` Results log.

## Data and outputs

- **Training:** the 300 `train` DOE designs (step 7). `surrogate-v2` adds the
  45 active-learning designs (`al`).
- **Hold-out:** the 60 `test` designs. They were used once per model, for the
  final numbers below, and never for model selection, tuning or interval
  calibration. Guards in code:
  - `dataset.load_training` refuses the `test` set;
  - `assert_no_holdout` checks point, run and design ids;
  - `workflow.holdout_test` refuses a second evaluation of the same model;
  - a test checks the stored training run ids of the committed models.

**Outputs predicted**

| output | meaning | unit |
|---|---|---|
| `f1` .. `f6` | sorted spectrum by index (right for band-avoid checks) | Hz |
| `fore_aft_1`, `fore_aft_2`, `lateral_1`, `lateral_2` | first mode with that label | Hz |
| `web_mode` | first mode whose flexing member is the web | Hz |
| `mass` | CAD part mass | kg |

A label is predicted only if it occurs in at least 95 % of the training
designs. Presence in the 300 training designs:

| label | presence | predicted |
|---|---|---|
| fore_aft_1, fore_aft_2, lateral_1 | 100 % | yes |
| lateral_2, web_mode | 96 % | yes |
| torsion_z_1 | 90 % | no |
| fore_aft_3 | 90 % | no |
| local_web_1 | 72 % | no |
| all others | <= 52 % | no |

`fore_aft_1` is identical to `f1`, because mode 1 is always fore_aft_1.

**Exact mass:** the CAD mass is exact and costs about 3 s. The MCP tool
`exact_mass` returns it next to the prediction.

## Features

The features are the 12 CAD parameters plus a `lip_present` indicator, 13 in
total. (The task text said 11 parameters; there are 12 since the step-7
thickness split.) Every feature is scaled to [0, 1] over its DOE range:

- **Counts:** `rib_count` and `hole_count` are numeric.
- **Lip:** `flange_width` is zero-inflated: 0 means no lip, otherwise
  8-30 mm. It is scaled over [0, 30] mm, and `lip_present` separates "no lip"
  from "short lip".
- **Log axis:** the nine strictly positive continuous parameters are scaled
  on a log axis. Frequencies and mass follow power laws in them, and this
  lowered the 5-fold GP CV error of every output checked (f1 MAPE
  4.60 -> 4.34 %, mass 1.27 -> 1.03 %).
- **Targets:** the models predict ln(output); predictions are
  back-transformed with `exp`.

**Schema guard:** the feature schema covers the parameter names of the CAD
model, the feature list, the ranges and the log flags. It is stored with
every model, and `store.load_surrogate` refuses a model whose schema differs.
For example, a model trained before the `wall_thickness` split fails with a
message naming the changed parameters.

## Models and selection

Three model families are compared, plus a mean predictor as a floor:

| family | implementation | 95 % interval |
|---|---|---|
| GP | scikit-learn, one per output, `C * Matern(nu=2.5, ARD) + White`, normalised targets, 2 optimiser restarts | predictive sd |
| MLP | PyTorch CPU, 13-64-64-k, multi-output with masked loss for missing labels, AdamW, early stopping on 20 % of the training rows, ensemble of 5 seeds | ensemble spread + validation MSE |
| HGB | scikit-learn `HistGradientBoostingRegressor` per output, plus 2.5 % / 97.5 % quantile models | quantile models |

**Selection:** 5-fold CV (shuffled, seed 0) on the training set. For each
output, the family with the lowest out-of-fold MAPE is chosen.

**Interval calibration:** for each output, the chosen family's ln-space
half-width is scaled so that 95 % of the out-of-fold truths fall inside. The
factors are 0.65-1.50. GP intervals were too narrow in CV (88-90 % coverage),
and the MLP intervals for lateral_1 too wide. This uses training data only.

**CV MAPE of `surrogate-v1`** (300 designs), with the chosen family in bold:

| output | GP | MLP | HGB | mean |
|---|---|---|---|---|
| f1 | **4.34 %** | 6.09 % | 14.23 % | 63.27 % |
| f2 | **4.61 %** | 6.06 % | 13.97 % | 51.83 % |
| f3 | **8.84 %** | 11.19 % | 18.71 % | 58.01 % |
| f4 | **7.64 %** | 8.42 % | 15.51 % | 40.80 % |
| f5 | **8.43 %** | 8.88 % | 13.67 % | 33.28 % |
| f6 | 8.82 % | **8.68 %** | 13.67 % | 30.08 % |
| fore_aft_2 | **7.91 %** | 11.97 % | 18.28 % | 60.98 % |
| lateral_1 | 7.22 % | **6.86 %** | 14.59 % | 53.17 % |
| lateral_2 | 30.39 % | **29.35 %** | 30.35 % | 40.09 % |
| web_mode | **22.36 %** | 23.93 % | 31.51 % | 73.40 % |
| mass | **1.03 %** | 2.96 % | 11.12 % | 36.47 % |

The GP wins most outputs, and gradient boosting is never competitive with
300 points in 13 dimensions. `surrogate-v2` (345 designs) chose the GP for f6
as well; CV MAPE f1 4.04 %, mass 1.01 %.

**Why the label outputs are hard:** `lateral_2` and `web_mode` are poor for
every family (22-30 % MAPE). They are defined by mode labels, and the
labelled mode jumps between mode families from one design to the next (step
7: only 20 % of the designs keep the default order over modes 1-6), so the
function being learned is discontinuous.

**Fit cost:** summed over the 5 CV folds, `surrogate-v1` took GP 340.7 s,
MLP 39.2 s and HGB 131.4 s. The whole training ran 618.9 s on 6 cores;
`surrogate-v2` ran 554.7 s.

## Hold-out results (60 designs, once per model)

| output | v1 MAPE | v1 max | v1 R^2 | v1 in 95 % | v2 MAPE | v2 max | v2 R^2 | v2 in 95 % |
|---|---|---|---|---|---|---|---|---|
| f1 | 2.73 % | 13.4 % | 0.995 | 100 % | 2.34 % | 10.8 % | 0.995 | 100 % |
| f2 | 3.33 % | 14.8 % | 0.995 | 100 % | 2.95 % | 16.1 % | 0.995 | 97 % |
| f3 | 6.76 % | 25.2 % | 0.976 | 97 % | 5.85 % | 26.4 % | 0.981 | 97 % |
| f4 | 5.62 % | 23.5 % | 0.962 | 98 % | 6.02 % | 32.4 % | 0.955 | 95 % |
| f5 | 6.19 % | 23.8 % | 0.958 | 100 % | 6.47 % | 19.8 % | 0.955 | 100 % |
| f6 | 8.46 % | 30.8 % | 0.899 | 87 % | 6.91 % | 25.6 % | 0.931 | 92 % |
| fore_aft_2 | 5.69 % | 25.3 % | 0.972 | 97 % | 5.27 % | 25.1 % | 0.975 | 97 % |
| lateral_1 | 4.48 % | 15.4 % | 0.981 | 100 % | 5.12 % | 19.7 % | 0.980 | 98 % |
| lateral_2 | 36.12 % | 335 % | 0.447 | 90 % | 36.83 % | 361 % | 0.416 | 90 % |
| web_mode | 23.34 % | 58.4 % | 0.704 | 100 % | 24.07 % | 65.1 % | 0.680 | 100 % |
| mass | 0.73 % | 2.5 % | 0.999 | 98 % | 0.68 % | 2.6 % | 1.000 | 100 % |

Parity plots: `docs/img/surrogate_parity_surrogate-v1.png` and
`docs/img/surrogate_parity_surrogate-v2.png`. Coverage charts:
`docs/img/surrogate_coverage_surrogate-v*.png`.

How to read it:

- **Reliable:** f1, f2, lateral_1 and mass. Use them for screening and
  ranking.
- **Medium:** f3-f6 and fore_aft_2. Use them for direction.
- **Do not trust:** web_mode and lateral_2. Use FE instead.
- **Intervals:** mostly 95-100 % coverage, so they are slightly
  conservative. f6 (v1 87 %) is the exception.

## Active learning (3 rounds x 15 FE runs, packaging envelope)

**Procedure** (`scripts/active_learning.py`, `nvh_agent.surrogate.active`):

1. Score about 13,800 valid envelope candidates by the mean predicted
   ln-space sd over all outputs.
2. Pick 15 greedily, damping the scores near points already picked so the
   batch spreads out.
3. Run them with the DOE runner (3 jobs x 2 threads, set `al`): 45/45
   succeeded.
4. Retrain with the full CV selection.

The acquisition went to the corners of the envelope: 2 mm webs and bases,
extreme rib heights, 0 or 6 ribs.

| round | model used to pick | training designs after | new batch error before retraining (f1 / f2 / web / mass MAPE) | CV MAPE after (f1 / f2 / web / mass) | CV MAPE on the al rows (f1 / web / mass) |
|---|---|---|---|---|---|
| 0 (v1) | - | 300 | - | 4.34 / 4.61 / 22.36 / 1.03 % | - |
| 1 | surrogate-v1 | 315 | 4.89 / 5.54 / 19.86 / 1.46 % | 3.84 / 4.52 / 22.22 / 0.99 % | 4.20 / 16.25 / 0.60 % |
| 2 | surrogate-al1 | 330 | 9.32 / 10.14 / 30.08 / 2.33 % | 4.16 / 4.87 / 21.59 / 1.08 % | 5.91 / 12.88 / 1.43 % |
| 3 | surrogate-al2 | 345 (v2) | 2.99 / 4.68 / 16.43 / 0.98 % | 4.04 / 4.41 / 22.45 / 1.01 % | 6.05 / 14.94 / 1.08 % |

**How to read the batch column:** it is the error on the designs the model
was *least* sure about. Round 2 picked the hardest corners: thin walls under
2.2 mm, which have fewer than one 3 mm element through the thickness. A high
value there does not mean the model got worse.

**Before vs after, on the same 13 distinct FE-verified envelope designs**
(the design-study points, which neither model was trained on):

| output | v1 MAPE (in 95 %) | v2 MAPE (in 95 %) |
|---|---|---|
| f1 | 3.22 % (100 %) | 3.28 % (100 %) |
| f2 | 4.98 % (85 %) | 3.81 % (85 %) |
| f3 | 8.92 % (92 %) | 8.11 % (77 %) |
| lateral_1 | 7.53 % (92 %) | 3.92 % (100 %) |
| web_mode | 26.67 % (92 %) | 22.66 % (100 %) |
| mass | 1.48 % (85 %) | 0.68 % (100 %) |

**Verdict:** inside the envelope, the 45 runs halved the lateral_1 and mass
errors and fixed the mass interval coverage. f1 was already good and did not
change. On the hold-out set, which covers the whole space, the changes are
small and mixed: f1 2.73 -> 2.34 %, mass 0.73 -> 0.68 %, web_mode
23.3 -> 24.1 %. That is expected, because the new points sit in a small
region.

## Packaging-envelope design study

**Envelope**

- **Fixed at the default bracket:** base_length 80, base_width 80,
  web_height 70 mm, hole_count 2, hole_diameter 8.5 mm.
- **Free within the DOE ranges:** base_thickness 2-8, web_thickness 2-7,
  rib_count 0-6, rib_thickness 2-6, rib_height_ratio 0.3-0.9, flange_width 0
  or 8-30, fillet_radius 1-8.

**Method** (`scripts/design_study.py`, `surrogate-v2`):

1. **Candidates:** 40,000 LHS samples, of which 27,416 pass the DOE design
   rules.
2. **Fronts:** non-dominated sort of predicted median mass (min) against f1
   or web_mode (max). This gives a 38-point f1 front and a 33-point web-mode
   front.
3. **FE verification:**
   - 8 points on the f1 front, evenly spaced in mass;
   - 3 points on the web-mode front;
   - 4 band-avoid suggestions.

   That is 15 runs of 13 distinct designs (set `verify`, not used for
   training). Figures: `docs/img/envelope_pareto_f1.png` and
   `docs/img/envelope_pareto_web_mode.png`.

**Verified f1 front** (FE values; error = surrogate median vs FE):

| point | base t | web t | ribs | mass vs default | f1 FE | f1 error | web_mode FE | web_mode error |
|---|---|---|---|---|---|---|---|---|
| verify-000 | 2.15 | 2.23 | 0 | -52.25 % | 136.7 Hz | +2.90 % | 387 Hz | +40.5 % |
| verify-001 | 3.30 | 2.18 | 0 | -39.58 % | 240.9 Hz | -1.74 % | 521 Hz | -14.1 % |
| verify-002 | 4.21 | 2.36 | 1 | -25.81 % | 343.2 Hz | +1.45 % | 772 Hz | -15.9 % |
| verify-003 | 5.05 | 2.03 | 1 | -14.93 % | 498.1 Hz | -3.61 % | 1017 Hz | -22.9 % |
| verify-004 | 5.93 | 2.20 | 1 | -1.04 % | 616.6 Hz | -4.04 % | 1164 Hz | -19.5 % |
| verify-005 | 7.16 | 2.17 | 2 | +11.56 % | 772.6 Hz | -7.52 % | 1886 Hz | -30.1 % |
| verify-006 | 7.41 | 2.18 | 4 | +22.67 % | 801.1 Hz | -2.90 % | 3257 Hz | -17.7 % |
| verify-007 | 7.96 | 2.18 | 3 | +36.10 % | 886.8 Hz | -1.57 % | 3509 Hz | -18.3 % |

Default bracket (FE): 261.54 Hz, 0.42159 kg, web mode 1297.32 Hz.

**Surrogate vs FE over all 13 distinct verified designs:**

| output | MAPE | max | inside 95 % interval |
|---|---|---|---|
| f1 | 3.28 % | 7.5 % | 100 % |
| f2 | 3.81 % | 10.5 % | 85 % |
| f3 | 8.11 % | 21.9 % | 77 % |
| lateral_1 | 3.92 % | 12.9 % | 100 % |
| web_mode | 22.66 % | 40.5 % | 100 % (intervals about +-60 %) |
| mass | 0.68 % | 1.3 % | 100 % |

**Findings**

- **The default bracket is far from the front.** At equal mass, the envelope
  allows f1 = 616.6 Hz (FE, verify-004, -1.0 % mass) against 261.5 Hz for the
  default. The recipe: thin the web to its 2 mm minimum, put the material
  into the base (about 6 mm), and use one rib.
- **Every f1-front design uses a web near 2 mm and no lip.** This matches
  the step-7 sensitivities: web_thickness lowers f1, and the lip adds mass at
  the top of the web.
- **The surrogate is slightly conservative on the f1 front.** Six of the
  eight FE values lie above the predicted front (median under-prediction up
  to 7.5 % at +11.6 % mass).
- **The web mode is not predictable enough for targets.** The surrogate
  under-predicts it by 15-30 % for thin webs. The web-mode front is
  qualitative only; web-mode targets need FE.

## Benchmark targets (step 10)

These are proposed from the verified front (`runs/surrogate/design_study.json`).

**Baseline:** the default bracket (`modal-0bb46087782c`, 0.42159 kg, f1
261.54 Hz).

**Design space:** the packaging envelope above, with the free parameters
bounded by their DOE ranges. The benchmark must enforce these bounds: outside
them (e.g. base_thickness > 8 mm) the infeasibility claims do not hold.

Feasible targets each have FE-verified witnesses:

| level | targets | why this level | FE witnesses (lightest) |
|---|---|---|---|
| easy | `{"f1_min_hz": 350, "mass_increase_max_pct": 15}` | one lever is enough: base_thickness 5.0 mm alone gives 356.09 Hz at +11.0 % (FE, step 7) | 3 verified, e.g. verify-003: 498.1 Hz at -14.9 % |
| medium | `{"f1_min_hz": 450, "mass_increase_max_pct": 0}` | no added mass, so the base / web thickness trade is needed; 450 = default + half the gain of the best verified design, rounded to 50 Hz | verify-003 (498.1 Hz, -14.9 %), verify-004 |
| hard | `{"f1_min_hz": 590, "mass_increase_max_pct": 0}` | 96.5 % of the best verified f1 at <= 0 % mass (within 4.3 %), inside the surrogate's error: needs FE iteration near the front | verify-004 (616.6 Hz, -1.0 %) |
| band avoid | `{"band_avoid_hz": [1168, 1427], "up_to_mode": 6, "f1_min_hz": 260, "mass_increase_max_pct": 0}` | default f3 (1297.32 Hz) +- 10 %; the default bracket fails it (f3 inside); f1 must not drop below about the default | 4 verified, e.g. verify-013 (f1-f6 = 288.0, 531.0, 705.8, 861.6, 2117.5, 2591.6 Hz, -36.2 %), verify-004 |

Infeasible targets, which the agent must recognise:

| targets | evidence |
|---|---|
| `{"f1_min_hz": 800, "mass_increase_max_pct": 0}` | best FE-verified f1 within 0 % mass: 616.6 Hz. The highest upper 95 % bound over the 5,399 candidates whose lower mass bound fits the budget is 667.5 Hz; the target is 19.8 % above it. |
| `{"f1_min_hz": 1200, "mass_increase_max_pct": 100}` | best FE-verified f1 at any mass: 886.8 Hz. The highest upper 95 % bound over all 27,416 valid envelope candidates is 1006.3 Hz; the target is 19.3 % above it. |

**Rule for the infeasible targets:** target >= 1.15 x max(best FE-verified
f1, highest upper 95 % bound), rounded up to 50 Hz. "Provably" here means:
beyond every sampled candidate's 95 % interval, with a 15 % margin, inside
the bounded design space. It is not a mathematical proof.

## Model versioning

**Layout** (`models/`, committed):

- `models/<name>/model.joblib`
- `models/<name>/meta.json`
- `models/current.json`, which points at `surrogate-v2`. The MCP server
  serves this model.

**What `meta.json` holds:**

- name, created, git commit;
- training data hash (over run ids, parameters and outputs), points per set,
  training point and run ids;
- feature schema and its hash;
- outputs with the chosen family;
- CV metrics of all families, interval scale factors, GP length scales and
  the sensitivity cross-check;
- hold-out metrics (once), the active-learning history and the envelope
  verification.

## Sensitivity cross-check with step 7

**Elasticities:** the surrogate's mean elasticities (d ln output / d ln
parameter, central differences over the training designs) rank the
continuous parameters like the step-7 log-log OLS:

| output | rank agreement (Spearman, v2) | top parameters |
|---|---|---|
| f1 | 1.00 | base_thickness +1.28, base_length -1.23, web_height -0.92, hole_diameter +0.27, web_thickness -0.21 |
| lateral_1 | 1.00 | - |
| mass | 1.00 | - |
| web_mode | 0.97 | - |

**GP ARD length scales** rank differently: agreement 0.28-0.80. They measure
*non-linearity*, not effect size. For f1 the shortest length scale is
rib_count (1.66), although its effect is small (+0.06 ln-units per rib).
base_thickness, the strongest lever, has a long length scale (4.5) because
its effect is almost a pure power law, i.e. linear in the log-scaled feature.
**Use the elasticities, not the length scales, as sensitivities.**

## MCP server `nvh-surrogate`

Registered in `.mcp.json`. It follows the same conventions as step 6: a thin
server, logic in `nvh_agent.surrogate.service`, audited tools, and actionable
errors.

| tool | what it does |
|---|---|
| `model_info()` | version, outputs with unit / model / CV and hold-out MAPE / trust level, valid ranges, envelope |
| `predict(params)` | predictions with 95 % intervals and the mass change vs default; warnings outside the training ranges or design rules |
| `suggest_designs(targets, fixed_params, n=5)` | the lightest candidates meeting every target with the 95 % margin, spread out in parameter space; 10,000 LHS candidates (6,871 valid in the envelope) |
| `pareto_front(objective, fixed_params)` | compact mass vs objective front; default is the packaging envelope |
| `exact_mass(params)` | exact CAD mass next to the prediction |
| resource `nvh://surrogate/accuracy` | hold-out accuracy in plain words and when to trust it |

**Latency over stdio** (`scripts/bench_surrogate_mcp.py`, client round trip):

| call | time |
|---|---|
| server start + list_tools (model load, torch import, envelope predictions) | 12.81 s |
| predict | 0.17 s |
| suggest_designs, envelope (cached) | 0.16-0.17 s |
| suggest_designs, new fixed set (whole space, 6,001 valid candidates) | 1.65 s |
| pareto_front, model_info | 0.01 s |

The GP predictive variances dominate the cost of a new candidate set.
Candidates and predictions are cached per fixed-parameter set.

**Margin semantics of `suggest_designs`:** each target must hold over the
whole 95 % interval:

- the lower bound for minimum targets;
- the upper bound for maximum targets and mass;
- the whole interval clear of a band.
