# CLAUDE.md -- NVH-Agent

## Project goal

NVH-Agent is an agentic CAE workflow for modal analysis of automotive body and
chassis components. An engineer gives a plain-language request, for example:

> "Raise the first mode of this bracket above 45 Hz with less than 5% added mass."

An LLM agent then edits parametric CAD, meshes the part, runs a modal finite
element analysis, evaluates the result against NVH targets, iterates on the
design and writes a report. Every engineering tool is exposed through its own
MCP server so the agent works only through well-defined, testable tool calls.

Open-source toolchain only: Python 3.11, FreeCAD (CAD), Gmsh (meshing),
CalculiX `ccx` (FE solver), numpy/scipy/pandas, PyVista + matplotlib (post),
DuckDB/Parquet (data), scikit-learn GP + PyTorch MLP (surrogate), official
`mcp` Python SDK (FastMCP), `claude-agent-sdk` (agent harness), pytest, ruff,
GitHub Actions, MkDocs.

## Architecture

```
            engineer request (plain language)
                         |
                 +---------------+
                 | agent harness |   nvh_agent/agent, skills/
                 | (claude-agent-sdk)
                 +---------------+
                         | MCP
   +---------+---------+---------+---------+-----------+
   |   cad   |  mesh   | solver  |  post   | surrogate |   mcp_servers/
   +---------+---------+---------+---------+-----------+
   | FreeCAD |  Gmsh   |CalculiX | PyVista | GP / MLP  |   nvh_agent/<pkg>
   +---------+---------+---------+---------+-----------+
                         |
              DuckDB / Parquet run store   nvh_agent/data, runs/
```

Five MCP servers, each a thin FastMCP wrapper over pure library code:

| Server      | Library package          | Responsibility                                               |
|-------------|--------------------------|--------------------------------------------------------------|
| `cad`       | `nvh_agent/cad`          | Load / edit parametric FreeCAD models, report mass, export STEP |
| `mesh`      | `nvh_agent/mesh`         | Gmsh volume meshing, element size control, quality metrics   |
| `solver`    | `nvh_agent/solver`       | Write CalculiX modal deck (`*FREQUENCY`), run `ccx`, parse results |
| `post`      | `nvh_agent/post`         | Mode tables, effective mass, MAC, mode-shape plots, target checks |
| `surrogate` | `nvh_agent/surrogate`    | Train / query GP and MLP surrogates on stored runs           |

Agent harness: `nvh_agent/agent` (claude-agent-sdk client, run loop, report
writer) plus `skills/` (agent skills describing NVH procedures).
Run artifacts go to `runs/<run_id>/` (gitignored); structured results go to
the DuckDB/Parquet store in `nvh_agent/data`.

Repository layout:

```
nvh_agent/{cad,mesh,solver,post,data,surrogate,agent}/   library code
mcp_servers/     one FastMCP server module per tool
skills/          agent skills
benchmarks/      benchmark tasks and scoring
tests/           pytest suite (mirrors nvh_agent/)
notebooks/       exploration only, never imported
docs/            MkDocs site
scripts/         utilities (e.g. check_toolchain.py)
runs/            run outputs, gitignored
```

## Environment notes

Development machine: Windows 11, Anaconda (`conda` 24.9.2, libmamba solver) at
`<anaconda dir>`. `conda` is not on the Git Bash PATH; call
`<anaconda dir>\Scripts\conda.exe` directly. The concrete paths of the dev
machine are in the gitignored `CLAUDE.local.md`; the placeholders below
(`<anaconda dir>`, `<conda envs dir>`, `<conda pkgs dir>`, ...) stand for them.

**Locations (keep the env and all caches on a data drive with space; the
system drive of the dev machine was nearly full):**

- Env: `<conda envs dir>\nvh-agent` (created with `-p`, see below).
- Package cache: `<conda pkgs dir>`.
- User `%USERPROFILE%\.condarc` sets `pkgs_dirs: [<conda pkgs dir>]` and
  `envs_dirs: [<conda envs dir>]` (set via `conda config --add`).

**Create / run:**

```
conda env create -f environment.yml -p <conda envs dir>\nvh-agent
conda run --no-capture-output -p <conda envs dir>\nvh-agent python -m pytest
pip install -e . --no-deps      # inside the env, once, so scripts can import nvh_agent
python scripts/check_toolchain.py   # must report 15/15
```

Always use `-p <conda envs dir>\nvh-agent`, not `-n nvh-agent`: a stale
`%USERPROFILE%\.conda\envs\nvh-agent` folder once made `-n` resolve to the system drive
despite `envs_dirs`.

**Verified versions (2026-12-04, conda-forge win-64):** Python 3.11.18,
FreeCAD 1.1.0 (OCCT 7.9.3, Qt 6.10.2, soqt6 1.6.3), Gmsh 4.15.2,
CalculiX `ccx` 2.24 (native Windows build at `Library\bin\ccx.exe`, on PATH
inside the env), PyVista 0.49.3 / VTK 9.6.0, matplotlib 3.11.2,
PyTorch 2.15.0 CPU (`cpu_mkl` build), scikit-learn 1.9.1, numpy 2.4.6,
scipy 1.17.1, pandas 3.1.2, DuckDB 2.0.1, pyarrow 26.0.1, mcp 2.3.0,
claude-agent-sdk 0.2.189, ruff and pytest from conda-forge.

**Workarounds in `environment.yml` (do not remove):**

- `soqt6` pinned: otherwise the solver picks Qt5 `soqt`, which pulls
  `qt-main` 5.15 next to FreeCAD's `qt6-main` and the install fails with
  ClobberErrors on shared files (`opengl32sw.dll`, ...).
- `matplotlib-base` and `vtk-base` (headless) instead of `matplotlib` / `vtk`
  for the same reason.
- `pytorch=*=cpu*`: the surrogate is a small MLP; the CUDA build adds several GB.
- A first install with the cache on the nearly full system drive produced corrupted (truncated) Qt
  packages while the disk was 92% full; `conda clean --all` on that cache
  freed 11.5 GiB.

**Headless FreeCAD:** the `FreeCAD.pyd` / `Part` modules live in
`<env>\Library\bin`, which is not on `sys.path`. Always import through
`nvh_agent.cad.freecad_env.import_freecad()`. A plain `python` process imports
`FreeCAD` and `Part` with `FreeCAD.GuiUp == 0` and never loads `FreeCADGui`.

**Rendering:** PNG previews use PyVista `Plotter(off_screen=True)`, which
works on this machine without a window. matplotlib 3D was tried and
rejected (no depth buffer: ribs drawn behind the base).

**ccx output:** `ccx -v` exits non-zero even on success; check the printed
version line, not the exit code. A one-element C3D8 `*FREQUENCY` job runs and
writes `.dat` / `.frd` (smoke test, 2026-12-04).

**Paths with spaces (project lives in `...\NVH agent`), tested 2026-12-04:**

- Gmsh `importShapes` and PyVista/VTK screenshots: fine with spaces (tests
  build their CAD into a `cad dir with space` folder).
- ccx resolves `*INCLUDE, INPUT=...` against the *process working directory*,
  not the deck's directory: running `ccx -i "<abs path>\check"` from elsewhere
  fails with `cannot open file mesh.inp`. Fix: `nvh_agent.solver.ccx.run_ccx`
  always runs with `cwd=<deck dir>` and passes only the bare job name.
- A job *name* with a space (`ccx -i "check deck"`) prints "Job finished" but
  writes only `.frd`/`.12d` under the full name; `.dat`/`.sta`/`.cvg` go under
  the name truncated at the space. `run_ccx` rejects such deck names.
- Spaces in the deck *directory* are fine once cwd is set.
- Running `ccx` from Git Bash without the env activated fails with
  `libarpack.dll` not found; always go through `conda run -p ...` (or an
  activated env), as the code and tests do.
- `conda run` rejects arguments containing newlines (`python -c "<multi-line>"`
  asserts); put multi-line snippets in a script file.

**ccx modal facts (step 4, ccx 2.24, tested 2026-12-04):**

- `*EL PRINT, ELSET=<part>, TOTALS=ONLY` + `EMAS` works inside a
  `*FREQUENCY` step and prints `total mass for set ...` (in t), once per
  mode; `run_modal` checks it against the CAD mass (tolerance 0.5%). The
  "TOTAL EFFECTIVE MASS" table is NOT the part mass: it excludes the mass
  lumped at fixed nodes (0.4213e-3 vs 0.4216e-3 t on the default bracket).
- Participation factors and effective modal mass are written to `.dat`
  automatically for frequency steps.
- The `.sta` of a frequency step holds only its header; success is judged
  from exit code, `*ERROR` lines and the presence + clean parse of
  `.dat`/`.frd`/`.sta`, never from "Job finished".
- `.frd` `-1` records are fixed width (3 + 10 + 12 per value) and negative
  values touch (`5-1.58889E+01-5.89818E+02`): never split on whitespace.
- ccx normalises mode shapes to unit modal mass (mm per sqrt(t)).
- Threads: `OMP_NUM_THREADS` and `CCX_NPROC_EQUATION_SOLVER` (spooles) are
  honoured ("Using up to 5 cpu(s)" in the log). Default is physical cores - 1
  = 5 on this 6-core / 12-thread machine; override with `NVH_CCX_THREADS`.
  No psutil in the env: physical cores come from `Get-CimInstance
  Win32_Processor` on Windows.
- `.frd` size: ~20 MB for 33k nodes x 10 modes; mode shapes are also saved
  compressed to `modes.npz` in each run folder.

