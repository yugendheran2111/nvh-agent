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
`C:\ProgramData\anaconda3`. `conda` is not on the Git Bash PATH; call
`C:\ProgramData\anaconda3\Scripts\conda.exe` directly.

**Locations (keep everything off C:, it is nearly full):**

- Env: `E:\conda\envs\nvh-agent` (created with `-p`, see below).
- Package cache: `E:\conda\pkgs`.
- User `%USERPROFILE%\.condarc` sets `pkgs_dirs: [E:\conda\pkgs]` and
  `envs_dirs: [E:\conda\envs]` (set via `conda config --add`).

**Create / run:**

```
conda env create -f environment.yml -p E:\conda\envs\nvh-agent
conda run --no-capture-output -p E:\conda\envs\nvh-agent python -m pytest
pip install -e . --no-deps      # inside the env, once, so scripts can import nvh_agent
python scripts/check_toolchain.py   # must report 15/15
```

Always use `-p E:\conda\envs\nvh-agent`, not `-n nvh-agent`: a stale
`%USERPROFILE%\.conda\envs\nvh-agent` folder once made `-n` resolve to C:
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
- A first install with the cache on C: produced corrupted (truncated) Qt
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
6. **Run store** -- DuckDB/Parquet schema for runs (parameters, mesh stats,
   frequencies, mass, timings); query helpers.
7. **MCP servers** -- FastMCP servers for cad, mesh, solver, post with tests
   exercising each tool end to end.
8. **Agent harness** -- claude-agent-sdk loop: parse the request into targets,
   plan, call tools, iterate on design, write a Markdown report; skills in `skills/`.
9. **Surrogate** -- design of experiments over CAD parameters, GP
   (scikit-learn) and MLP (PyTorch) surrogates, surrogate MCP server,
   validation against FE results.
10. **Benchmarks** -- suite of NVH tasks with pass/fail criteria; measure
    success rate, FE calls, wall time; agent with vs without surrogate.
11. **Docs, CI and release** -- MkDocs site, GitHub Actions (ruff, pytest
    without heavy tools), demo notebook, final write-up with measured results.

## Results log

Only measured numbers. Format:
`YYYY-MM-DD | commit | command | run dir | quantity = value [unit]`

Steel, rho = 7.85e-9 t/mm^3. Command: `python scripts/demo_cad.py`, run dir `runs/cad_demo`.

```
2026-12-04 | be8818b | python -m pytest | - | tests = 63 passed, 0 skipped
2026-12-04 | be8818b | python scripts/demo_cad.py | runs/cad_demo | default volume = 53706.2 [mm^3], mass = 0.4216 [kg], cog = (20.95, 40.00, 21.09) [mm], hole faces = 2
2026-12-04 | be8818b | python scripts/demo_cad.py | runs/cad_demo | thick_wall_4_ribs volume = 79601.1 [mm^3], mass = 0.6249 [kg], cog = (21.84, 40.00, 21.20) [mm], hole faces = 2
2026-12-04 | be8818b | python scripts/demo_cad.py | runs/cad_demo | no_ribs_no_lip volume = 46266.0 [mm^3], mass = 0.3632 [kg], cog = (22.39, 40.00, 17.98) [mm], hole faces = 2
2026-12-04 | be8818b | python scripts/demo_cad.py | runs/cad_demo | tall_4_holes volume = 95506.0 [mm^3], mass = 0.7497 [kg], cog = (16.90, 50.00, 41.20) [mm], hole faces = 4
```

Step 3 meshing: C3D10, element_size = 3.0 mm, refinement = 0.5 near bolt holes
and fillets. Command: `python scripts/demo_mesh.py` (after `demo_cad.py`), run
dir `runs/mesh_demo`. SJ = scaled Jacobian; poor = SJ < 0.3 or gamma < 0.15.

```
2026-12-04 | bcfe2be | python -m pytest | - | tests = 124 passed, 0 skipped
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo | default elements = 17667, nodes = 33329, fixed nodes = 522, min SJ = 0.608, mean SJ = 0.992, min gamma = 0.190, max edge ratio = 3.84, poor = 0.00 [%], mesh volume = 53706.2 [mm^3], mesh time = 1.90 [s]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo | thick_wall_4_ribs elements = 24188, nodes = 42719, fixed nodes = 816, min SJ = 0.506, mean SJ = 0.993, min gamma = 0.247, max edge ratio = 3.81, poor = 0.00 [%], mesh volume = 79601.1 [mm^3], mesh time = 2.78 [s]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo | no_ribs_no_lip elements = 12263, nodes = 23841, fixed nodes = 522, min SJ = 0.561, mean SJ = 0.995, min gamma = 0.303, max edge ratio = 3.30, poor = 0.00 [%], mesh volume = 46266.0 [mm^3], mesh time = 1.24 [s]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo | tall_4_holes elements = 29582, nodes = 56174, fixed nodes = 1044, min SJ = 0.534, mean SJ = 0.993, min gamma = 0.197, max edge ratio = 4.95, poor = 0.00 [%], mesh volume = 95506.0 [mm^3], mesh time = 3.36 [s]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo | default ccx static deck check (bolt holes fixed, 10 N +x at top node): ok, 0 errors, ux = 2.562005e-02 [mm], ccx time = 5.98 [s]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 6.0: elements = 5458, nodes = 10525, min SJ = 0.122, min gamma = 0.270, volume = 53706.59 [mm^3]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 4.0: elements = 10488, nodes = 20059, min SJ = 0.378, min gamma = 0.232, volume = 53706.25 [mm^3]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 3.0: elements = 17667, nodes = 33329, min SJ = 0.608, min gamma = 0.190, volume = 53706.21 [mm^3]
2026-12-04 | bcfe2be | python scripts/demo_mesh.py | runs/mesh_demo/default_convergence.json | default size 2.0: elements = 47186, nodes = 82950, min SJ = 0.771, min gamma = 0.307, volume = 53706.19 [mm^3]
```
