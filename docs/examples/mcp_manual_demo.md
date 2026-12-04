# Manual MCP demo in Claude Code

The four NVH MCP servers (`nvh-cad`, `nvh-mesh`, `nvh-solver`, `nvh-post`)
are registered in `.mcp.json` at the project root. They start with the env's
`python.exe` directly, so no `conda activate` is needed.

## 1. Check that the servers load

From the repository root:

```
claude mcp list
```

Expected: four lines ending in `- ✓ Connected`, one each for `nvh-cad`,
`nvh-mesh`, `nvh-solver` and `nvh-post`. On the first start in this project,
Claude Code asks you to approve the project's `.mcp.json` servers. Inside a
session, `/mcp` shows the same list with the tools and resources.

Artifacts go to `runs/mcp/` (designs, meshes, runs, reports). The registry
and the audit trail of every tool call are in `runs/mcp/registry/`
(`index.json`, `audit.jsonl`).

## 2. Requests to type

Paste one at a time. The expected times are measured on this machine at
3 mm: about 16-20 s per new design, about 0.1 s when cached.

### Request A: two designs, modal analysis, MAC comparison (individual tools)

> Using the nvh MCP tools step by step (not evaluate_design): read the
> parameter schema, build the default bracket and a variant with
> wall_thickness 1 mm thicker than the default, mesh both at 3 mm, check the
> estimated solver cost, run the modal analysis on both, and compare them with
> MAC. Give me a table of f1-f6 with mode labels for both designs, the MAC of
> each tracked pair, any mode switches, and the mass change in %.

What it exercises: `get_parameter_schema`, `build_design` (x2),
`mesh_design` (x2), `estimate_cost`, `run_modal` (x2), `compare_runs`.

### Request B: target-driven iteration with evaluate_design

> Read nvh://results/baseline and nvh://notes/parameter_sensitivity. Then,
> using evaluate_design with the default bracket as baseline, find a design
> that raises the first mode above 320 Hz with at most 15 % added mass
> (targets {"f1_min_hz": 320, "mass_increase_max_pct": 15}). Try at most 4
> designs, explain each change from the mode labels, and finish with a
> pass/fail table of all designs you tried (f1, mass, margins).

What it exercises: resources, `evaluate_design` with a baseline (targets,
MAC comparison, caching), and the agent's reasoning from the sensitivity note.
Step 5 found that thickening the whole wall to 6 mm (plus 4 ribs) gives
f1 = 404 Hz but +48 % mass, so the agent has to be more selective.

### Request C: band avoidance, error handling and a report

> First call build_design with rib_count 7 and tell me what the error says.
> Then check the default bracket against {"band_avoid_hz": [1200, 1400],
> "up_to_mode": 6}, propose one parameter change that moves the offending mode
> out of the band, evaluate it with evaluate_design, and generate an HTML
> report comparing it with the default. Give me the report path.

What it exercises: actionable errors ("rib_count=7 is out of range [0, 6]"),
`evaluate_targets` with a band target (the default f3 = 1297 Hz is inside the
band), `evaluate_design`, and `generate_report`.

## 3. What to paste back

For each request:

- the final answer;
- the tool calls Claude made, in order (or the tail of
  `runs/mcp/registry/audit.jsonl`);
- any error message;
- the total time.
