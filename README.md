# NVH-Agent

[![CI](https://github.com/yugendheran2111/nvh-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/yugendheran2111/nvh-agent/actions/workflows/ci.yml)
[![docs](https://github.com/yugendheran2111/nvh-agent/actions/workflows/docs.yml/badge.svg)](https://yugendheran2111.github.io/nvh-agent/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**An LLM agent that runs modal (NVH) design studies end to end: parametric CAD, meshing,
CalculiX FE and reporting, each behind its own MCP server, with every claim checked
against FE.**

![Replay of a recorded agent study: request, surrogate screening, one FE run, verified result](docs/img/demo_study.gif)

*Replay of the recorded step-9 study `study-20261204-194234-c429` (claude-opus-5-5). Every
line comes from the committed transcript; tool JSON is condensed and timing compressed.*

## What it does

You give the agent a request in plain language, for example "raise f1 of this bracket to at
least 350 Hz with at most 15 % added mass, outer dimensions and bolt pattern fixed". The
agent changes a parametric FreeCAD model, meshes it with second-order tetrahedra (Gmsh,
C3D10), solves the modes with CalculiX (`*FREQUENCY`) and tracks the mode shapes against
the baseline (MAC). It then writes a report with the side effects on modes 1-6.

A surrogate trained on 345 FE runs screens candidates before any FE solve. Harness hooks
enforce the solver budget, the packaging envelope and a minimum wall thickness, whatever the
prompt says. An independent verifier re-reads every claimed number from the run store.

## Architecture

```mermaid
flowchart TD
    E["Engineer<br/>plain-language request"] --> H
    subgraph H["Agent harness (Claude Agent SDK)"]
        direction LR
        P["request parser<br/>targets, envelope, min wall"]
        S["skills<br/>modal-check, design-change, report"]
        G["PreToolUse hooks<br/>solver budget, envelope, min wall"]
        V["independent verification<br/>claims vs run store"]
    end
    H -- "MCP (stdio)" --> CAD & MESH & SOL & POST & SUR
    CAD["nvh-cad"] --> FC["FreeCAD<br/>parametric bracket, STEP, mass"]
    MESH["nvh-mesh"] --> GM["Gmsh<br/>C3D10 mesh, quality checks"]
    SOL["nvh-solver"] --> CCX["CalculiX ccx<br/>*FREQUENCY, .dat/.frd parser"]
    POST["nvh-post"] --> PV["post-processing<br/>targets, MAC, reports"]
    SUR["nvh-surrogate"] --> ML["GP / MLP surrogate<br/>predict, suggest, Pareto"]
    FC & GM & CCX & PV & ML --> DB[("DuckDB / Parquet<br/>run store")]
    V -. reads .-> DB
```

![NVH-Agent architecture: engineer request, agent harness, five MCP servers, DuckDB run store, verified report](docs/img/architecture_linkedin.png)

Each MCP server is a thin wrapper: it validates inputs and calls pure library code in
`nvh_agent/`. The full tool list with parameters is in
[docs/mcp_tools.md](docs/mcp_tools.md), generated from the server docstrings.

## Key results

Every number below was measured by running the code. Each one is logged with its date,
commit, command and run directory in the Results log of [CLAUDE.md](CLAUDE.md). Units: mm,
Hz, kg. Steel, C3D10 at 3.0 mm unless stated.

| What | Result | Condition |
|---|---|---|
| Solver validation | f1 error +0.134 % (bending in z), +0.035 % (y); f2 error -0.050 % (z), -0.479 % (y) | 300 x 10 x 6 mm cantilever vs Euler-Bernoulli, 3.0 mm mesh; the remaining gap is the 3D-solid vs beam model, not discretisation |
| Mass check | ccx part mass vs CAD mass: +0.00005 % | default bracket; every run is checked against a 0.5 % tolerance |
| Mesh convergence | max change of f1-f6 from 3 mm to 2 mm: 0.432 % | default bracket; 3.0 mm kept as the production size |
| DOE campaign | 361 FE runs, 0 failed, 352.4 designs/h | 1 reference + 300 train + 60 test designs; 3 parallel jobs x 2 ccx threads on a 6-core laptop |
| Surrogate (hold-out, n = 60) | MAPE f1 2.34 %, f2 2.95 %, mass 0.68 % | surrogate-v2; **not** usable for the web mode (24.07 %) or lateral_2 (36.83 %) |
| Best FE-verified design | f1 730.43 Hz vs 261.54 Hz for the default, at 0.42142 vs 0.42159 kg | mass <= default, envelope and bolt pattern fixed, **every wall >= 2 mm**; found by an agent study (Sonnet, task d3) |
| Benchmark success | Opus 22 / 28 (78.6 %), Sonnet 24 / 28 (85.7 %), scripted optimiser 8 / 12 (66.7 %) | 14 tasks x 2 repetitions, final labels; the optimiser runs only the 12 tasks of groups a-e |
| False claims | claim mismatches: Opus 0, Sonnet 1 | the one mismatch is a status ("infeasible" while its FE run passed); no false number was claimed |
| FE runs per task | Opus 1.00, Sonnet 1.67, scripted optimiser 3.92 | mean per attempt, groups a-e |

![Mode 1 of the default bracket and of the agent design with walls >= 2 mm](docs/img/mode1_default_vs_optimised.png)

More figures: [MAC default vs agent design](docs/img/mac_default_vs_optimised.png),
[surrogate Pareto front](docs/img/envelope_pareto_f1.png),
[benchmark success by group](docs/img/bench_success_by_group.png),
[mode-1 animation](docs/img/default_mode1.gif).

## Example: request to verified result

Request (step-9 easy study, claude-opus-5-5, solver budget 8):

> Raise f1 of the default bracket to at least 350 Hz with at most 15% added mass; packaging
> envelope fixed (outer dimensions and bolt pattern).

The agent called `suggest_designs` once (surrogate: f1 384.2 Hz, 95 % interval 353.8-417.2),
checked the top candidate with one `evaluate_design` FE run, then wrote the report. An
excerpt from [docs/examples/agent_easy/report.md](docs/examples/agent_easy/report.md):

> The redesign meets both targets in the FE solve: **f1 = 383.84 Hz (target: at least
> 350 Hz)**, and the bracket is **18.68 % lighter** than the default instead of up to 15 %
> heavier. The outer dimensions and bolt pattern are unchanged.
>
> | mode | baseline | chosen |
> |---|---|---|
> | 1 | 261.54 fore_aft_1 | 383.84 fore_aft_1 |
> | 2 | 479.47 lateral_1 | 687.08 lateral_1 |
> | 3 | 1297.32 fore_aft_2 | 927.89 fore_aft_2 |

The harness then checked the claim against the run store: status `verified`. That study
used 1 FE solve, 3 tool calls and 5 turns, and took 74.9 s. Its equivalent API cost was
0.26 USD (run on subscription login, not billed).

## Limitations

- **Modal analysis only.** No stress, durability, crash or manufacturability checks. The
  minimum-wall rule is a stand-in for manufacturing constraints, not a process model. A 1 mm
  web (the CAD minimum) gives the highest f1 but is not a realistic part without a strength
  check.
- **One part family.** A parametric steel L-bracket with 12 parameters, bolt holes fixed. The
  agent, tools and benchmark have not been tried on other geometry.
- **Open-source solver.** CalculiX 2.24 with C3D10 elements, validated here against beam
  theory and mesh convergence, not against test data or a commercial solver.
- **Small benchmark.** 14 tasks with 28 studies per model in the main run, plus 4 after-fix
  studies per model. Differences of one or two attempts between models are within noise.
- **Short ground-truth searches, beaten by the agents.** The FE ground truth comes from short
  searches of 9-12 FE runs per family. Agent studies found better designs more than once: on
  d1/d2 (both re-labelled from infeasible to feasible), and on the after-fix tasks d3
  (+1.6 %) and d4 (+2.8 %). Feasibility labels are only as good as the best design found so
  far. Details: [docs/benchmark.md](docs/benchmark.md).
- **Developed and tested on Windows 11 only.** CI runs the unit tests on Ubuntu without
  FreeCAD, Gmsh or CalculiX.

## How this would scale in industry

- **Same MCP interface, commercial tools behind it.** The agent only sees tool names, typed
  parameters and JSON results. A `mesh_design` backed by ANSA or HyperMesh, or a `run_modal`
  backed by Nastran SOL 103 or Abaqus `*FREQUENCY`, would keep the same contract. The hooks,
  the verifier and the benchmark would not change.
- **Company LLM gateway.** The harness talks to one model endpoint through the Claude Agent
  SDK. In a company this would be the approved gateway, with the solver and data staying on
  internal compute.
- **The benchmark as a regression test.** Every change to a skill, prompt, hook or model
  would rerun the task suite in CI and be compared on success, false claims and FE runs per
  task, before it reaches engineers. The after-fix runs here are a small example of that
  workflow.

## Quickstart

Requirements: [conda](https://docs.conda.io) (Miniforge or Anaconda), several GB of free disk
for the environment (FreeCAD, VTK, PyTorch CPU), and a Claude login for agent studies.

```bash
git clone https://github.com/yugendheran2111/nvh-agent.git
cd nvh-agent
conda env create -f environment.yml -p ./.conda-env    # or -n nvh-agent
conda activate ./.conda-env
pip install -e . --no-deps
python scripts/check_toolchain.py        # FreeCAD, Gmsh, ccx, PyVista, ... (15 checks)
python scripts/write_mcp_config.py       # writes .mcp.json for this machine (not committed)
python -m pytest                         # full suite, needs the toolchain
```

Run a study (uses your Claude login through the bundled CLI, `--auth login`):

```bash
nvh-agent "Raise f1 of the default bracket to at least 350 Hz with at most 15% added mass; packaging envelope fixed (outer dimensions and bolt pattern)." --auth login --solver-budget 8
```

A fresh checkout has no FE runs to reuse, so every design is solved from scratch. Measured
on the dev laptop: 18.60 s for the default bracket over MCP (first call, CAD + mesh + ccx), and
30.08 s mean per design in the DOE campaign (3 jobs in parallel).

### Windows notes (tested)

- Keep the conda env and package cache on a disk with space. The env was built with
  `conda env create -f environment.yml -p <path>`. Use `-p` consistently, because a stale env
  folder under the user profile once made `-n` resolve to the wrong place.
- `environment.yml` pins `soqt6` and uses the headless `matplotlib-base` / `vtk-base`.
  Without these, Qt5 and Qt6 packages clash on install. Do not remove the pins.
- FreeCAD's Python modules are not on `sys.path`. The code imports them through
  `nvh_agent.cad.freecad_env.import_freecad()`.
- MCP clients start the env's `python.exe` without `conda activate`. `nvh_agent` puts the
  env's DLL directories on PATH at import, and `run_ccx` does the same for `ccx`.
- `ccx` resolves `*INCLUDE` against its working directory, so job names must not contain
  spaces. `run_ccx` handles both.

### Linux note (not tested)

The same `environment.yml` should resolve from conda-forge on linux-64: FreeCAD, Gmsh and
CalculiX are packaged there. The full toolchain has not been run on Linux. Off-screen PyVista
rendering may need OSMesa or `xvfb-run`. CI covers only the tests that need none of these
tools:

```bash
pip install -r requirements-ci.txt
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
pip install -e . --no-deps
python -m pytest -m "not freecad and not gmsh and not ccx and not solver and not live"
```

## Tests

```bash
python -m pytest                                   # everything (toolchain needed)
python -m pytest -m "not freecad and not gmsh and not ccx and not solver and not live"
NVH_LIVE=1 python -m pytest -m live                # one real agent study (uses your plan)
ruff check . && ruff format --check .
```

Markers: `freecad`, `gmsh`, `ccx`, `solver` (end-to-end FE) and `live` (calls the model).
CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs ruff and the unmarked tests
on Ubuntu with Python 3.11.

## Repository layout

```
nvh_agent/{cad,mesh,solver,post,data,surrogate,agent}/   library code
mcp_servers/     one MCP server per tool (cad, mesh, solver, post, surrogate)
skills/          agent skills and the parameter-sensitivity note
benchmarks/      tasks (YAML), ground truth, checker, scripted optimiser, results
scripts/         demos, DOE, training, benchmark runners, figure generators
tests/           pytest suite
models/          trained surrogates (surrogate-v1, surrogate-v2; current.json selects)
data/exports/    Parquet export of the run store (421 designs)
docs/            MkDocs site, figures, example studies
runs/            run outputs (not in git)
```

## Third-party tools

The code in this repository is MIT licensed ([LICENSE](LICENSE)). It calls external tools
that are installed separately through conda-forge and are **not redistributed here**:

- [FreeCAD](https://www.freecad.org) (LGPL-2.1-or-later), imported as a library for CAD;
- [Gmsh](https://gmsh.info) (GPL-2.0-or-later), used through its Python API for meshing;
- [CalculiX](http://www.calculix.de) `ccx` (GPL-2.0), run as a separate program for the FE
  solve.

Python dependencies (numpy, scipy, pandas, PyVista/VTK, scikit-learn, PyTorch, DuckDB, the
MCP SDK, the Claude Agent SDK and others) keep their own licenses.

## Documentation

The docs site covers the overview, architecture, MCP tool reference, validation, dataset,
surrogate, agent harness, benchmark, insights and limitations. With GitHub Pages enabled it is served at
https://yugendheran2111.github.io/nvh-agent/;
build it locally with `mkdocs serve`. The development log with all measured results is [CLAUDE.md](CLAUDE.md).
