# Architecture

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

## Layers

| Layer | Code | Responsibility |
|---|---|---|
| Harness | `nvh_agent/agent` | parse the request, start one SDK session, hooks, structured answer, verification, study log |
| Skills | `skills/` | NVH procedures in Markdown: modal check, design change, report, parameter sensitivity |
| MCP servers | `mcp_servers/` | input validation and a call into library code, nothing else |
| Library | `nvh_agent/{cad,mesh,solver,post,surrogate,data}` | the engineering: pure functions, file I/O and subprocesses at the edges |
| Run store | `nvh_agent/data`, `runs/` | content-hashed designs, meshes and runs; DuckDB tables; Parquet export |

## Why MCP

Every engineering step is a typed tool with a documented contract. The agent never runs a
shell and never edits files: the harness starts the SDK with `tools=[]`,
`strict_mcp_config=True` and `setting_sources=[]`, so the five nvh servers are its whole
world. Three things follow:

- each tool can be tested on its own, without a model;
- the same tools serve a human through Claude Code (`claude mcp list`) and the agent;
- a commercial backend can replace one server without touching the agent.

## Content-hashed caching

Designs, meshes and runs are identified by a hash of their inputs (`design-<12 hex>`,
`mesh-<12 hex>`, `modal-<12 hex>`). Repeating a design costs nothing. The default bracket
reproduces the same run id in every step, and a benchmark can reuse earlier FE results while
still counting each call against the budget.

## Hooks instead of prompt rules

The solver budget, the packaging envelope and the minimum wall thickness are enforced by a
`PreToolUse` hook (`nvh_agent.agent.guards.StudyGuard`). The hook sees every tool call and
can deny it with a message the model reads, whatever the prompt says. A prompt rule can be
ignored or forgotten; a hook cannot. In the benchmark the hooks never had to deny a call
(0 envelope, 0 budget and 0 minimum-wall denials). They are a backstop, not a crutch.

## Verification

The agent's final answer is a JSON object (status, chosen run, claimed frequencies and mass).
`nvh_agent.agent.verify` re-reads the claimed run from the registry and re-evaluates the
targets itself. It checks:

- every number, within 0.5 % on frequencies and mass;
- that the run came from this study;
- the envelope and the minimum wall;
- for "infeasible" claims, that no FE run of the study passed.

Any failed check marks the study `claim_mismatch`. Details: [Agent harness](agent.md).
