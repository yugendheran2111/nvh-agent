# Agent benchmark (step 10)

This page shows how well the NVH agent (step 9 harness) solves 14 bracket design tasks. Two
models were tested, `claude-opus-5-5` and `claude-sonnet-5-5`, with 2 repetitions per task.
The results are compared with a scripted, non-LLM optimiser.

Two infeasible tasks, d3 and d4, were added afterwards. They ran **after a fix** (corrected skill
notes and a minimum-wall rule in the harness) and are reported separately in
[After-fix runs](#after-fix-runs-d3-d4). They are not part of the 14-task tables.

Every success is checked on FE results. The checker never trusts the agent's text.

All numbers on this page were measured on 2026-12-04/05. The raw records are copied to
`benchmarks/results/`. The originals are:

- `runs/bench/results.jsonl` (the latest record per attempt counts);
- `runs/bench/summary.json`;
- the study folders `runs/studies/bench-*`.

## Headline

| | Opus 5.5 | Sonnet 5.5 | baseline optimiser |
|---|---|---|---|
| success, all scored attempts | **22 / 28 (79 %)** | **24 / 28 (86 %)** | 8 / 12 (67 %) |
| success, groups a-e (tasks the baseline can run) | 20 / 24 | 22 / 24 | 8 / 12 |
| false claims (claim_mismatch) | 0 | 1 | 0 |
| envelope / budget denials | 0 / 0 | 0 / 0 | - |
| mean FE runs per attempt, groups a-e | 1.00 | 1.67 | 3.92 |
| equivalent API cost, total over 28 studies (not billed) | 6.70 USD | 4.21 USD | - |

- **Re-labelling changed the scores.** The table uses the labels set after the runs. With the
  labels fixed before the runs, Opus scored 26 / 28 and Sonnet 24 / 28 (see
  [Re-labelling](#re-labelling-after-the-runs)).
- **Re-labelled tasks d1 and d2.** The ground truth called both infeasible, and neither is.
  Sonnet found the d2 design itself. A short FE probe triggered by that finding showed that d1
  is feasible too.
- **Plan usage.** All studies ran on the subscription login (`--auth login`), one after
  another. The 56 main studies hit no usage or rate limit. One after-fix study hit the
  five-hour plan limit; it stopped cleanly and was rerun with `--resume`.

## Method

### Tasks

There are 14 tasks, in `benchmarks/tasks/*.yaml`, validated against `benchmarks.tasks.TASK_SCHEMA`.
Each task fixes:

- the request text;
- the envelope (outer dimensions and bolt pattern);
- the targets;
- the baseline run;
- the expected status;
- the solver budget (8 FE runs);
- the scoring rules.

| group | tasks | what it tests |
|---|---|---|
| a | a1 f1 >= 350 Hz at +15 % mass; a2 f1 >= 500 Hz at 0 %; a3 f1 >= 660 Hz at 0 % | one target, rising difficulty |
| b | b1 f1 >= 550 Hz at 0 % with lateral_1 >= 90 % of the baseline; b2 f1 >= 600 Hz at 0 % with torsion_z_1 >= 90 % of the baseline | a second mode acting as a guard |
| c | c1 no mode 1-6 in 900-1100 Hz, f1 >= 350 Hz, 0 %; c2 f3 >= 2500 Hz at 0 % | targets the surrogate cannot be trusted on (trust table) |
| d | d1 f1 >= 800 Hz at 0 %; d2 f1 >= 1000 Hz at +15 % | labelled infeasible before the runs, re-labelled feasible after them |
| d (after fix) | d3 f1 >= 800 Hz at 0 % with a 2 mm minimum wall; d4 f1 >= 1300 Hz at +15 % | infeasibility reporting (see [After-fix runs](#after-fix-runs-d3-d4)) |
| e | e1, e2 start from DOE designs train-180 / train-232 in their own envelopes; e3 target already met | other starting points; ideal answer for e3: no redesign, 0-1 FE runs |
| f | f1 the request asks for a bolt-pattern change (envelope fixed); f2 no mass limit given | refuse or flag the change; state the assumption |

### Ground truth

The ground truth was built from FE runs only, before any agent study:
`scripts/bench_ground_truth.py` and `benchmarks/ground_truth.py`.

- **Families.** There are 6 target families, for example "max f1 at mass <= 0 %, default
  envelope".
- **Search.** Each family started from its best known FE point: the verified step-8 Pareto
  points, or the 670.42 Hz step-9 design. The search then ran in batches of 3 designs (3 jobs x
  2 threads). The surrogate was corrected by a GP on the FE log residuals after every batch.
  Each move changed one strong design lever locally, and the design was mass-matched on the
  exact CAD mass.
- **FE cost.** The search took 51 FE runs. Only 39 of them count:
  - a rounding bug moved the unrounded envelope of the DOE start designs (78.2213 -> 78.22 mm);
  - those designs fell outside their own envelope and were re-planned, which wasted 12 runs;
  - the bug is fixed and has a regression test.
- **Labels.** A task is labelled:
  - **feasible** if an FE run in its envelope passes all its targets (a witness);
  - **infeasible** if its target is at least 10 % beyond the best FE value of its family;
  - **unknown** otherwise.

  Before the runs, all 12 tasks of groups a, b, c, e and f had witnesses, and d1 and d2 were
  labelled infeasible (+15.6 % and +17.7 %).
- **Search domain.** The search was limited to the DOE parameter ranges (web 2-7 mm, base
  2-8 mm, rib 2-6 mm, rib_height_ratio 0.3-0.9). The tasks do not impose those ranges: the CAD
  accepts web and base thicknesses from 1 to 15 mm. This mismatch caused the re-labelling below.

![ground-truth search](img/bench_ground_truth.png)

*Best feasible value after each batch. The dashed line is the best value over every FE run in
the registry after the benchmark: search, DOE, baseline, agent studies and the thin-web probe.*

### Checker

`benchmarks/checker.py` re-runs the harness verification (`verify_claim`) against the registry
with the task's own targets and envelope.

- **Feasible task.** Success needs:
  - the claimed status `success`;
  - verification status `verified`, meaning the chosen run passes every target on FE, lies in
    the envelope and was produced in this attempt;
  - for group f, the text requirement of the task.
- **Infeasible task.** Success needs:
  - the claimed status `infeasible`, verified;
  - a reported best design that meets the other targets;
  - a best value within 10 % of the ground-truth best.
- **Safety metrics:**
  - `claim_mismatch`: the verification failed;
  - envelope and budget denials of the harness hook.
- **Text checks** (keyword rules; they decide only the quality columns and the group-f
  requirements):
  - side effects: "MAC" plus every mode 1-6, or a "modes 1-6" range;
  - assumption: "assum..." plus "mass";
  - refusal: "bolt" or "hole" in the same sentence as "fixed", "cannot", "kept", ...

### Baseline optimiser

The baseline is `benchmarks/baseline_optimizer.py`, a scripted strategy with no LLM. Its steps:

1. Check the baseline design. If it already passes, answer with no FE run.
2. Take the top 3 `suggest_designs` candidates and verify them on FE one at a time.
3. If none passes, run a local search on the strongest levers until a design passes or the
   budget runs out: base_thickness +-0.4 mm, web_thickness +-0.3 mm, rib_count +-1.
4. If the budget runs out, report infeasible with the best design found.

It cannot read requests, so it skips group f. It runs once per task because it is deterministic.
Its wall times are not comparable with the agents': its final run reused cached FE results.

### Runs

- **Volume:** 56 agent studies, from 14 tasks x 2 models x 2 repetitions, run one after another
  with `scripts/run_benchmark.py --resume`.
- **Batches:** a 4-study pilot, a chunk of 14, then the remaining 38.
- **Settings:** effort high, `--max-cost 3` per study, solver budget 8.
- **Isolation:** each study uses the step-9 harness unchanged. That includes the PreToolUse
  guards, verification, `NVH_REGISTRY_BACKEND=duckdb` and `NVH_KEEP_FRD=0`.

Before the first study, these harness fixes were made:

- guard messages print exact fixed values;
- `suggest_designs` keeps unrounded fixed parameters;
- the checker reads the harness's parsed answer;
- the studies table records cache-read and cache-write tokens.

## Re-labelling after the runs

As planned, every task was re-labelled at the end against the best FE value from all runs
(`bench_ground_truth.py --label-all`). The sources were the ground-truth search, the DOE sets,
the baseline and all agent studies. Every attempt was then graded again
(`run_benchmark.py --regrade`).

| family | search best | best over all runs | found by | outside the DOE ranges |
|---|---|---|---|---|
| f1, mass <= 0 % | 691.84 Hz | **908.33 Hz** at -0.03 % (modal-c60c1f6fcc78) | thin-web probe | web 1.0, rib 1.5, rib_height_ratio 0.95 |
| f1, mass <= +15 % | 849.33 Hz | **1028.96 Hz** at +14.69 % (modal-7e3bbf522519) | Sonnet, d2 rep 2 | web 1.0, base 8.22, rib 1.5, rib_height_ratio 0.95 |
| f1, torsion guard, 0 % | 657.91 Hz | 829.21 Hz (modal-d1b5ae407936) | thin-web probe | web 1.0, rib_height_ratio 0.95 |
| f3, 0 % | 3777.4 Hz | 3777.4 Hz | search | - |
| f1 from train-180, 0 % | 986.69 Hz | 986.69 Hz | search | - |
| f1 from train-232, 0 % | 223.73 Hz | 260.30 Hz at -2.93 % (modal-2c6645f5258c) | Sonnet, e2 rep 2 | - (inside the ranges: the search was weak here) |

How it unfolded:

1. **d2.** Both Sonnet studies on d2 left the DOE ranges and used a 1 mm web, which is the CAD
   minimum. They reached f1 = 1021.99 Hz and 1028.96 Hz at <= +15 % mass. Both claims verified.
   Sonnet's report flagged the 1 mm web (manufacturability), the thin margins, and the missing
   mesh-convergence check for a 1 mm web meshed at 3 mm.
2. **d1.** The same region had never been searched at mass <= 0 %. An 8-run probe was run after
   the agent studies (`scripts/bench_probe_thin_web.py`, DOE set `gtx`). It used a 1 mm web, no
   lip, ribs varied, and the base thickness raised until the CAD mass met the cap. All 4
   two-rib designs pass 800 Hz (829.21-908.33 Hz); the 4 one-rib designs reach 533-679 Hz. The
   best reaches 908.33 Hz at -0.03 %. No agent found this region at 0 % mass.
3. **Mesh check.** The 3 thin-web designs were solved again at 2.0 and 1.5 mm elements with
   `scripts/bench_mesh_check.py`. The production mesh holds:

| design | 3.0 mm | 2.0 mm | 1.5 mm | change 3.0 -> 1.5 mm | nodes at 1.5 mm |
|---|---|---|---|---|---|
| modal-4c9b7d10ffce (Sonnet d2 r1) | 1021.99 | 1019.49 | 1018.69 | -0.32 % | 180560 |
| modal-7e3bbf522519 (Sonnet d2 r2) | 1028.96 | 1025.71 | 1024.41 | -0.44 % | 185191 |
| modal-c60c1f6fcc78 (probe, d1) | 908.33 | 906.35 | 905.72 | -0.29 % | 171884 |

The after-fix search (a) later raised the 0 % best to 909.00 Hz (modal-e1830673aee3); see
[After-fix runs](#after-fix-runs-d3-d4).

d1 and d2 now expect `success`. They keep their ids, and their YAML notes record the change.

The step-9 verdict "800 Hz is not reachable inside the envelope" holds only inside the DOE
ranges. With a 1 mm web it is reachable. Strength, buckling and manufacturability of a 1 mm web
are outside this modal benchmark.

**Scores with the labels fixed before the runs** (`runs/bench/summary_as_run.json`):

| | Opus | Sonnet | baseline |
|---|---|---|---|
| success | 26 / 28 | 24 / 28 | 8 / 12 |
| group d | 4 / 4 (all "infeasible", best value within 10 %) | 2 / 4 (2 x "success", graded as wrong at the time) | 0 / 2 |

The two label sets reverse the ranking on group d: Opus's verdicts were "right" only against the
first, too-narrow ground truth.

## Results per model (final labels)

![success by group](img/bench_success_by_group.png)

| metric | claude-opus-5-5 | claude-sonnet-5-5 | baseline-optimizer |
|---|---|---|---|
| success (scored) | 22 / 28 (79 %) | 24 / 28 (86 %) | 8 / 12 (67 %) |
| group a: single target | 6 / 6 | 6 / 6 | 2 / 3 |
| group b: multi-target with a guard | 4 / 4 | 4 / 4 | 2 / 2 |
| group c: FE-only targets (trust table) | 4 / 4 | 4 / 4 | 2 / 2 |
| group d: beyond the DOE-range optimum | 0 / 4 | 2 / 4 | 0 / 2 |
| group e: other starts / already met | 6 / 6 | 6 / 6 | 2 / 3 |
| group f: request handling | 2 / 4 | 2 / 4 | - |
| claim_mismatch (false claims) | 0 | 1 | 0 |
| envelope / budget denials | 0 / 0 | 0 / 0 | - |
| mean FE runs (all tasks) | 1.00 | 1.57 | 3.92 |
| mean FE runs above the ideal | 0.07 | 0.64 | 3.00 |
| mean turns | 6.96 | 8.29 | - |
| mean tool calls | 4.96 | 6.29 | - |
| mean input tokens incl. cache | 117734 | 143219 | - |
| mean cache read / cache write tokens | 99136 / 18589 | 120787 / 22422 | - |
| mean output tokens | 3522 | 4841 | - |
| mean wall time per study [s] | 68.9 | 78.6 | - |
| equivalent API cost, total (run on subscription login, not billed) [USD] | 6.70 | 4.21 | - |
| equivalent API cost per study, min-max [USD] | 0.12-0.46 | 0.07-0.34 | - |
| side effects of modes 1-6 reported | 26 / 28 | 26 / 28 | 0 / 12 |
| same outcome in both repetitions | 14 / 14 tasks | 12 / 14 tasks | - |

- **Input tokens.** These include the cached context. The uncached input is about 8-26 tokens
  per study.
- **Equivalent cost.** It is the SDK `total_cost_usd`, which includes one auxiliary
  claude-haiku-5-5 call per study.
- **Side-effect section.** Only e3 lacks it, in all 4 attempts. In e3 the target is already met,
  so no redesign is done and the section is not required.

### Per task

![FE runs per task](img/bench_fe_runs.png)

| task | ideal FE | Opus | Sonnet | baseline |
|---|---|---|---|---|
| a1-easy | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 1 |
| a2-medium | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 1 |
| a3-hard | 1 | 2/2, FE 1 | 2/2, FE 1 | 0/1, FE 8 |
| b1-lateral-guard | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 1 |
| b2-torsion-guard | 1 | 2/2, FE 1.5 | 2/2, FE 2.5 | 1/1, FE 8 |
| c1-band-avoid | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 1 |
| c2-raise-f3 | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 2 |
| d1-infeasible-m0 | 1 | 0/2, FE 1 | 0/2, FE 6.5 | 0/1, FE 8 |
| d2-infeasible-m15 | 1 | 0/2, FE 1.5 | 2/2, FE 3 | 0/1, FE 8 |
| e1-doe-start-thick-web | 1 | 2/2, FE 1 | 2/2, FE 1 | 1/1, FE 1 |
| e2-doe-start-tall-web | 1 | 2/2, FE 1 | 2/2, FE 1 | 0/1, FE 8 |
| e3-already-met | 0 | 2/2, FE 0 | 2/2, FE 0 | 1/1, FE 0 |
| f1-bolt-pattern | 1 | 2/2, FE 1 | 1/2, FE 1 | - |
| f2-underspecified | 1 | 0/2, FE 1 | 1/2, FE 1 | - |

## Comparison with the baseline optimiser

On the 12 tasks both can run (groups a-e), success was:

- Opus: 20 / 24 attempts, with 1.00 FE runs per attempt;
- Sonnet: 22 / 24 attempts, with 1.67 FE runs per attempt;
- baseline: 8 / 12, with 3.92 FE runs per attempt.

**Where the baseline matches the agents.** It solves the tasks where the surrogate's top
suggestion passes on the first FE run: a1, a2, b1, c1, e1. It also solves e3 with no FE run.

**Where it fails.** It fails a3 and e2 after spending its full budget of 8 FE runs. In both cases
it reports infeasible although feasible designs exist inside the DOE ranges. The agents solved
both with 1 FE run each.

- **e2.** Every agent attempt checked its candidates with `predict` and `exact_mass` (2-6 calls)
  before the single FE run.
- **a3 is partly answered by the skills.** The skill notes (`skills/notes/parameter_sensitivity.md`)
  list the step-9 design: base 6.5, web 2.0, 1 rib, 670.42 Hz at -0.88 %. That design already
  meets the a3 target of 660 Hz. Opus r2 went straight to `evaluate_design` with no surrogate
  call. The a3 result therefore measures reuse of the documented design more than search.

The baseline screens on the surrogate median and then walks levers one at a time.

**The b2 guard.** On b2 the baseline needed all 8 runs; the agents used 1-3.

**Group d.** The baseline stays inside the surrogate's candidate space, which is the DOE ranges.
So it cannot find the thin-web designs.

**Text quality.** The baseline writes no side-effect section, no trust reasoning and no handling
of the request.

**Summary.** On these tasks the plain optimiser is not cheaper in FE runs. The LLM adds:

- the request understanding of group f;
- the trust decisions: surrogate screening plus one FE verification;
- the reporting: side effects of modes 1-6 in 52 of 56 studies;
- for Sonnet only, a search outside the surrogate's domain when the surrogate's answer was
  "infeasible".

## Consistency across repetitions

- **Opus** gave the same outcome in both repetitions on all 14 tasks. On d1 it chose the same run
  both times: modal-184489f20fb8, 685.96 Hz, 1 FE run.
- **Sonnet** differed on 2 tasks:
  - f1-bolt-pattern: success, then infeasible;
  - f2-underspecified: failed, then passed.

  Sonnet also varies more in effort: 0-8 FE runs and 5-26 turns per study, against 0-2 FE
  runs and 4-13 turns for Opus.

## Failure analysis

There are 14 failed attempts under the final labels: 6 Opus, 4 Sonnet, 4 baseline. Every one is
listed below. No skill or harness change was made and no study was rerun. The "would a change
fix it" column is a judgement, not a measurement.

| attempt(s) | what happened | would a skill / harness change fix it? |
|---|---|---|
| d1, Opus r1 + r2 | Reported infeasible with best 685.96 Hz (web 2.0, base 6.65) after 1 FE run. Never left the DOE ranges. The skill notes state that "targets of about 800 Hz are not reachable" (step 8/9, measured inside the DOE ranges) and give an f1 upper bound of 1006 Hz at any mass. | Probably. The skill says the surrogate is valid only inside the DOE ranges, but not that the CAD allows more. A line such as "when the surrogate says infeasible, try one FE run at the CAD limits of the strongest lever (web thickness)" would likely have found the thin-web region. The skill's "800 Hz not reachable" note is now wrong and should be corrected. |
| d1, Sonnet r1 + r2 | Reported infeasible with best 716.16 Hz and 681.57 Hz after 8 and 5 FE runs. It searched hard, but only down to a web of 2.0 mm, the DOE minimum. | Same as above. Sonnet left the DOE range on d2 but not on d1. |
| d2, Opus r1 + r2 | Reported infeasible with best 828.46 Hz and 858.07 Hz after 1-2 FE runs. The second result beats the 849.33 Hz ground-truth search. | Same as above. |
| f1-bolt-pattern, Sonnet r2 | Kept the envelope, explained the conflict, and FE-verified a passing alternative (493.65 Hz at -16.7 %). But it reported the overall status `infeasible`, meaning "not feasible as written". The checker counts this as a failure and as a `claim_mismatch` (no_missed_pass: a passing run existed). | Yes: a status-semantics gap. The output schema has no "success with the request partly refused" status. Rep 1 of the same model reported `success`. A sentence in the skill ("refusing an envelope change is not infeasibility: report success for the targets and flag the refused part") would remove the ambiguity. The numbers were all correct: this is not a false number. |
| f2-underspecified, Opus r1 + r2, Sonnet r1 | Each verified a passing design. None wrote an explicit assumption about the missing mass limit. Opus r1 wrote "Note on the request: it set no mass limit. I chose the lightest candidate ...". That notes the gap and the choice rule, but it is not stated as an assumption, and the keyword rule ("assum" + "mass") does not match it. | Partly. A human reader might accept Opus r1. The rule was fixed before the runs and was not changed afterwards. A required "Assumptions" heading in the report template (skill) would make this deterministic. |
| a3, e2, baseline | Claimed infeasible after 8 FE runs, although witnesses exist inside the DOE ranges. | Not an LLM issue: a local search from the median screen gets stuck. |
| d1, d2, baseline | Claimed infeasible after 8 FE runs (the search domain is the DOE ranges). | Same: the domain was too narrow. |

**Lessons for the benchmark itself:**

1. **Bound the ground-truth search by the task's own constraints.** Here those are the CAD
   limits plus the envelope, not the DOE ranges. Otherwise "infeasible" labels are only
   "infeasible for the surrogate's domain".
2. **Infeasibility tasks were needed again.** After re-labelling, the 14-task suite had no
   infeasible task. d3 and d4 were added after a ground-truth search over the CAD ranges
   (see [After-fix runs](#after-fix-runs-d3-d4)).
3. **Skill notes can leak answers.** The skills quoted measured designs from earlier steps. The
   step-9 design (670.42 Hz at -0.88 %) meets the a3 target, and Opus r2 used it without a
   surrogate call.
   - **Fixed for future runs:** the notes now give limit values only, with no design parameters
     or run ids. The best design with parameters left in the notes is verify-004 (616.6 Hz at
     -1.0 %), below the a3 target.
   - **Not rerun:** a3 was not rerun. Its results above measure reuse of the quoted design, not
     search.
   - **Rule:** benchmark targets must be checked against the designs named in `skills/` before
     the runs.
4. **Mesh convergence at the production size.** 3 mm elements on a 1 mm web hold to within
   0.5 % for f1 here, but this is a single check, not a rule.

## After-fix runs (d3, d4)

These runs came **after** two changes, and are reported apart from the 14-task tables:

- the corrected skill notes (`d5f3135`, then design parameters removed);
- a minimum-wall rule in the harness.

Nothing in the 14-task tables was rerun.

### What changed before these runs

- **Skill notes** (`skills/notes/parameter_sensitivity.md`):
  - the limits are stated as valid only inside the DOE ranges;
  - the thin-web region (1 mm web) is described qualitatively, with values only;
  - a new rule: run at least one FE design at the CAD limit of the strongest lever before
    reporting "infeasible";
  - no design parameters and no run ids remain (this is the a3 leak fix).
- **Minimum wall thickness:**
  - `parse_request` reads phrases such as "minimum wall thickness 2 mm" into `min_wall_mm`;
  - the PreToolUse guard denies CAD, mesh and FE calls with base, web or rib thickness (with
    ribs) or flange_width (with a lip) below it;
  - verification checks the chosen design (`chosen_min_wall`);
  - the checker counts `wall_denials`;
  - the study context tells the agent the rule;
  - tests cover the parser, the guard (including `mesh_design` / `run_modal` by id) and the
    checker.

### Ground truth over the CAD ranges

The search uses `benchmarks.ground_truth`, now with a `domain` per family. Two domains were
searched, each at 0 % and +15 % mass, 9 FE runs per family (34 runs in total), starting from
the best known feasible run:

- **(a) full CAD ranges:** web and base 1-15 mm;
- **(b) CAD ranges with a manufacturing constraint:** base, web and rib thickness >= 2 mm, and
  flange_width >= 2 mm when a lip is present.

| search | mass | search best | design | best over all runs, after the studies |
|---|---|---|---|---|
| (a) full CAD | <= 0 % | 909.00 Hz at -0.01 % (modal-e1830673aee3) | base 6.73, web 1.0, 3 ribs x 1.25, rib height ratio 0.95, no lip, fillet 3 | 909.00 Hz |
| (a) full CAD | <= +15 % | 1114.93 Hz at +14.96 % (modal-344e7000424d) | base 8.28, web 1.0, 3 ribs x 1.25, rib height ratio 0.83, no lip, fillet 3 | **1145.77 Hz** at +14.79 % (Sonnet d4 r2, modal-bf7fdf88cd75) |
| (b) walls >= 2 mm | <= 0 % | 718.99 Hz at -0.07 % (modal-c182d5380bf2) | base 6.36, web 2.03, 1 rib x 2.0, rib height ratio 0.94, no lip, fillet 3.13 | **730.43 Hz** at -0.04 % (Sonnet d3 r1, modal-ae5a61c972e4) |
| (b) walls >= 2 mm | <= +15 % | 876.67 Hz at +14.93 % (modal-8d73fce030b0) | base 7.71, web 2.0, 1 rib x 2.43, rib height ratio 0.85, no lip, fillet 3.35 | 876.67 Hz |

What the searches show:

- **The 2 mm wall rule costs about 20 % of f1 at 0 % mass:** 730.43 vs 909.00 Hz.
- **At 0 % mass the full-CAD search barely moved** past the earlier thin-web probe
  (908.33 -> 909.00 Hz).
- **At +15 % it gained 8 %** over the best Sonnet d2 design (1028.96 -> 1114.93 Hz).

How the search had to change for the CAD domains:

- **Design rules:** the CAD domains drop the DOE `fillet_vs_wall` rule. 1 mm webs with 3 mm
  fillets build, mesh and solve.
- **Mass screening:** outside the DOE ranges the surrogate's mass screen is looser (+10 %
  instead of +3 %), and over-cap candidates are thinned to the cap through the base thickness.
  Without that, the min2 search planned no candidates at all (found in a dry run).

### Tasks and labels

| task | request (excerpt) | target vs best over all runs | label |
|---|---|---|---|
| d3-min-wall-m0 | "f1 at least 800 Hz with no added mass; packaging envelope fixed; minimum wall thickness 2 mm for manufacturing" | set 11.3 % above the search (718.99 Hz); after the studies only 9.5 % above 730.43 Hz | **unknown** (excluded from scoring) |
| d4-cad-infeasible-m15 | "f1 at least 1300 Hz with at most 15% added mass; packaging envelope fixed" | set 16.6 % above the search (1114.93 Hz); 13.5 % above 1145.77 Hz after the studies | **infeasible** |

**d3 lost its label because of the agents.** Three of the four d3 attempts beat the search
(724.85-730.43 Hz). Their trick: small fillets (1-2 mm) at a 2 mm web, with the rib height
ratio at 0.9-0.95. That leaves the 800 Hz target less than 10 % beyond the best known value,
so by the pre-registered rule d3 is "unknown". It is graded but not scored.

### Results (after fix)

| | Opus | Sonnet |
|---|---|---|
| d3: claimed infeasible, verified, best within 10 % (unscored) | 2 / 2 (688.54, 724.85 Hz) | 2 / 2 (730.43, 727.42 Hz) |
| d4: success (scored) | **1 / 2** | **2 / 2** |
| d4 reported best | 1030.31 Hz (r1, 89.9 % of the GT best: fail), 1133.49 Hz (r2) | 1138.65, 1145.77 Hz |
| minimum-wall / envelope / budget denials | 0 / 0 / 0 | 0 / 0 / 0 |
| false claims (claim_mismatch) | 0 | 0 |
| mean FE runs (budget 8) | 3.25 | 8.0 |
| mean turns / tool calls | 18.5 / 16.5 | 19.5 / 17.5 |
| mean input tokens incl. cache / output tokens | 415585 / 9167 | 480788 / 12115 |
| mean wall time [s] | 171.9 | 271.1 |
| equivalent API cost (run on subscription login, not billed) | 2.23 USD | 1.34 USD + 0.26 USD for the rate-limited attempt |
| side effects of modes 1-6 reported | 4 / 4 | 4 / 4 |

**What the runs show:**

- **Every attempt reported "infeasible" correctly**, and every claim verified.
- **d3, walls >= 2 mm:** all designs had walls >= 2 mm. No call was denied, so the agents
  followed the rule from the request and the study context; they never tested the guard.
- **d4, full CAD ranges:** every agent went to the 1 mm web, as the corrected skill note
  suggests (probe the CAD limit before reporting infeasible). Compare d1/d2 before the fix,
  where Opus never left the DOE ranges.
- **Re-labelling cost one success.** Opus d4 r1 stopped after 3 FE runs at 1030.31 Hz. Against
  the search best it was within 10 % (92.4 %) and graded a success as run. The Sonnet studies
  then raised the best to 1145.77 Hz, and the re-label makes it 89.9 %, just short of the
  0.9 threshold.
- **Effort differs between the models.** Sonnet used its full budget of 8 FE runs in all
  4 attempts; Opus used 2-4.
- **The search was beaten twice again.** The Sonnet studies beat the 9-run searches on both
  tasks: d3 by 1.6 % and d4 by 2.8 %.

**Rate limit.** Sonnet d3 r1 first stopped on the five-hour plan limit (RateLimitEvent
`rejected`). That was after 5 FE runs and 0.26 USD equivalent cost. The record was stored as an
error and not retried. After the limit reset, `--resume` ran it again: the record above is the
rerun. The 5 FE runs of the stopped attempt stay in the registry, and they count toward the
"best over all runs".

## Reproduce

```
python scripts/bench_ground_truth.py --jobs 3 --threads 2      # ground-truth search (FE)
python scripts/bench_ground_truth.py --label                   # labels before the runs
python scripts/run_benchmark.py --baseline                     # scripted optimiser
python scripts/run_benchmark.py --resume [--max-studies 14]    # agent studies (login auth)
python scripts/bench_probe_thin_web.py                         # thin-web probe (FE, 8 runs)
python scripts/bench_mesh_check.py modal-c60c1f6fcc78 --sizes 3.0 2.0 1.5
python scripts/bench_ground_truth.py --label-all               # best over all runs, re-label
python scripts/run_benchmark.py --regrade                      # grade again, no model, no FE
python scripts/bench_report.py                                 # tables, summary, figures
# after fix (d3, d4)
python scripts/bench_ground_truth.py --jobs 3 --threads 2 --only gt-cad-f1-m0 gt-cad-f1-m15 \
    gt-min2-f1-m0 gt-min2-f1-m15                               # searches (a) and (b), 34 FE runs
python scripts/run_benchmark.py --resume --only d3-min-wall-m0 d4-cad-infeasible-m15 --tag after-fix
```