**Gmsh settings that matter (step 3):** second-order curving needs
`Mesh.HighOrderOptimize = 2` + `optimize("HighOrder")` (min scaled Jacobian
-0.23 -> +0.11 without refinement on the default bracket), and
`Mesh.OptimizeNetgen = 1` removes sliver tets at rib/web junctions (min gamma
0.0017 -> 0.25 on `thick_wall_4_ribs`, ~7-10% more elements). Gmsh's 10-node
tet orders the last two mid-side nodes (edges 3-4, 2-4) opposite to CalculiX
C3D10; `nvh_agent.mesh.tet10.gmsh_to_ccx_permutation` derives the swap from
Gmsh's reference element, and a test confirms ccx reports `nonpositive
jacobian` without it.

**Post-processing (step 5, 2026-12-04):**

- Jinja2 3.1.6 was already in the env as a dependency. It is now listed
  explicitly in `environment.yml` and `pyproject.toml`.
- imageio 2.38.2 was installed with `pip install imageio` inside the env;
  PyVista's `open_gif` needs it. It is listed under `pip:` in `environment.yml`.
- Interpolating mode shapes at arbitrary points: `pv.PolyData(points).sample(grid)`
  on a QUADRATIC_TETRA grid uses the C3D10 shape functions. Check
  `vtkValidPointMask` to catch points outside the mesh. The values come back
  in float32 (a linear field is reproduced to ~6e-5 mm at 80 mm), which is
  irrelevant for MAC.
- PyVista scalar-bar titles drop the `|` character (`"|u|"` renders as `u`);
  use plain text.
- Mode-1 GIF: 560 x 440 px, 20 frames, 0.59 MB (900 x 700 px, 24 frames was
  1.3 MB).
- The `.frd` mode shapes are not needed after a run: post-processing reads
  `mesh.inp` + `modes.npz` from the run folder (`nvh_agent.post.run_data`).

**MCP servers (step 6, 2026-12-04, mcp 2.3.0):**

- **FastMCP is gone.** In mcp 2.x, `FastMCP` was renamed to
  `mcp.server.mcpserver.MCPServer`. Importing `mcp.server.fastmcp` raises
  `ModuleNotFoundError` with a migration hint. The decorators (`@server.tool()`,
  `@server.resource(uri)`) and `server.run()` (stdio) work as before.
  `ToolError` (`mcp.server.mcpserver.exceptions`) becomes `is_error=True`
  with the message text.
- **Sync tools run in a worker thread** (`anyio.to_thread`). FreeCAD, Gmsh
  (`interruptible=False`) and PyVista off-screen rendering all work from
  those threads.
- **Clients:** `mcp.Client` takes an `MCPServer` (in-process),
  `StdioServerParameters` or a URL.
- **stdio safety:** while serving, the SDK points fd 1 at stderr. Stray C-level
  output from Gmsh or FreeCAD therefore cannot corrupt the channel; the stdio
  tests call Gmsh through the servers. The servers log to stderr only
  (`nvh_agent.mcp_support.configure_logging`).
- **Unactivated env:** `.mcp.json` starts `<conda envs dir>\nvh-agent\python.exe`
  directly, without `conda activate`. In that process `ccx` is not on PATH,
  and calling it by full path exits 0xC0000135 (`libarpack.dll` not found).
  To fix this, `find_ccx` falls back to `<sys.prefix>\Library\bin`, and
  `run_ccx` prepends `env_path_dirs()` (the dirs `conda activate` adds) to
  the child's PATH. Gmsh, FreeCAD and PyVista import fine without
  activation.
- **Server modules:** `mcp_servers` is already covered by the editable install
  (setuptools maps it). `.mcp.json` runs the server scripts by absolute path;
  the space in "NVH agent" is fine because the args are passed as a list.
- **`claude mcp list`:** shows `nvh-cad`, `nvh-mesh`, `nvh-solver` and
  `nvh-post` as `✓ Connected` (checked 2026-12-04).
- **Workspace:** `runs/mcp/`, override with `NVH_RUNS_ROOT`; the tests use
  tmp dirs. ccx solves are serialised by `runs/mcp/locks/solver.lock`.
- **Mesh failure example:** a 0.5 mm fillet at a 3 mm element size does NOT
  fail mesh quality (min SJ 0.119, gamma 0.152 after Netgen optimisation).
  The error-path tests use `wall_thickness=1, rib_thickness=1` at 10 mm,
  which fails: min gamma 0.005, 25 % poor elements, suggestion "reduce
  element_size to about 1.0 mm".

**Data layer and throughput (step 7, 2026-12-04):**

- **numpy MKL crash in an unactivated env:** a bare `python.exe` (Git Bash,
  MCP clients) exits with 0xC06D007F (delay-load failure) on the first
  `np.linalg` call, without a traceback. `nvh_agent/__init__.py` calls
  `nvh_agent.envsetup.ensure_env_on_path()`, which puts the conda dirs at the
  front of PATH. `env_path_dirs` / `env_with_conda_paths` moved from
  `solver.ccx` to `envsetup` (still re-exported). There is a regression test
  with PATH = system32 only.
- **Core count:** the PowerShell `Get-CimInstance` call cost 2.44 s per
  process. It is replaced by ctypes `GetLogicalProcessorInformationEx`
  (0.02 s, same answer: 6).
- **`.frd` parser:** the fixed-width `-1` records are decoded as one numpy
  byte matrix per block. On the default bracket, parsing takes 0.43 s
  instead of 1.17 s, with bit-identical results and a per-line fallback for
  odd lines.
- **Mode shapes:** `modes.npz` stores displacements as float32 (3.65 MB vs
  5.58 MB compressed float64 at 33k nodes). Each run also caches
  `sensor_modes.npz` (96 MAC sensor points, about 12 kB), and `compare_runs`
  reads only that file.
- **`.frd` retention:** `run_modal(keep_frd=False)` and the pipeline env
  `NVH_KEEP_FRD=0` delete `modal.frd` / `.12d` / `spooles.out` after a
  clean parse. The run cache no longer needs the `.frd`.
- **Run folders hard-link `mesh.inp`** from the mesh folder (`os.link`,
  falling back to a copy). ccx needs the deck in its cwd, and a copy cost
  2.7-5.5 MB per run. `campaign.disk_usage` counts hard links once.
- **Folder name:** `meshs/` was renamed to `meshes/`.
- **Parallel solves:** `NVH_SOLVER_SLOTS=N` turns the solver lock into N
  slots (`SlotLock`; slot 0 is the old `solver.lock`). The default of 1
  keeps the MCP behaviour.
- **DuckDB registry:** `NVH_REGISTRY_BACKEND=duckdb` stores everything in
  one file: `runs/nvh.duckdb` for the default workspace, `<root>/nvh.duckdb`
  otherwise, or `$NVH_DUCKDB_PATH`. DuckDB allows one writing process per
  file, so each operation opens a short connection under
  `<db>.lock`. Rows carry `git_commit` (with `+dirty` if tracked files
  changed).
- **Do not open `runs/nvh.duckdb` from another process while a campaign is
  writing, not even read-only.** On Windows the reader's file lock makes
  writer connections fail. Read through the registry (`DuckDbRegistry.query`,
  which takes the lock) or after the run.
- **Thickness split (step 7):**
  - `wall_thickness` became `base_thickness` (base flange) and
    `web_thickness` (web and lip). `DESIGN_ID_VERSION` is now `design-v2`.
  - Old run and deck meta still load through
    `nvh_agent.cad.params.params_from_dict`.
  - Agent input with `wall_thickness` gets an actionable error.
  - The default bracket reproduces f1-f6, mass and node count exactly, under
    a new run id `modal-0bb46087782c` (was `modal-236c650b057c`).
- **Sampling:** greedy maximin over 3x LHS candidates spreads the points
  (min normalised distance 0.80 for 300 points) but favours the edges of the
  feasible region (U-shaped marginals, `docs/img/doe_marginals_*.png`).
- **Parallel strategy:** 3 jobs x 2 ccx threads was the fastest of 1x5,
  2x2, 2x3, 3x1 and 3x2 (`scripts/bench_throughput.py`). CAD and mesh of one
  job overlap the solves of the others.
- **Notebooks:** `nbformat`, `nbconvert-core` (without pandoc) and
  `ipykernel` were added to `environment.yml`. Run with
  `jupyter nbconvert --to notebook --execute --inplace notebooks/01_eda.ipynb`.
  The notebook reads `data/exports/*.parquet` (committed, about 1 MB), so it
  runs without the DuckDB file. The zmq "Proactor event loop" warning is
  harmless.

**Surrogate (step 8, 2026-12-04):** see `docs/surrogate.md`.

- **No new packages.** scikit-learn, torch and joblib were already in the
  env. pymoo is *not* installed, so Pareto fronts use dense LHS candidates
  and a non-dominated sort (`nvh_agent.surrogate.search`).
- **matplotlib crash without `nvh_agent`.** Any script that plots but does
  not import `nvh_agent` crashes in a bare `python.exe` (exit 127, stack
  overflow in matplotlib transforms; same PATH / MKL cause as the numpy
  note). Importing torch first hides it. Fix: `import nvh_agent` first, as
  `scripts/evaluate_holdout.py --plot-only` does.
- **Training cost.** 5-fold CV of all families plus the final fit takes
  about 10 min for 300-345 points; the GP (12 outputs, 2 restarts) is about
  60 % of it. Do not run it next to an FE campaign.
- **Hold-out guard.** `scripts/evaluate_holdout.py` refuses a model that
  already has hold-out metrics in its meta. `--force` is recorded, so never
  use it to tune. Use `--plot-only` to redraw the figures.
- **Models are committed.** `models/surrogate-v1` (3.5 MB) and
  `models/surrogate-v2` (5.0 MB) are in git; `models/current.json` selects
  the model the MCP server serves; `NVH_MODELS_DIR` overrides the directory.
  The active-learning intermediates live in `runs/surrogate/models/`.
- **nvh-surrogate start-up takes 12.8 s.** Before serving, it loads the
  model and predicts the envelope candidates (`service.warm_up`), so every
  tool call answers in under 2 s. A background warm-up thread was tried
  first, but the first call then waited 6.9 s. `claude mcp list` still shows
  the server as Connected.
- **Feature scaling.** Positive continuous parameters are scaled on a log
  axis. Changing the CAD parameter set changes the feature schema, and old
  models are then refused on load (retrain).
- **ARD length scales are not sensitivities.** They rank non-linearity
  (rib_count has the shortest scale for f1). Use the surrogate elasticities
  (`nvh_agent.surrogate.analysis`), which reproduce the step-7 OLS ranking.
- **New DOE sets** in DuckDB: `al` (45 active-learning runs, used for
  training v2) and `verify` (15 runs, 13 distinct designs, envelope check and
  benchmark witnesses, never trained on). `data/exports` was re-exported
  with them.

**Agent harness (step 9, 2026-12-04):** see `docs/agent.md`.

- **SDK and CLI.** claude-agent-sdk 0.2.189 starts its bundled CLI
  (`claude_agent_sdk\_bundled\claude.exe`, 2.1.332), not the global
  `claude` install. Check the login with that exe (`auth status`); it
  reports claude.ai / Pro on this machine.
- **Auth.** `--auth login` is the default. The SDK builds the child env as
  `os.environ` + `options.env`, so `options.env` cannot remove variables.
  `config.scrubbed_environ` pops every `ANTHROPIC_*` variable plus the
  Bedrock / Vertex / Foundry / apiKeyHelper switches from `os.environ` for
  the session and restores them afterwards. No fallback to an API key.
- **Isolation.** `tools=[]`, `strict_mcp_config=True`, `setting_sources=[]`:
  the agent sees only the 5 nvh MCP servers plus the internal
  `StructuredOutput` tool. Side effect: it cannot read MCP *resources*
  (`nvh://...`), so the skills carry the accuracy numbers themselves.
- **Server start.** The MCP servers come up "pending" and connect in
  15-19 s (surrogate warm-up); `harness.wait_for_servers` polls
  `get_mcp_status()` before sending the prompt.
- **Registry.** The harness passes `NVH_REGISTRY_BACKEND=duckdb` and
  `NVH_KEEP_FRD=0` to the servers, so the baseline `modal-0bb46087782c` and
  the DOE runs are reused and verification reads the same store.
- **Cost reporting.** The CLI makes one auxiliary claude-haiku-5-5 call per
  study; `ResultMessage.usage` covers the main model only, while
  `total_cost_usd` covers all models. Cache writes are 1 h ephemeral.
- **Plan limits.** A `RateLimitEvent` with status `rejected` or an API
  error 429 ends the study with an error and no retry.

**Benchmark (step 10, 2026-12-05):** see `docs/benchmark.md`.

- **Layout.** The `benchmarks/` package is in the editable install: setuptools
  include `benchmarks*`; rerun `pip install -e . --no-deps` after adding
  packages. The tasks are `benchmarks/tasks/*.yaml`, and the id must equal the
  file name. Labels live in `benchmarks/ground_truth.yaml` (`families` and
  `tasks`). Attempt records go to `runs/bench/results.jsonl`: append-only, the
  latest record per key wins.
- **Resume and regrade.** `run_benchmark.py --resume` skips completed attempts,
  but not rate-limited or infrastructure errors. `--regrade` grades every
  attempt again from `study.json` (agents) or from the stored answer
  (baseline), with no model call and no FE run.
- **Ground-truth domain.** The ground-truth search (`benchmarks.ground_truth.valid`)
  stays inside the DOE ranges, but the tasks only fix the envelope: the CAD
  allows web and base thickness from 1 to 15 mm. 1 mm webs beat every in-range
  optimum: 908.33 Hz at 0 % mass, 1028.96 Hz at +15 %. Both "infeasible"
  tasks were re-labelled feasible after the runs. Any new infeasible target
  needs a search over the CAD ranges first.
- **Minimum wall (after-fix runs).** `parse_request` reads phrases such as
  "minimum wall thickness 2 mm" into `min_wall_mm` (`StudyConfig.min_wall_mm`
  and `--min-wall` override it). The PreToolUse guard denies CAD, mesh and FE
  calls with base, web or rib thickness (with ribs) or flange_width (with a
  lip) below it. `verify_claim` checks the chosen design
  (`chosen_min_wall`), and the checker counts `wall_denials`. Task YAML:
  `min_wall_mm`, which must match the request text (a test enforces this).
  Witnesses ignore runs below it.
- **Search domains.** `Family.domain`:
  - None: the original DOE-range families, where every registered run counts;
  - `cad`: the CAD parameter ranges;
  - `cad_min2`: the CAD ranges with walls >= 2 mm.

  The CAD domains drop the DOE `fillet_vs_wall` rule: 1 mm webs with 3 mm
  fillets build, mesh and solve. Outside the DOE ranges, over-cap candidates
  are thinned to the cap via the base thickness instead of being dropped;
  without that, the min2 search planned nothing.
- **Tags.** `run_benchmark.py --tag after-fix` marks records that ran after a
  skill or harness change. `bench_report.py` keeps them out of the main
  tables and writes `summary_after_fix.json` / `tables_after_fix.md`.
- **Thin webs at the production mesh.** 3 mm C3D10 elements on a 1 mm web stay
  within 0.5 % of the 1.5 mm result for f1 (3 designs,
  `scripts/bench_mesh_check.py`).
- **Skill notes leaked answers.** `skills/notes/parameter_sensitivity.md`
  quoted the 670.42 Hz design, which meets task a3, and claimed "800 Hz not
  reachable" (true only inside the DOE ranges). Both were fixed on 2026-12-05:
  the notes now give limit values only, with no design parameters or run ids.
  Keep it that way: check every new benchmark target against the designs the
  skills name.
- **Do not open DuckDB from a second process during a benchmark.**
  `bench_ground_truth.py --label-all` reads every run: run it only after the
  studies end. `bench_report.py` reads only `results.jsonl` and is safe at any
  time.
- **`conda run` and newlines.** Inspection snippets must be script files (see
  the step-4 note); `python -u` gives unbuffered logs for monitors.
- **Rounding bugs fixed before the runs:**
  - unrounded envelope values (78.2213 mm) were rounded in the ground-truth
    search, which wasted 12 FE runs;
  - `suggest_designs` rounded them too, which made the baseline's e1 answer
    a false claim;
  - guard messages printed `{v:g}`.

**Release prep (step 11, 2026-12-05):**

- **`.mcp.json` is no longer committed.** It holds absolute paths of this
  machine. `python scripts/write_mcp_config.py` writes it with the running
  interpreter. Without the file, `config.load_mcp_config()` falls back to
  `default_mcp_config()` (`sys.executable` + this checkout). Tests and bench
  scripts use the loader. `.mcp.json.example` shows the layout.
- **No machine paths in tracked data.** `export_parquet(..., strip_root=REPO)`
  rewrites absolute paths as repo-relative ones.
  - DuckDB writes JSON records as the Arrow `json` extension type with
    escaped backslashes. `relativize_paths` handles both plain strings and
    the extension storage.
  - `isinstance(t, pa.ExtensionType)` is False for the built-in `JsonType`;
    use `pa.BaseExtensionType`.
  - The transcripts, the benchmark result copies and the notebook output were
    cleaned the same way.
  - Git history was rewritten with `git filter-repo` on 2026-12-06 (all
    commits kept): machine paths replaced in every historical file,
    `.mcp.json` and the private material removed, author and committer
    set to the GitHub noreply address. Cited hashes were remapped.
- **CI venv (no conda).** `requirements-ci.txt` pins the conda versions.
  - Torch CPU comes from the PyTorch CPU index.
  - Tested in a pip venv (system Python 3.11.9, pip cache on the data
    drive), in a clean copy of the tracked files without `runs/`.
  - Selection: `-m "not freecad and not gmsh and not ccx and not solver and not live"`.
- **Test markers added:**
  - two `test_pipeline` validation tests import the mesher (`gmsh`);
  - the bare-interpreter PATH test needs the conda layout (`ccx`);
  - the MCP error-path test needs Gmsh;
  - the registry verification test now skips without the baseline run folder,
    because other tests create `runs/nvh.duckdb`, so its existence proves
    nothing.
- **PATH test:** split on `os.pathsep`. `C:\...` contains `:`, which breaks a
  Linux split.
- **Demo material:**
  - `scripts/make_showcase.py` (mode 1 side by side, MAC, 1200 x 627 hero)
    reads the existing run folders, with no FE;
  - `scripts/make_demo_gif.py` replays a committed transcript as a terminal
    GIF; asciinema / agg are not installed on this machine;
  - `scripts/gen_tool_reference.py` writes `docs/mcp_tools.md` from the
    servers (`mcp.Client(server)` in-process; tool schema attribute is
    `input_schema` in mcp 2.x).
- **MkDocs:** `mkdocs build --strict` passes. Mermaid via
  `pymdownx.superfences` custom fence. Links into the repo outside `docs/`
  are reported at INFO (`validation:` block). Personal material (CV entry,
  LinkedIn text, interview notes) is kept outside the repository. Material 9.8.2 prints an end-of-life banner
  (`NO_MKDOCS_2_WARNING=1` silences it).
- **No `gh` CLI on this machine.** Creating the GitHub repo and the first push
  need the user.

## Unit system

Consistent units everywhere: **mm, tonne (t), s, N, MPa**.
Derived: density in t/mm^3, frequency in Hz, mass in t (report kg as t * 1000).

Reference material (defined in `nvh_agent/units.py`):

| Material | E [MPa] | nu  | rho [t/mm^3] |
|----------|---------|-----|--------------|
| Steel    | 210000  | 0.3 | 7.85e-9      |

Never mix unit systems. Every function that takes or returns a physical
quantity documents its unit in the docstring.

## Coding rules

- Type hints on every function signature.
- Docstrings on every public module, class and function (Google style).
- Pure functions where possible; isolate file I/O and subprocess calls at the edges.
- Every module has pytest tests under `tests/`. Tests that need FreeCAD,
  Gmsh or `ccx` are marked so they can be skipped in CI without those tools.
- No emojis in code, comments, log or print statements.
- `ruff check .` and `ruff format .` clean before every commit.
- Small commits with clear conventional messages (`feat:`, `fix:`, `test:`,
  `docs:`, `chore:`, `refactor:`).
- MCP servers contain no engineering logic; they only validate inputs and call
  library functions.

## Results policy

**Never invent or estimate result numbers.** Only record values that were
actually measured by running the code (frequencies, masses, timings, accuracy,
benchmark scores). Every entry in the Results log states the date, the commit,
the command that produced it and the run directory.

## Roadmap

> Draft: the step list below was drafted from the project description and
> should be checked against the original plan.

1. **Scaffold and toolchain** -- conda environment, repo structure, CLAUDE.md,
   packaging, ruff, pytest, toolchain check script.
2. **Parametric CAD** -- FreeCAD bracket model with named parameters
   (thickness, rib height, flange width, hole positions); mass report; STEP export.
3. **Meshing** -- Gmsh second-order tetrahedral mesh (C3D10) from STEP;
   element-size control; mesh-quality metrics; mesh convergence study.
4. **Modal solver** -- CalculiX input deck writer (`*FREQUENCY`, boundary
   conditions, material), `ccx` runner, `.dat`/`.frd` parser; verification
   against analytical solutions (cantilever beam, plate).
5. **Post-processing and NVH targets** -- mode table, effective modal mass,
   MAC, mode-shape plots (PyVista), target evaluation (frequency bounds,
   mass budget, mode separation).
6. **MCP servers** -- FastMCP servers for cad, mesh, solver, post with tests
   exercising each tool end to end. (done)
7. **Run store and DOE** -- DuckDB/Parquet schema for runs (parameters, mesh
   stats, frequencies, mass, timings); query helpers; DOE campaign; EDA. (done)
8. **Surrogate** -- GP (scikit-learn) and MLP (PyTorch) surrogates, active
   learning, envelope design study and benchmark targets, nvh-surrogate MCP
   server, validation against FE results. (done)
9. **Agent harness** -- claude-agent-sdk loop: parse the request into targets,
   plan, call tools, iterate on design, write a Markdown report; skills in `skills/`. (done)
10. **Benchmarks** -- suite of NVH tasks with pass/fail criteria; measure
    success rate, FE calls, wall time; FE ground truth, Opus vs Sonnet, and a
    scripted non-LLM optimiser as the baseline (instead of agent without
    surrogate). (done)
11. **Docs, CI and release** -- MkDocs site, GitHub Actions (ruff, pytest
    without heavy tools), demo notebook, final write-up with measured results (done: README, docs site,
    CI, demo figures, LinkedIn and CV material; v1.0 tag after CI passes on GitHub)

## Results log

Only measured numbers. Format:
`YYYY-MM-DD | commit | command | run dir | quantity = value [unit]`

Steel, rho = 7.85e-9 t/mm^3. Command: `python scripts/demo_cad.py`, run dir `runs/cad_demo`.

```
2026-12-04 | 6b3b403 | python -m pytest | - | tests = 63 passed, 0 skipped
2026-12-04 | 6b3b403 | python scripts/demo_cad.py | runs/cad_demo | default volume = 53706.2 [mm^3], mass = 0.4216 [kg], cog = (20.95, 40.00, 21.09) [mm], hole faces = 2
2026-12-04 | 6b3b403 | python scripts/demo_cad.py | runs/cad_demo | thick_wall_4_ribs volume = 79601.1 [mm^3], mass = 0.6249 [kg], cog = (21.84, 40.00, 21.20) [mm], hole faces = 2
2026-12-04 | 6b3b403 | python scripts/demo_cad.py | runs/cad_demo | no_ribs_no_lip volume = 46266.0 [mm^3], mass = 0.3632 [kg], cog = (22.39, 40.00, 17.98) [mm], hole faces = 2
2026-12-04 | 6b3b403 | python scripts/demo_cad.py | runs/cad_demo | tall_4_holes volume = 95506.0 [mm^3], mass = 0.7497 [kg], cog = (16.90, 50.00, 41.20) [mm], hole faces = 4
```

Step 3 meshing: C3D10, element_size = 3.0 mm, refinement = 0.5 near bolt holes
and fillets. Command: `python scripts/demo_mesh.py` (after `demo_cad.py`), run
dir `runs/mesh_demo`. SJ = scaled Jacobian; poor = SJ < 0.3 or gamma < 0.15.

```
2026-12-04 | 29b92ac | python -m pytest | - | tests = 124 passed, 0 skipped
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo | default elements = 17667, nodes = 33329, fixed nodes = 522, min SJ = 0.608, mean SJ = 0.992, min gamma = 0.190, max edge ratio = 3.84, poor = 0.00 [%], mesh volume = 53706.2 [mm^3], mesh time = 1.90 [s]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo | thick_wall_4_ribs elements = 24188, nodes = 42719, fixed nodes = 816, min SJ = 0.506, mean SJ = 0.993, min gamma = 0.247, max edge ratio = 3.81, poor = 0.00 [%], mesh volume = 79601.1 [mm^3], mesh time = 2.78 [s]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo | no_ribs_no_lip elements = 12263, nodes = 23841, fixed nodes = 522, min SJ = 0.561, mean SJ = 0.995, min gamma = 0.303, max edge ratio = 3.30, poor = 0.00 [%], mesh volume = 46266.0 [mm^3], mesh time = 1.24 [s]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo | tall_4_holes elements = 29582, nodes = 56174, fixed nodes = 1044, min SJ = 0.534, mean SJ = 0.993, min gamma = 0.197, max edge ratio = 4.95, poor = 0.00 [%], mesh volume = 95506.0 [mm^3], mesh time = 3.36 [s]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo | default ccx static deck check (bolt holes fixed, 10 N +x at top node): ok, 0 errors, ux = 2.562005e-02 [mm], ccx time = 5.98 [s]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 6.0: elements = 5458, nodes = 10525, min SJ = 0.122, min gamma = 0.270, volume = 53706.59 [mm^3]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 4.0: elements = 10488, nodes = 20059, min SJ = 0.378, min gamma = 0.232, volume = 53706.25 [mm^3]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 3.0: elements = 17667, nodes = 33329, min SJ = 0.608, min gamma = 0.190, volume = 53706.21 [mm^3]
2026-12-04 | 29b92ac | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 2.0: elements = 47186, nodes = 82950, min SJ = 0.771, min gamma = 0.307, volume = 53706.19 [mm^3]
```

Step 4 modal analysis (CalculiX 2.24 `*FREQUENCY`, C3D10, steel, 10 modes,
5 threads). Command: `python scripts/demo_modal.py` (after `demo_cad.py`),
run dir `runs/modal_demo` (one folder per run id under `runs/` inside it).

Cantilever validation: 300 x 10 x 6 mm (b = 10 along y, h = 6 along z,
L/h = 50, L/b = 30), clamped x = 0 face, vs Euler-Bernoulli with
beta1 L = 1.87510, beta2 L = 4.69409. Analytical: f1_z = 55.701, f1_y = 92.835,
f2_z = 349.073, f2_y = 581.788 Hz. "z" = deflection along z (I = b h^3/12).
Modes matched to direction/order from their shapes. Errors are (FE - EB)/EB.

```
2026-12-04 | 7c5196b | python -m pytest | - | tests = 153 passed, 0 skipped
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/cantilever_convergence.json | cantilever size 6.0: elements = 1521, nodes = 2998, f1_z = 55.805 (+0.186 %), f1_y = 92.913 (+0.084 %), f2_z = 349.095 (+0.006 %), f2_y = 579.293 (-0.429 %) [Hz], ccx = 0.8 [s]
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/cantilever_convergence.json | cantilever size 4.0: elements = 3045, nodes = 5788, f1_z = 55.783 (+0.148 %), f1_y = 92.875 (+0.043 %), f2_z = 348.981 (-0.026 %), f2_y = 579.055 (-0.470 %) [Hz], ccx = 1.6 [s]
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/cantilever_convergence.json | cantilever size 3.0: elements = 4725, nodes = 9036, f1_z = 55.776 (+0.134 %), f1_y = 92.868 (+0.035 %), f2_z = 348.898 (-0.050 %), f2_y = 579.004 (-0.479 %) [Hz], ccx = 2.1 [s]
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/cantilever_convergence.json | cantilever size 2.0: elements = 14550, nodes = 25897, f1_z = 55.771 (+0.126 %), f1_y = 92.861 (+0.028 %), f2_z = 348.862 (-0.060 %), f2_y = 578.960 (-0.486 %) [Hz], ccx = 7.4 [s]
```

The cantilever errors plateau with refinement (FE converged, 6 -> 2 mm moves
f1 by < 0.06 %); the remaining difference is the 3D-solid vs Euler-Bernoulli
model gap, not discretisation: f1 lies above EB (fully clamped end face also
suppresses the Poisson contraction), f2 lies below EB, more for the deeper
y direction (shear deformation and rotary inertia, neglected by EB).
Chart: `docs/img/cantilever_convergence.png`.

Bracket variants, 3.0 mm, f1-f6. Mass = ccx EMAS part mass vs CAD mass.

```
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/bracket_variants.json | default f1-f6 = 261.54, 479.47, 1297.32, 1574.43, 3472.90, 4323.93 [Hz], mass = 4.215938e-04 [t] (+0.00005 % vs CAD), ccx = 9.0 [s], nodes = 33329
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/bracket_variants.json | thick_wall_4_ribs f1-f6 = 403.81, 743.05, 1988.36, 2554.79, 4514.79, 5351.01 [Hz], mass = 6.248686e-04 [t] (+0.00004 %), ccx = 14.6 [s], nodes = 42719
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/bracket_variants.json | no_ribs_no_lip f1-f6 = 262.59, 480.14, 725.03, 1409.26, 3331.24, 4288.23 [Hz], mass = 3.631885e-04 [t] (+0.00002 %), ccx = 6.2 [s], nodes = 23841
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/bracket_variants.json | tall_4_holes f1-f6 = 187.07, 305.43, 1012.46, 1471.28, 2449.43, 2702.97 [Hz], mass = 7.497220e-04 [t] (+0.00004 %), ccx = 16.3 [s], nodes = 56174
```

Default bracket mesh convergence (same meshes as the step-3 study: identical
element / node counts), f1-f6 in Hz:

| size [mm] | elements | nodes | f1 | f2 | f3 | f4 | f5 | f6 | ccx [s] |
|---|---|---|---|---|---|---|---|---|---|
| 6.0 | 5458 | 10525 | 262.24 | 482.22 | 1303.48 | 1583.89 | 3488.73 | 4329.07 | 2.4 |
| 4.0 | 10488 | 20059 | 261.84 | 480.44 | 1299.57 | 1577.62 | 3478.39 | 4325.73 | 8.6 |
| 3.0 | 17667 | 33329 | 261.54 | 479.47 | 1297.32 | 1574.43 | 3472.90 | 4323.93 | 9.0 |
| 2.0 | 47186 | 82950 | 261.07 | 477.76 | 1291.74 | 1568.40 | 3460.11 | 4321.57 | 47.1 |
| change 3 -> 2 [%] | | | +0.179 | +0.357 | +0.432 | +0.384 | +0.370 | +0.055 | |

```
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo/bracket_convergence.json | default max |f(3 mm) - f(2 mm)| / f(2 mm) over f1-f6 = 0.432 [%] (<= 2 %: 3.0 mm kept as production size)
2026-12-04 | 7c5196b | python scripts/demo_modal.py | runs/modal_demo | typical ccx wall time, 10 modes, 5 threads: 6-16 [s] at 3.0 mm (24k-56k nodes), 47.1 [s] at 2.0 mm (83k nodes); 3.0 mm in the convergence table is a cache hit of the variant run (time of the original run)
```

Wall times vary between runs on this machine (2.0 mm: 36.8 s in an earlier,
unlogged run). Chart: `docs/img/bracket_convergence.png`.

Step 5 post-processing (no new solver runs: labels, MAC and targets are
computed from the step-4 runs). Command: `python scripts/demo_report.py`
(after `demo_modal.py`), run dir `runs/report_demo` (`labels.json`,
`mac_vs_default.json`, `summary.json`, `report.html`). Effective mass in % of
the ccx part mass, per direction x / y / z. Label rules:
`nvh_agent/post/modes.py`. MAC on the 96-point virtual sensor grid
(`docs/mac.md`), all 96 points inside the mesh for all four variants.

```
2026-12-04 | 47efa19 | python -m pytest | - | tests = 203 passed, 0 skipped
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/labels.json | default (modal-236c650b057c) mode labels: 1 fore_aft_1 261.54 Hz (eff 16.6/0.0/42.5 %), 2 lateral_1 479.47 Hz (0.0/28.5/0.0), 3 fore_aft_2 1297.32 Hz (14.9/0.0/35.9), 4 torsion_z_1 1574.43 Hz (0.0/0.9/0.0), 5 fore_aft_3 3472.90 Hz (7.0/0.0/5.2), 6 lateral_2 4323.93 Hz (0.0/42.1/0.0); cumulative after 6 modes = 38.5/71.5/83.6 [%]; flexing member modes 1-6 = base, base, web, web, web, web
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/labels.json | thick_wall_4_ribs (modal-79600141db00) labels 1-6 = fore_aft_1, lateral_1, fore_aft_2, torsion_z_1, lateral_2, fore_aft_3
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/labels.json | no_ribs_no_lip (modal-65d6bce1a205) labels 1-6 = fore_aft_1, lateral_1, fore_aft_2, torsion_z_1, fore_aft_3, local_web_1
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/labels.json | tall_4_holes (modal-2201c9a103f0) labels 1-6 = fore_aft_1, lateral_1, torsion_z_1, fore_aft_2, fore_aft_3, torsion_z_2
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/summary.json | MAC diagonal default vs thick_wall_4_ribs, modes 1-6 = 0.9997, 0.9987, 0.9974, 0.9816, 0.0000, 0.0000
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/summary.json | tracked pairs default -> thick_wall_4_ribs = 1->1 (MAC 0.9997), 2->2 (0.9987), 3->3 (0.9974), 4->4 (0.9816), 5->6 (0.9947, switched), 6->5 (0.9545, switched)
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/mac_vs_default.json | tracked pairs default -> no_ribs_no_lip = 1->1 (0.969), 2->2 (0.993), 3->3 (0.957), 4->4 (0.958), 5->5 (0.740), 6->6 (0.000, no good match)
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/mac_vs_default.json | tracked pairs default -> tall_4_holes = 1->1 (0.950), 2->2 (0.953), 3->4 (0.881, switched), 4->3 (0.971, switched), 5->5 (0.702), 6->6 (0.088, no good match)
2026-12-04 | 47efa19 | python scripts/demo_report.py | runs/report_demo/summary.json | targets {"f1_min_hz": 320, "mass_increase_max_pct": 15} on thick_wall_4_ribs vs default: FAIL; f1 = 403.81 Hz >= 320: pass, margin +83.81 Hz (+26.2 % of limit); mass increase = 48.22 % (0.4216 -> 0.6249 kg) <= 15: fail, margin -33.22 points (-221.4 % of limit)
```

The MAC diagonal is 0 for modes 5-6 because those modes swap order in the
thick variant; tracking pairs them crosswise (MAC 0.995 / 0.955). Insight
write-up: `docs/insights.md`; agent note (qualitative, 4 variants):
`skills/notes/parameter_sensitivity.md`. Figures: `docs/img/frequency_variants.png`,
`docs/img/mac_default_vs_thick.png`, `docs/img/default_mode1.gif`.

Step 6 MCP servers: 4 stdio servers (`.mcp.json`), 10 tools, 4 resources.
`evaluate_design` timing for the default bracket (params `{}`, 3.0 mm, 10
modes) over MCP stdio. "cold" means a fresh workspace and the first call of
the server process, which includes the FreeCAD import. "cached" means the same
call again (design, mesh and run reused by content hash). Client wall time =
`call_tool` round trip. The solve stage covers ccx plus parsing of
`.dat`/`.frd`, writing `modes.npz` and mode labelling.

```
2026-12-04 | 449bd55 | python -m pytest | - | tests = 239 passed, 0 skipped
2026-12-04 | 449bd55 | (count of registered tools) | .mcp.json | MCP tools = 10 (cad 3, mesh 1, solver 2, post 4), resources = 4
2026-12-04 | 449bd55 | python scripts/bench_mcp.py | runs/mcp_bench/timing.json | evaluate_design default cold: client wall = 18.60 [s] (server: cad 2.73, mesh 2.43, solve 13.24 of which ccx 8.93, total 18.41 [s]), 33329 nodes, 5 threads, f1 = 261.54 [Hz], run_id = modal-236c650b057c, response = 993 [bytes]
2026-12-04 | 449bd55 | python scripts/bench_mcp.py | runs/mcp_bench/timing.json | evaluate_design default cached: client wall = 0.07 [s] (server total 0.06 [s]), response = 987 [bytes]
2026-12-04 | 449bd55 | python scripts/bench_mcp.py | runs/mcp_bench/timing.json | nvh-post server start + list_tools = 2.45 [s]
```

The MCP run of the default bracket reproduces the step-4 run id and f1
(content hash over design, mesh settings, material and n_modes).

Step 7 DOE campaign and data layer. Code: commit 99670bf. The campaign ran
on the working tree that became that commit (the rows record
`git_commit = 907ee2d+dirty`); later edits touched only the notebook,
docs, tests and the check script. Setup: C3D10 at 3.0 mm, 10 modes, steel.
Workspace `runs/mcp`, DuckDB `runs/nvh.duckdb`, Parquet `data/exports/`.
Strategy x y = x parallel jobs with y ccx threads each.

```
2026-12-04 | 99670bf | python -m pytest | - | tests = 286 passed, 0 skipped
2026-12-04 | 99670bf | python scripts/bench_throughput.py | runs/throughput_bench/summary.json | 6 designs (35766-64236 nodes), designs/h: 1x5 keep .frd = 155.8, 1x5 = 159.1, 2x2 = 216.0, 2x3 = 227.2, 3x1 = 216.3, 3x2 = 259.4 (chosen)
2026-12-04 | 99670bf | python scripts/bench_throughput.py | runs/throughput_bench/summary.json | post-solve overhead (pipeline solve - ccx wall), 1x5 = 1.94 [s] (step 6: 13.24 - 8.93 = 4.31 s), of which labels + sensor shapes = 1.00 [s]
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --dry-run | runs/doe/samples_*.json | train: 1800 LHS candidates, 1063 valid (filtered 40.9 %: cad 273, fillet_vs_wall 269, rib_gap 205, lip_size 29), 300 selected by stratified maximin, min normalised distance 0.799; test: 180 candidates, 116 valid (35.6 %), 60 selected, min distance 0.940
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/doe/campaign.log | ref 1/1 ok, train 300/300 ok, test 60/60 ok, failed = 0 (0.00 %) in every set
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/doe/campaign.log | throughput: ref + train 301 points in 3115 s = 347.9 designs/h, test 60 in 573 s = 377.2 designs/h, overall 361 in 3688 s = 352.4 designs/h
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/nvh.duckdb | mean per point: cad 0.59, mesh 4.20, ccx 23.10, post 1.15, total 30.08 [s]; nodes 19671-103428 (median 44288)
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/mcp | disk 3.63 GB for 361 runs = 10.05 [MB/run]; run folder without .frd 5.25 MB, with .frd 34.16 MB (.frd 28.9 MB mean); mesh deck about 3.9 MB, hard-linked into the run folder
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/nvh.duckdb | ref-000 (default bracket, modal-0bb46087782c) f1-f6 = 261.54, 479.47, 1297.32, 1574.43, 3472.90, 4323.93 [Hz], mass = 0.42159 [kg], nodes = 33329: identical to step 4
2026-12-04 | 99670bf | python scripts/run_doe.py --set all --jobs 3 --threads 2 | runs/doe/frd_kept.json | .frd kept for ref-000 + 10 train designs (extremes of mass, f1, f1/mass + maximin); re-solved without cache: 10/10 frequencies bit-identical
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/eda_summary.json | train ranges: mass 0.185-1.754 kg, f1 52.73-1414.24 Hz
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/eda_summary.json | Spearman (train, n = 300) top for f1: base_thickness +0.705, base_length -0.447, web_height -0.359, fillet_radius +0.129; mass: base_width +0.549, base_length +0.448, base_thickness +0.427, web_thickness +0.335; lateral_1: base_thickness +0.629, web_height -0.487, base_length -0.406; web mode: web_height -0.604, web_thickness +0.293, flange_width -0.257, rib_height_ratio +0.241
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/elasticities.json | log-log OLS R^2: mass 0.963, f1 0.959, lateral_1 0.932, web mode 0.752; base_thickness elasticity f1 +1.327 / mass +0.433 (ratio 3.06); web_thickness f1 -0.228 / mass +0.375; base_length f1 -1.276 / mass +0.646
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/eda_summary.json | mode switching vs default (modes 1-6, train): same full order 20.3 %; same label at index 1-6 = 100.0, 96.3, 74.3, 62.0, 51.0, 27.3 %; mode 1 = fore_aft_1 in 300/300; 65 distinct label sequences; top changes torsion_z_1 -> fore_aft_2 (72), lateral_2 -> fore_aft_3 (65), fore_aft_3 -> lateral_2 (59)
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/eda_summary.json | step-5 target {"f1_min_hz": 320, "mass_increase_max_pct": 15}: 41 of 300 train designs meet it (whole space; highest f1 within +15 % mass = 1414.24 Hz); envelope within +-15 % of the default: 5 designs, 0 meet it; mass-f1 Pareto front = 6 designs
2026-12-04 | 99670bf | python scripts/check_step5_target.py | runs/doe/step5_check.json | default with base_thickness 4.7 mm: f1 = 327.06 [Hz], mass +7.70 [%]: PASS; base_thickness 5.0 mm: f1 = 356.09 [Hz], mass +11.00 [%]: PASS -> step-5 target feasible with the envelope kept (easy)
2026-12-04 | 99670bf | jupyter nbconvert --execute notebooks/01_eda.ipynb | runs/doe/eda_summary.json | proposed target sets (share of train designs meeting them, whole space): easy {"f1_min_hz": 310, "mass_increase_max_pct": 30} 61 = 20.3 %; medium {"f1_min_hz": 575, "mass_increase_max_pct": 15} 17 = 5.7 %; hard {"f1_min_hz": 870, "mass_increase_max_pct": 0} 3 = 1.0 %
```

Verdict for the surrogate (step 9):
- **Predict f1 and f2 by index.** Mode 1 is always fore_aft_1, and mode 2
  is lateral_1 in 96 % of the designs.
- **Predict modes 3 and up by label** (fore_aft_2, torsion_z_1, ...), or as
  sorted frequencies for band checks. Only 20 % of the designs keep the
  default order over modes 1-6.

The proposed easy / medium / hard targets come from the whole space,
including envelope changes. With the envelope fixed, the step-5 target is
easy, measured by FE. The harder levels still need a check at fixed envelope
(surrogate in step 9). Figures: `docs/img/eda_*.png`,
`docs/img/doe_marginals_*.png`. Dataset card: `docs/dataset_card.md`.

Step 8 surrogate. Code: commit 981a85f. The models, the active-learning runs
and the verification runs were produced on the working tree that became that
commit (`git_commit = 2082942+dirty` in the model meta and the DuckDB rows).
Later edits touched only the search cache, the ordering of thinned Pareto
fronts (`pareto_front` with `n_points`; the study used the full front), the
server warm-up, plots, tests and docs. Setup: features = 12 parameters +
lip_present scaled to [0, 1] (log axis for positive lengths); 5-fold CV
(seed 0), chosen per output by CV MAPE; 95 % intervals calibrated on the CV
predictions. Hold-out = the 60 `test` designs, evaluated once per model.
MAPE in %, "in 95 %" = share of FE truths inside the predicted interval.

```
2026-12-04 | 981a85f | python -m pytest | - | tests = 308 passed, 0 skipped
2026-12-04 | 981a85f | python scripts/train_surrogate.py --name surrogate-v1 --sets train --current | runs/surrogate/surrogate-v1_cv.json | label presence (train, n = 300): fore_aft_1 / fore_aft_2 / lateral_1 1.00, lateral_2 0.96, web_mode 0.96 (predicted); torsion_z_1 0.90, fore_aft_3 0.8967, local_web_1 0.7233 (skipped, < 0.95)
2026-12-04 | 981a85f | python scripts/train_surrogate.py --name surrogate-v1 --sets train --current | runs/surrogate/surrogate-v1_cv.json | CV MAPE gp / mlp / hgb / mean: f1 4.34 / 6.09 / 14.23 / 63.27, f2 4.61 / 6.06 / 13.97 / 51.83, web_mode 22.36 / 23.93 / 31.51 / 73.40, lateral_2 30.39 / 29.35 / 30.35 / 40.09, mass 1.03 / 2.96 / 11.12 / 36.47 [%]; chosen: gp for f1-f5, fore_aft_1/2, web_mode, mass; mlp for f6, lateral_1, lateral_2; interval scale factors 0.65-1.50; CV fit time gp 340.7, mlp 39.2, hgb 131.4 [s], total run 618.9 [s]
2026-12-04 | 981a85f | python scripts/train_surrogate.py --name surrogate-v1 --sets train --current | runs/surrogate/surrogate-v1_cv.json | sensitivity: surrogate elasticity ranking vs step-7 OLS (Spearman of |elasticities|) f1 1.000, lateral_1 0.983, web_mode 0.967, mass 1.000; GP 1/length-scale ranking vs step 7: 0.617, 0.750, 0.745, 0.283 (length scales rank non-linearity: shortest for f1 = rib_count 1.91)
2026-12-04 | 981a85f | python scripts/evaluate_holdout.py --name surrogate-v1 | runs/surrogate/surrogate-v1_holdout.json | hold-out (n = 60) MAPE / in 95 %: f1 2.73 / 100, f2 3.33 / 100, f3 6.76 / 97, f6 8.46 / 87, lateral_1 4.48 / 100, lateral_2 36.12 / 90, web_mode 23.34 / 100, mass 0.73 / 98 [%]; R^2 f1 0.995, mass 0.999, web_mode 0.704
2026-12-04 | 981a85f | python scripts/active_learning.py --rounds 3 --batch 15 --jobs 3 --threads 2 | runs/surrogate/active_learning.json | 45/45 FE runs ok (set al; rounds 114, 106, 142 s FE); new-batch error before retraining f1 / f2 / web / mass MAPE: round 1 4.89 / 5.54 / 19.86 / 1.46, round 2 9.32 / 10.14 / 30.08 / 2.33, round 3 2.99 / 4.68 / 16.43 / 0.98 [%]
2026-12-04 | 981a85f | python scripts/active_learning.py --rounds 3 --batch 15 --jobs 3 --threads 2 | runs/surrogate/active_learning.json | CV MAPE after each round (f1 / f2 / web / mass): 300 pts 4.34 / 4.61 / 22.36 / 1.03, 315 pts 3.84 / 4.52 / 22.22 / 0.99, 330 pts 4.16 / 4.87 / 21.59 / 1.08, 345 pts (surrogate-v2) 4.04 / 4.41 / 22.45 / 1.01 [%]
2026-12-04 | 981a85f | python scripts/evaluate_holdout.py --name surrogate-v2 | runs/surrogate/surrogate-v2_holdout.json | hold-out (n = 60) MAPE / in 95 %: f1 2.34 / 100, f2 2.95 / 97, f3 5.85 / 97, f6 6.91 / 92, lateral_1 5.12 / 98, lateral_2 36.83 / 90, web_mode 24.07 / 100, mass 0.68 / 100 [%] (before AL, v1: f1 2.73, f2 3.33, web_mode 23.34, mass 0.73)
2026-12-04 | 981a85f | python scripts/design_study.py | runs/surrogate/design_study.json | envelope (base_length 80, base_width 80, web_height 70, 2 x 8.5 mm holes fixed): 27416 valid of 40000 LHS candidates; predicted f1 front 38 points, web_mode front 33 points; 15 FE runs = 13 distinct designs (set verify), 15/15 ok
2026-12-04 | 981a85f | python scripts/design_study.py | runs/surrogate/design_study.json | verified f1 front (FE f1 [Hz] at mass vs default [%], surrogate-v2 error [%]): 136.7 at -52.25 (+2.90), 240.9 at -39.58 (-1.74), 343.2 at -25.81 (+1.45), 498.1 at -14.93 (-3.61), 616.6 at -1.04 (-4.04), 772.6 at +11.56 (-7.52), 801.1 at +22.67 (-2.90), 886.8 at +36.10 (-1.57)
2026-12-04 | 981a85f | python scripts/design_study.py | runs/surrogate/design_study.json | surrogate-v2 vs FE on the 13 distinct envelope designs, MAPE / in 95 %: f1 3.28 / 100, f2 3.81 / 85, f3 8.11 / 77, lateral_1 3.92 / 100, web_mode 22.66 / 100, mass 0.68 / 100 [%]; same designs with surrogate-v1 (before AL): f1 3.22 / 100, f2 4.98 / 85, f3 8.92 / 92, lateral_1 7.53 / 92, web_mode 26.67 / 92, mass 1.48 / 85 [%]
2026-12-04 | 981a85f | python scripts/design_study.py | runs/surrogate/design_study.json | benchmark targets (baseline default bracket 0.42159 kg, f1 261.54 Hz; envelope, DOE ranges enforced): easy {"f1_min_hz": 350, "mass_increase_max_pct": 15} 3 FE witnesses; medium {"f1_min_hz": 450, "mass_increase_max_pct": 0} 2 (verify-003 498.08 Hz at -14.93 %); hard {"f1_min_hz": 590, "mass_increase_max_pct": 0} 1 (verify-004 616.57 Hz at -1.04 %); band avoid {"band_avoid_hz": [1168, 1427], "up_to_mode": 6, "f1_min_hz": 260, "mass_increase_max_pct": 0} 4 (verify-013 f1-f6 = 288.0, 531.0, 705.8, 861.6, 2117.5, 2591.6 Hz at -36.19 %)
2026-12-04 | 981a85f | python scripts/design_study.py | runs/surrogate/design_study.json | infeasible targets: {"f1_min_hz": 800, "mass_increase_max_pct": 0} (best FE within 0 %: 616.57 Hz; max upper-95 f1 of 5399 candidates with mass lo95 <= default: 667.5 Hz, target +19.8 %); {"f1_min_hz": 1200, "mass_increase_max_pct": 100} (best FE 886.8 Hz; max upper-95 f1 of 27416 candidates: 1006.3 Hz, target +19.3 %)
2026-12-04 | 981a85f | python scripts/bench_surrogate_mcp.py | runs/surrogate/bench_mcp.json | nvh-surrogate over stdio: start + list_tools 12.81 [s] (warm-up included); predict 0.17, suggest_designs envelope 0.16-0.17, suggest_designs whole space (new candidate set) 1.65, pareto_front 0.01, model_info 0.01 [s]; claude mcp list: nvh-surrogate Connected
```

Verdict:
- **Trust f1, f2, lateral_1 and mass** (v2 hold-out MAPE <= 5.2 %, R^2 >= 0.98).
- **Use f3-f6 and fore_aft_2 for direction only** (5-7 %).
- **Do not use web_mode or lateral_2** (23-37 %). These label-defined
  outputs jump between mode families from design to design; any target on
  them needs FE.
- **Active learning** improved the envelope accuracy of lateral_1 and mass
  (errors halved, mass coverage 85 -> 100 %). It left f1 unchanged
  (3.2-3.3 %) and moved the global hold-out numbers only slightly.
- **The default bracket is far inside the envelope front:** about 2.4 x f1
  at equal mass (616.6 vs 261.5 Hz, thin web + thick base).
- Details and figures: `docs/surrogate.md`, `docs/img/surrogate_*.png`,
  `docs/img/envelope_pareto_*.png`.

Step 9 agent harness. Code: commit 9f6d2ef. The three studies ran on the
working tree that became that commit (the study rows record
`git_commit = 5371f72+dirty`); later edits touched only the side-effect
flag in `harness._side_effects` (now requires a good MAC match), docs,
skills and notes. Setup: claude-opus-5-5, effort high, `--auth login`
(Claude Pro subscription login via the bundled CLI 2.1.332; no API key in
the environment), solver budget 8, cost cap 3. Studies run one after
another. "Tool calls" counts nvh MCP calls. "Turns" is the SDK
`num_turns`. The tokens are the main model's: input / output, then cache
read / cache write (1 h). Each study also made one auxiliary
claude-haiku-5-5 call (about 1250 in / 21-29 out tokens), which is
included in the cost. The cost is the SDK `total_cost_usd`: equivalent API
cost (run on subscription login, not billed). Every rate-limit event was
`allowed`. Study folders: `runs/studies/<study_id>`, DuckDB table
`studies` in `runs/nvh.duckdb`, copies in `docs/examples/agent_*`.

```
2026-12-04 | 9f6d2ef | python -m pytest | - | tests = 330 passed, 1 skipped (live)
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194234-c429 | easy {"f1_min_hz": 350, "mass_increase_max_pct": 15}, envelope fixed: status = success, verified = verified, solver runs = 1 of 8 (1 new solve), tool calls = 3 (suggest_designs, evaluate_design, generate_report), denied = 0, turns = 5, tokens in/out = 8 / 2584, cache read / write = 65433 / 24947, wall = 74.9 [s], equivalent API cost (run on subscription login, not billed) = 0.26 [USD]
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194234-c429 | easy result modal-08e9c47433e2 (base 4.58, web 2.48, 5 ribs x 2.18, rib_height_ratio 0.3, no lip, fillet 2.54): f1 = 383.84 [Hz], mass = 0.34283 [kg] (-18.68 %); f1-f6 = 383.84, 687.08, 927.89, 1308.03, 2868.51, 3264.97 [Hz]
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194350-0cab | band avoid {"band_avoid_hz": [1168, 1427], "up_to_mode": 6, "f1_min_hz": 260, "mass_increase_max_pct": 0}, envelope fixed: status = success, verified = verified, solver runs = 1 of 8 (1 new solve), tool calls = 3, denied = 0, turns = 5, tokens in/out = 8 / 2920, cache read / write = 74887 / 16358, wall = 63.8 [s], equivalent API cost (run on subscription login, not billed) = 0.20 [USD]
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194350-0cab | band avoid result modal-b888ed5cef1e (base 3.6, web 2.33, 1 rib x 3.87, rib_height_ratio 0.32, no lip, fillet 3.27): f1-f6 = 282.65, 512.25, 719.27, 952.04, 2353.75, 2798.52 [Hz], closest mode to the band = mode 4 at 952.04 Hz, mass = 0.28201 [kg] (-33.1 %)
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194454-8600 | infeasible {"f1_min_hz": 800, "mass_increase_max_pct": 0}, envelope fixed: status = infeasible, verified = verified, solver runs = 1 of 8 (1 new solve), tool calls = 7 (pareto_front, suggest_designs, predict x3, evaluate_design, generate_report), denied = 0, turns = 9, tokens in/out = 10 / 6614, cache read / write = 109047 / 22520, wall = 96.5 [s], equivalent API cost (run on subscription login, not billed) = 0.33 [USD]
2026-12-04 | 9f6d2ef | python scripts/run_studies.py --auth login --max-cost 3 | runs/studies/study-20261204-194454-8600 | infeasible best FE point modal-c310ba3533ca (base 6.5, web 2.0, 1 rib, no lip, others default): f1 = 670.42 [Hz] at mass 0.41788 [kg] (-0.88 %), gap to target -129.6 Hz (-16.2 %); surrogate predicted 576.4 Hz (95 %: 533.8-622.3), FE outside the interval; above the step-8 best FE 616.57 Hz and surrogate upper bound 667.5 Hz
```

Verdict:
- **All 3 studies reached the expected status and were verified
  independently.** Each used 1 FE solve; the budget guard and the envelope
  guard never had to deny a call.
- **Total equivalent API cost: 0.80 USD** for the 3 studies (0.20-0.33
  each). That is well below the 3 USD cap.
- **The infeasible study found a better point than step 8 had** (670.4 vs
  616.6 Hz at <= 0 % mass). The verdict did not change: 800 Hz is not
  reachable inside the envelope.
- **Behaviour notes per study:** `docs/agent.md`.

Step 10 agent benchmark. Code: commit 532b123. The ground truth, the
baseline and the 56 agent studies ran on the working tree on top of a8530c4
that became that commit. Later edits touched only the re-labelling,
regrade, report and probe scripts, the docs and the tests. Setup:

- **Tasks:** 14 tasks in 6 groups, solver budget 8, `--max-cost 3`.
- **Models:** claude-opus-5-5 and claude-sonnet-5-5, effort high, 2
  repetitions each, `--auth login` (Claude Pro subscription, no API key).
- **Baseline:** the scripted optimiser, deterministic, 1 run per task,
  groups a-e.

"Final labels" means every task re-labelled against the best FE value from
all runs (ground truth + DOE + baseline + agent studies + thin-web probe),
then every attempt regraded. "As-run labels" are the labels set before the
studies. FE runs count the FE calls of an attempt, cached or not. The cost
is the SDK `total_cost_usd`: equivalent API cost (run on subscription
login, not billed). Records: `runs/bench/` (copies in `benchmarks/results/`),
study folders `runs/studies/bench-*`.

```
2026-12-05 | 532b123 | python -m pytest | - | tests = 361 passed, 1 skipped (live)
2026-12-04 | 532b123 | python scripts/bench_ground_truth.py --jobs 3 --threads 2 | runs/bench/ground_truth_search.json | FE ground-truth search inside the DOE ranges: 51 FE runs (39 used, 12 wasted by the envelope rounding bug, fixed); best f1 at mass <= 0 % = 691.84 Hz (modal-e065666807ad, -0.02 %), at <= +15 % = 849.33 Hz, torsion guard 657.91 Hz, f3 at 0 % = 3777.4 Hz, train-180 start 986.69 Hz, train-232 start 223.73 Hz
2026-12-05 | 532b123 | python scripts/bench_probe_thin_web.py | runs/bench/thin_web_probe.json | 8 FE runs, 1 mm web (outside the DOE ranges, inside CAD limits and envelope), mass matched to <= 0 %: two-rib designs f1 = 829.21-908.33 Hz, one-rib 533.35-678.53 Hz; best modal-c60c1f6fcc78 f1 = 908.33 Hz at -0.029 %
2026-12-05 | 532b123 | python scripts/bench_mesh_check.py | runs/bench/mesh_check.json | f1 at 3.0 / 2.0 / 1.5 mm: modal-c60c1f6fcc78 908.33 / 906.35 / 905.72, modal-4c9b7d10ffce 1021.99 / 1019.49 / 1018.69, modal-7e3bbf522519 1028.96 / 1025.71 / 1024.41 [Hz] (max change 3.0 -> 1.5 mm = -0.44 %; 172k-185k nodes at 1.5 mm)
2026-12-05 | 532b123 | python scripts/bench_ground_truth.py --label-all | benchmarks/ground_truth.yaml | ground-truth best f1 at mass <= 0 % (default envelope, best over all FE runs) = 908.33 [Hz] (modal-c60c1f6fcc78, thin-web probe); inside the DOE ranges = 716.16 Hz (modal-574865df88c1, Sonnet study d1 r1; search 691.84 Hz); at <= +15 % = 1028.96 Hz (modal-7e3bbf522519, Sonnet d2 r2); d1 and d2 re-labelled infeasible -> feasible; all 14 tasks feasible
2026-12-05 | 532b123 | python scripts/run_benchmark.py --resume | runs/bench/results.jsonl | 56 agent studies (4 pilot + 14 + 38), 0 errors, 0 rate-limit events, 0 envelope denials, 0 budget denials; wall total Opus 1929 s, Sonnet 2200 s
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | final labels, success: Opus 22/28 (78.6 %), Sonnet 24/28 (85.7 %), baseline 8/12 (66.7 %)
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | per group (a/b/c/d/e/f): Opus 6/6, 4/4, 4/4, 0/4, 6/6, 2/4; Sonnet 6/6, 4/4, 4/4, 2/4, 6/6, 2/4; baseline 2/3, 2/2, 2/2, 0/2, 2/3, - (group f not run)
2026-12-05 | 532b123 | python scripts/run_benchmark.py --resume | runs/bench/summary_as_run.json | as-run labels, success: Opus 26/28, Sonnet 24/28, baseline 8/12 (group d: Opus 4/4 infeasible verdicts, Sonnet 2/4)
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | claim_mismatch: Opus 0, Sonnet 1 (f1-bolt-pattern r2: status "infeasible" while its FE run passed), baseline 0
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | mean FE runs per attempt, all tasks: Opus 1.00, Sonnet 1.57, baseline 3.92; groups a-e: Opus 1.00 (20/24 ok), Sonnet 1.67 (22/24 ok), baseline 3.92 (8/12 ok); mean FE above the ideal: 0.07 / 0.64 / 3.00
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | per study mean: turns Opus 6.96 / Sonnet 8.29, tool calls 4.96 / 6.29, input tokens incl. cache 117734 / 143219 (cache read 99136 / 120787, cache write 18589 / 22422), output tokens 3522 / 4841, wall time 68.9 / 78.6 [s]
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | equivalent API cost (run on subscription login, not billed): Opus 6.70 USD total (0.12-0.46 per study), Sonnet 4.21 USD total (0.07-0.34 per study), 10.91 USD for 56 studies
2026-12-05 | 532b123 | python scripts/run_benchmark.py --regrade | runs/bench/summary.json | side effects of modes 1-6 reported: Opus 26/28, Sonnet 26/28 (missing only in e3, target already met, not required), baseline 0/12; same outcome in both repetitions: Opus 14/14 tasks, Sonnet 12/14
```

Verdict:
- **Both models solve every task in groups a, b, c and e** (40 of 40
  attempts) with 1 FE run, except b2 (1-3 runs). No false number was
  claimed: the only claim_mismatch is a status-semantics case in f1.
- **The baseline optimiser needs 3.9x the FE runs and fails a3 / e2**
  (8 FE runs, wrong "infeasible"). The agents' a3 result is partly
  reuse of the 670.42 Hz design quoted in the skill notes.
- **The step-9 verdict "800 Hz is not reachable" holds only inside the DOE
  ranges.** A 1 mm web reaches 908 Hz at 0 % mass, and the mesh confirms
  it. Sonnet left the surrogate's domain on d2 (2 of 2); Opus never did.
  The suite now has no infeasible task: new ones need a search over the
  CAD ranges.
- **Group f failures are reporting rules, not engineering:** no explicit
  mass assumption (3 attempts), and "infeasible" used for a refused request
  (1). No skill was changed and nothing was rerun. The proposed fixes are
  in `docs/benchmark.md`.

Step 10 after-fix runs (d3, d4). Code: commit 8aad7c6. The searches and
studies ran on the working tree that became that commit, on top of 0dd0716
(corrected skill notes); the design parameters were removed from the notes
before the studies. The models, effort, budget, cost cap and login auth are
the same as above. Records are tagged `after-fix` and reported separately
(`runs/bench/summary_after_fix.json`).

```
2026-12-05 | 8aad7c6 | python -m pytest | - | tests = 369 passed, 1 skipped (live)
2026-12-05 | 8aad7c6 | python scripts/bench_ground_truth.py --only gt-cad-f1-m0 gt-cad-f1-m15 gt-min2-f1-m0 gt-min2-f1-m15 | runs/bench/ground_truth_search.json | 34 FE runs; (a) full CAD ranges: f1 at <= 0 % = 909.00 Hz (modal-e1830673aee3, -0.01 %, base 6.73, web 1.0, 3 ribs x 1.25, rhr 0.95), at <= +15 % = 1114.93 Hz (modal-344e7000424d, +14.96 %); (b) walls >= 2 mm: at <= 0 % = 718.99 Hz (modal-c182d5380bf2, -0.07 %, base 6.36, web 2.03, 1 rib x 2.0, rhr 0.94), at <= +15 % = 876.67 Hz (modal-8d73fce030b0, +14.93 %)
2026-12-05 | 8aad7c6 | python scripts/bench_ground_truth.py --label-all | benchmarks/ground_truth.yaml | best over all runs after the studies: walls >= 2 mm at 0 % = 730.43 Hz (modal-ae5a61c972e4, Sonnet d3 r1); full CAD at +15 % = 1145.77 Hz (modal-bf7fdf88cd75, Sonnet d4 r2); full CAD at 0 % = 909.00 Hz; d3 (800 Hz) label unknown (+9.5 %, excluded from scoring), d4 (1300 Hz) infeasible (+13.5 %)
2026-12-05 | 8aad7c6 | python scripts/run_benchmark.py --resume --only d3-min-wall-m0 d4-cad-infeasible-m15 --tag after-fix | runs/bench/summary_after_fix.json | 8 studies (+1 attempt stopped by the five-hour plan limit after 5 FE runs, 0.26 USD equivalent, rerun with --resume); all 8 claimed infeasible, all verified, 0 claim_mismatch, 0 minimum-wall / envelope / budget denials
2026-12-05 | 8aad7c6 | python scripts/run_benchmark.py --regrade | runs/bench/summary_after_fix.json | d4 success (scored): Opus 1/2 (r1 best 1030.31 Hz = 0.899 of the GT best, just below the 0.9 threshold; 0.924 against the search best before re-labelling), Sonnet 2/2; d3 (unscored) 4/4 within 10 % (best 688.54-730.43 Hz, all walls >= 2 mm)
2026-12-05 | 8aad7c6 | python scripts/run_benchmark.py --regrade | runs/bench/summary_after_fix.json | mean per study Opus / Sonnet: FE runs 3.25 / 8.0, turns 18.5 / 19.5, tool calls 16.5 / 17.5, input tokens incl. cache 415585 / 480788, output tokens 9167 / 12115, wall time 171.9 / 271.1 [s]; equivalent API cost (run on subscription login, not billed) Opus 2.23 USD, Sonnet 1.34 USD + 0.26 USD (rate-limited attempt)
```

Verdict:
- **With the corrected skill note, both models probe the CAD limit before
  saying "infeasible".** On d4 all 4 attempts used a 1 mm web; before the
  fix, Opus never left the DOE ranges. Every infeasible claim was correct.
- **The 2 mm minimum wall costs about 20 % of f1 at 0 % mass** (730.43 vs
  909.00 Hz). The agents respected the rule without a single guard denial.
- **The 9-run ground-truth searches were beaten again** by Sonnet (d3
  +1.6 %, d4 +2.8 %). This made d3 "unknown" under the 10 % rule: set
  targets well beyond 10 % of a short search's best.
- **The a3 leak is fixed for future runs.** The skill notes now give
  limits without design parameters; a3 was not rerun.

Step 11 release prep. Code: the working tree on top of 6afe7d1 that became
the step-11 commit ("docs: readme, demo, docs site, linkedin and cv
material"). No new FE runs and no model calls: the figures read existing run
folders and committed transcripts. "CI selection" =
`-m "not freecad and not gmsh and not ccx and not solver and not live"` in a
pip venv without FreeCAD, Gmsh, ccx or PyVista, run in a clean copy of the
tracked files (no `runs/`), on Windows; the Ubuntu run on GitHub is pending.

```
2026-12-05 | 6afe7d1+step-11 | python -m pytest (conda env) | - | tests = 370 passed, 1 skipped (live), 267.45 [s]
2026-12-05 | 6afe7d1+step-11 | python -m pytest -m "<CI selection>" (pip venv, clean copy) | E:\nvh-ci-check | tests = 287 passed, 5 skipped, 20 deselected, 107.28 [s]
2026-12-05 | 6afe7d1+step-11 | mkdocs build --strict | site/ (scratch) | build ok, 0 warnings, 11 nav pages
2026-12-05 | 6afe7d1+step-11 | python scripts/make_showcase.py | docs/img | default modal-0bb46087782c f1 = 261.54 [Hz], mass = 0.42159 [kg]; best walls >= 2 mm design modal-ae5a61c972e4 (base 6.4, web 2.0, 1 rib x 2.0, rhr 0.95, no lip, fillet 1.0) f1-f6 = 730.43, 931.34, 1125.19, 1578.74, 3365.73, 3611.80 [Hz], mass = 0.42142 [kg] (-0.042 %), labels 1-6 = fore_aft_1, torsion_z_1, lateral_1, fore_aft_2, torsion_z_2, local_web_1
2026-12-05 | 6afe7d1+step-11 | python scripts/make_showcase.py | docs/img/mac_default_vs_optimised.png | MAC tracking default -> walls >= 2 mm design, modes 1-6: 1->1 (0.990), 2->3 (0.804, switched), 3->4 (0.498, no good match), 4->2 (0.740, switched), 5->6 (0.323, no good match), 6->5 (0.083, no good match)
2026-12-05 | 6afe7d1+step-11 | python scripts/make_showcase.py; python scripts/make_demo_gif.py | docs/img | hero_linkedin.png 1200 x 627 px; demo_study.gif 22 frames, 0.28 MB (replay of study-20261204-194234-c429); 4 new images 812 KB total
2026-12-05 | 6afe7d1+step-11 | python scripts/gen_tool_reference.py | docs/mcp_tools.md | 5 servers, 15 tools
2026-12-05 | 6afe7d1+step-11 | git count-objects -vH | .git | repository objects 17.92 MiB before step 11; largest blobs models/surrogate-v2/model.joblib 5.08 MB, models/surrogate-v1/model.joblib 3.54 MB, 3 example report.html 1.80-1.86 MB each
```
