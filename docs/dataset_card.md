# Dataset card: bracket modal DOE (step 7)

Modal analyses of a parametric steel L bracket, for surrogate training (step
9) and agent benchmarks (step 10). All numbers on this card were measured by
the campaign; see the Results log in `CLAUDE.md` for commit, command and run
directory.

## What was simulated

- **Part:** L bracket from `nvh_agent.cad.bracket`. It has a base flange
  with a row of bolt holes and a vertical web, plus an optional return lip,
  triangular ribs and an inner corner fillet. Twelve parameters
  (`nvh_agent.cad.params.BracketParams`).
- **Material:** steel, E = 210000 MPa, nu = 0.3, rho = 7.85e-9 t/mm^3.
- **Boundary conditions:** all DOFs of the bolt-hole surfaces fixed.
- **Mesh:** Gmsh, second-order tetrahedra (C3D10), global element size
  3.0 mm, refinement factor 0.5 near the bolt holes and the fillet, and
  Netgen optimisation. The step-4 convergence study found at most 0.43 %
  change in f1-f6 between 3 mm and 2 mm on the default bracket.
- **Solver:** CalculiX 2.24 `*FREQUENCY`, 10 modes, run
  `3 jobs x 2 threads` in parallel.
- **Outputs per run:**
  - f1-f10 in Hz;
  - mode labels (`fore_aft_n`, `lateral_n`, `torsion_z_n`,
    `local_<member>_n`) and the flexing member of each mode;
  - effective modal mass x/y/z in % of the part mass;
  - part mass from ccx `EMAS`, CAD mass and volume;
  - mesh size and quality metrics;
  - wall times per stage (cad, mesh, ccx, post);
  - mode shapes in `modes.npz` (all nodes, float32);
  - shapes at the 96 MAC sensor points in `sensor_modes.npz`.

## Sampling

| parameter | DOE range | unit | default |
|---|---|---|---|
| base_length | 50 - 120 | mm | 80 |
| base_width | 50 - 120 | mm | 80 |
| web_height | 45 - 110 | mm | 70 |
| base_thickness | 2 - 8 | mm | 4 |
| web_thickness | 2 - 7 | mm | 4 |
| rib_thickness | 2 - 6 | mm | 3 |
| rib_height_ratio | 0.3 - 0.9 | - | 0.6 |
| flange_width | 0, or 8 - 30 (sampled 0 - 30, < 8 means no lip) | mm | 15 |
| hole_diameter | 6 - 12 | mm | 8.5 |
| fillet_radius | 1 - 8 | mm | 4 |
| hole_count | 2, 3, 4 | count | 2 |
| rib_count | 0 - 6, stratified | count | 2 |

The default design lies strictly inside every continuous range. The only
exception is `hole_count = 2`, which is the lowest level the CAD model
allows. See `runs/doe/default_position.json`.

Method (`nvh_agent.data.doe.sample_set`), the same for both sets with
different seeds:

1. Draw a Latin Hypercube of 3 x n candidates over all 12 parameters.
   `hole_count` and `rib_count` are binned from their LHS columns.
2. Filter the candidates with the constraints below.
3. Select n points by greedy maximin distance in the normalised parameter
   space, with fixed quotas per `rib_count` level (n / 7, the remainder going
   to the lowest levels).

Greedy maximin favours the edges of the feasible region, so the marginals
are flatter-to-U-shaped rather than uniform: see
`docs/img/doe_marginals_train.png` and `docs/img/doe_marginals_test.png`.

- **Training set:** 300 points, seed 20261204.
- **Hold-out set:** 60 points, seed 99173. It is only for the final
  surrogate test and is not used in the EDA.
- **Reference point:** `ref-000`, the default bracket, which reproduces the
  step-4 run.

### Constraints (`nvh_agent.data.doe.CONSTRAINT_TEXT`)

1. **CAD rules** (`BracketParams`):
   - base_thickness and web_thickness <= min(base_length, web_height,
     base_width) / 3;
   - the lip (if any) is longer than web_thickness;
   - hole pitch >= 2 d;
   - there is room between the web and the holes;
   - rib_count x rib_thickness <= base_width / 2;
   - the fillet fits.
2. 1 mm <= fillet_radius <= 2 x min(base_thickness, web_thickness).
3. Clear gap between neighbouring ribs (and between a rib and the side edge)
   >= max(2 x rib_thickness, 6 mm).
