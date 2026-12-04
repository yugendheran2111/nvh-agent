# NVH-Agent

Agentic CAE workflow for modal analysis of automotive body and chassis
components. An engineer states a goal in plain language, for example
"raise the first mode of this bracket above 45 Hz with less than 5% added
mass"; an LLM agent edits parametric CAD, meshes, runs a modal finite element
analysis, evaluates the result against NVH targets and writes a report.

Each engineering tool (CAD, meshing, solver, post-processing, surrogate) is
exposed through its own MCP server.

**Status:** project scaffold. No results yet.

## Toolchain

FreeCAD, Gmsh, CalculiX, numpy/scipy/pandas, PyVista, matplotlib,
DuckDB/Parquet, scikit-learn, PyTorch, MCP Python SDK, Claude Agent SDK.

## Setup

```bash
conda env create -f environment.yml
conda activate nvh-agent
pip install -e . --no-deps
python scripts/check_toolchain.py
pytest
```

See [CLAUDE.md](CLAUDE.md) for architecture, conventions and roadmap.
