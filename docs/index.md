# NVH-Agent

An LLM agent that runs modal (NVH) design studies end to end: parametric CAD (FreeCAD),
meshing (Gmsh, C3D10), FE modal analysis (CalculiX) and reporting. Each tool sits behind its
own MCP server, and every claim the agent makes is checked against FE.

![Default bracket vs agent design: mode 1, 261.5 Hz to 730.4 Hz at equal mass](img/hero_linkedin.png)

The image shows the best FE-verified design found so far at mass <= default, with the
packaging envelope and bolt pattern fixed and every wall >= 2 mm. An agent study (task d3)
found it. f1 = 730.43 Hz against 261.54 Hz for the default bracket; mass 0.42142 kg against
0.42159 kg.

## What it does

An engineer states a goal in plain language, for example "raise f1 to at least 350 Hz with
at most 15 % added mass, outer dimensions and bolt pattern fixed". The agent:

- screens candidates on a surrogate trained on 345 FE runs;
- verifies the chosen design with a full CAD, mesh and FE solve;
- tracks the mode shapes against the baseline with MAC;
- writes a report covering the side effects on modes 1-6.

Harness hooks enforce the solver budget, the envelope and a minimum wall thickness. An
independent verifier re-reads every claimed number from the run store.

![Replay of a recorded study](img/demo_study.gif)

## Pages

| Page | Content |
|---|---|
| [Architecture](architecture.md) | harness, hooks, MCP servers, data flow |
| [MCP tool reference](mcp_tools.md) | the 15 tools and their parameters, generated from the servers |
| [Validation](validation.md) | cantilever vs beam theory, mass check, mesh convergence |
| [Dataset](dataset_card.md) | the DOE campaign (361 FE runs) plus the 60 runs of the surrogate step |
| [Mode comparison (MAC)](mac.md) | virtual sensor grid and mode tracking |
| [Surrogate](surrogate.md) | GP / MLP models, hold-out accuracy, active learning |
| [Agent harness](agent.md) | flow, authentication, step-9 studies |
| [Agent benchmark](benchmark.md) | 14 + 2 tasks, two models, scripted baseline, ground truth |
| [Engineering insights](insights.md) | why ribs move f3 but not f1, mode switching |
| [Limitations](limitations.md) | what this does not do |

All numbers in these pages were measured by running the code. The development log with the
date, commit, command and run directory of each number is `CLAUDE.md` in the repository.