4. Free base length between the web and the bolt-hole keep-out >= 10 mm.
5. Holes fully inside the flange: side ligament >= max(d/2, 3 mm). Within
   these ranges this is implied by the CAD hole-pitch rule and never rejected
   a candidate on its own.
6. Lip (if any) between 8 mm and base_length / 2.

Measured filter statistics (`runs/doe/samples_<set>.json`; a candidate
with several problems counts once per reason):

| set | LHS candidates | valid | filtered | cad | fillet_vs_wall | rib_gap | lip_size | rib_foot / holes | selected | min normalised distance |
|---|---|---|---|---|---|---|---|---|---|---|
| train | 1800 | 1063 | 40.9 % | 273 | 269 | 205 | 29 | 0 / 0 | 300 | 0.799 |
| test | 180 | 116 | 35.6 % | 27 | 23 | 16 | 2 | 0 / 0 | 60 | 0.940 |

`rib_count` per level: training 43 for levels 0-5 and 42 for level 6;
hold-out 9 for levels 0-3 and 8 for levels 4-6.

## Counts and failures

Campaign on 2026-12-04, command
`python scripts/run_doe.py --set all --jobs 3 --threads 2`.

| set | points | ok | failed | failure rate |
|---|---|---|---|---|
| ref (default bracket) | 1 | 1 | 0 | 0 % |
| train | 300 | 300 | 0 | 0 % |
| test | 60 | 60 | 0 | 0 % |

There were no CAD, mesh-quality, ccx or timeout failures, so there is no
failure-by-region pattern to report (`docs/img/eda_failure_rate.png` is
flat at 0). The constraints removed the infeasible geometry before
meshing.

- **Throughput:** 352 designs/h overall (361 points in 3688 s): 347.9/h for
  ref + train and 377.2/h for the hold-out set.
- **Mean stage times per point, in s:**

  | cad | mesh | ccx | post | total |
  |---|---|---|---|---|
  | 0.59 | 4.20 | 23.10 | 1.15 | 30.08 |

  CAD is fast because FreeCAD is imported once per worker.
- **Mesh size:** 19671-103428 nodes, median 44288.
- **Outputs:** mass 0.185-1.754 kg, f1 52.7-1414.2 Hz.
- **Disk:** 3.63 GB for 361 runs (10.05 MB per run). Breakdown:
  - mesh deck about 3.9 MB, hard-linked into the run folder;
  - run folder 5.25 MB without the `.frd`, 34.16 MB with it;
  - `.frd` 28.9 MB on average.

  The DuckDB file is 5 MB and the Parquet exports about 1 MB.
- **`ref-000`** reproduces step 4: f1-f6 = 261.54, 479.47, 1297.32, 1574.43,
  3472.90, 4323.93 Hz and mass 0.42159 kg with 33329 nodes. The run id is
  new (`modal-0bb46087782c`) because the parameter names changed.
- **Two extra runs** that are not DOE points are in the `designs` / `runs`
  tables. They come from `scripts/check_step5_target.py` (default bracket
  with base_thickness 4.7 and 5.0 mm). Filter on `doe_points` to get the DOE
  only.

## Sets added by the surrogate step (step 8)

Same runner and settings (C3D10 at 3 mm, 10 modes, 3 jobs x 2 threads,
`.frd` deleted), different purpose. See `docs/surrogate.md`.

| set | points | purpose | used for training |
|---|---|---|---|
| `al` | 45 (`al-000` .. `al-044`), 3 rounds of 15 | active learning: highest predicted uncertainty inside the packaging envelope | yes (surrogate-v2) |
| `verify` | `verify-000` .. | FE check of the surrogate's envelope Pareto fronts and the band-avoid design; witnesses of the benchmark targets | no |

The `test` set stays the untouched hold-out set: it was used once per model
(`surrogate-v1`, `surrogate-v2`) for the final accuracy numbers and never for
model selection.

## Raw `.frd` files kept

The raw `.frd` was deleted after parsing for every run except these 11.
The mode shapes stay in `modes.npz` for all runs. The 10 training designs
were chosen after the campaign (`nvh_agent.data.campaign.select_frd_subset`):

1. the extremes of mass, f1 and f1/mass;
2. greedy maximin in parameter space.

They were then re-solved with the cache bypassed. All 10 reproduced their
frequencies bit-identically (`runs/doe/frd_kept.json`).

| point | why | mass [kg] | f1 [Hz] |
|---|---|---|---|
| ref-000 | default bracket | 0.4216 | 261.54 |
| train-063 | lowest mass | 0.1854 | 85.85 |
| train-288 | highest mass | 1.7536 | 264.08 |
| train-181 | lowest f1 | 0.6929 | 52.73 |
| train-108 | highest f1 | 0.3706 | 1414.24 |
| train-068 | lowest f1 / mass | 1.0190 | 56.51 |
| train-015 | highest f1 / mass | 0.2009 | 933.58 |
| train-094 | maximin spread | 0.7256 | 873.10 |
| train-127 | maximin spread | 0.4423 | 101.02 |
| train-002 | maximin spread | 0.6640 | 608.86 |
| train-069 | maximin spread | 0.6216 | 91.96 |

## Schema

The DuckDB file is `runs/nvh.duckdb`. `python scripts/export_parquet.py`
writes one Parquet file per table to `data/exports/`. Every artifact row
carries `git_commit`, `created`, `updated` (UTC) and `record`, the full
registry record as JSON.

`git_commit` is the short hash of the commit the code ran on. `+dirty` means
that commit's working tree had uncommitted changes. The repository history
was rewritten on 2026-12-06 (machine paths and private files removed). The
stored values were then mapped to the rewritten hashes, in the Parquet
exports, the DuckDB file, the model `meta.json` files and
`nvh_agent/data/baseline_default.json`.

| table | key | content |
|---|---|---|
| `doe_points` | id (`train-007`, `test-012`, `ref-000`) | set_name, point_index, the 12 parameters, design_id / mesh_id / run_id, status (`ok` / `failed`), failure_stage (`cad`, `mesh_quality`, `mesh`, `ccx`, `timeout`, `worker`), failure_reason, stage times [s], worker |
| `designs` | design id (content hash) | the 12 parameters, mass_kg, volume_mm3, CoG [mm], n_bolt_hole_faces, cad_time_s, step_path |
| `meshes` | mesh id | design_id, element_size_mm, passed, n_elements, n_nodes, n_fixed_nodes, min / mean scaled Jacobian, min gamma, max edge ratio, pct_poor, mesh_volume_mm3, mesh_time_s, problems, suggestion, deck_path |
| `runs` | run id (`modal-...`) | mesh_id, design_id, status, failure_stage / reason, n_modes, n_nodes, mass_kg (ccx), f1-f10 [Hz], label_1-label_10, eff_mass_x/y/z_pct (DOUBLE[] per mode, % of part mass), cad / mesh / solve (ccx) / post / total time [s], threads, run_dir |
| `run_modes` | (run_id, mode_index) | label, family, flexing_member, freq_hz, eff_mass_x/y/z_pct: long format, because the mode order changes between designs |
| `tool_calls` | seq | MCP audit trail: time, tool, arguments, duration_s, status, error, pid |
| `reports` | report id | report records from `generate_report` |

## Known limitations

- **One geometry family.** The data covers one L-bracket topology with fixed
  bolt holes and no bolt preload or contact. Effective mass excludes the mass
  lumped at fixed nodes.
- **Linear modal analysis only:** no damping, no prestress.
- **Discretisation.** All runs use 3.0 mm elements. Thin walls (2 mm) span
  fewer than one element through the thickness with C3D10, which the
  convergence study on the 4 mm default did not cover. Expect slightly
  stiffer results for the thinnest designs.
- **Sparse near the default envelope.** Only 5 training designs keep
  base_length, base_width and web_height within +-15 % of the default, and
  none of them meets the step-5 target. Two direct FE runs show the target is
  feasible there anyway (base_thickness 4.7 mm). Questions at fixed envelope
  need the surrogate or FE, not the raw samples.
- **Web mode:** defined as the first mode with the web as the flexing member.
  It falls outside the 10 computed modes for 12 of the 300 training designs
  (missing in the EDA).
- **Mode labels are rule-based** (`nvh_agent.post.modes`, thresholds in that
  module). Mixed modes near a threshold can flip family between similar
  designs.
- **Maximin selection** over-represents the edges of the feasible region. The
  marginals are not uniform, so do not read them as a prior over designs.
- **Constraints shape the joint distribution.** Examples: wide brackets are
  over-represented at high rib counts (rib-gap rule), and large fillets
  require thick walls.
- **The hold-out set uses the same method** as the training set, with a
  different seed. It tests interpolation inside the same design space, not
  extrapolation.
