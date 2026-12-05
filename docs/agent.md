# Agent harness (step 9)

`nvh_agent/agent` runs one NVH design study per call: a plain-language request
goes in; an FE-verified design (or a justified "not feasible"), a report and a
logged, independently verified study come out. It is built on the Claude
Agent SDK for Python (`claude-agent-sdk` 0.2.189, which bundles the Claude
Code CLI 2.1.332).

```
nvh-agent "raise f1 of the default bracket to at least 350 Hz with at most 15% added
mass, outer dimensions and bolt pattern fixed" --solver-budget 8
```

## Flow

1. **Parse the request (harness, deterministic).** `nvh_agent.agent.request` reads the
   targets (`f<n>_min_hz`, `mass_increase_max_pct`, `band_avoid_hz` + `up_to_mode`, ...)
   and the packaging envelope ("envelope fixed", "outer dimensions", "bolt pattern"). The
   envelope is fixed at the baseline values. `--targets` and `--fix name=value` override
   what was parsed.
2. **Start one SDK session.** The bundled CLI starts the five nvh MCP stdio servers once
   for the session. The settings:
   - `.mcp.json` commands, plus `NVH_REGISTRY_BACKEND=duckdb` and `NVH_KEEP_FRD=0`;
   - `strict_mcp_config`;
   - `setting_sources=[]` (no user or project settings, hooks or CLAUDE.md);
   - `tools=[]` (no built-in shell or file tools).

   The CLI connects the servers in the background. The harness polls `get_mcp_status`
   until all five are `connected` and only then sends the prompt, so the first turn sees
   all 15 tools. A failed server stops the study before any model call.
3. **System prompt.** Role and rules, then the three skills (`skills/modal-check`,
   `skills/design-change`, `skills/report`), then `skills/notes/parameter_sensitivity.md`,
   then the study context. The stable part comes first, so the prompt prefix is the same
   in every study.
4. **Guard rails** (`nvh_agent.agent.guards.StudyGuard`): a `PreToolUse` hook that runs
   for every tool call, whatever the prompt says.
   - **Solver budget.** `evaluate_design` and `run_modal` count one each, cached or not.
     Call N+1 is denied with "solver budget used ... give the final answer".
   - **Envelope.** These calls are denied, with the parameter and the fixed value in the
     message:
     - `evaluate_design` / `build_design` that would change a fixed parameter (missing
       parameters count as defaults);
     - `mesh_design` / `run_modal` on a registered design outside the envelope;
     - `suggest_designs` / `pareto_front` whose `fixed_params` would free or move one.
   - **`--approve-above N`.** Asks on the console before FE call N+1 and every later one.
   - **`--dry-run`.** Denies FE, CAD and mesh calls; surrogate only.
   - **Other MCP servers** are denied.
5. **Structured final answer** (`output_format` JSON schema,
   `nvh_agent.agent.output.FINAL_SCHEMA`):
   - status: success / infeasible / budget_exhausted / error;
   - chosen and baseline run ids;
   - targets (as JSON text);
   - the claimed FE results: passed, f1..f6, mass, mass change;
   - report path;
   - Markdown summary.
6. **Independent verification** (`nvh_agent.agent.verify`). The harness loads the claimed
   run from the registry and re-evaluates its own targets. It checks:
   - the claimed status;
   - every claimed number (0.5 % on frequencies and mass, 0.3 points on the mass change);
   - that the run came from this study and lies inside the envelope;
   - for infeasible / budget_exhausted / error claims, that no FE run of the study passed
     (a hidden success);
   - for budget_exhausted, that the budget was really used.

   Any failed check gives `claim_mismatch`.
7. **Outputs** in `runs/studies/<study_id>/`:
   - `transcript.md`: every message, tool call and tool result;
   - `report.md`: the agent's summary plus a harness section with the check table, the
     registry target evaluation and the MAC-tracked modes 1-6, with drops > 10 %,
     switches and unmatched modes flagged;
   - `report.html`: copy of `generate_report`;
   - `study.json`;
   - `system_prompt.md`;
   - `cli_stderr.log`.

   One row per study goes into the DuckDB table `studies` (`runs/nvh.duckdb`). It holds:
   - the request, model, effort and auth mode;
   - turns, tool calls, denied calls, solver runs and new solves;
   - the tokens: input, output, cache read and cache write;
   - the cost (the SDK's `total_cost_usd`) and the wall time;
   - the claimed and verified status, the claim, the verification, targets, envelope and
     paths.

## Authentication

The SDK starts the CLI bundled with it (not the globally installed `claude`), and that CLI
authenticates every model call.

### `--auth login` (default, for personal use)

- **What it uses:** your Claude Code login, i.e. the subscription stored in
  `~/.claude/.credentials.json`. Log in once with `claude` → `/login`.
- **How it's billed:** usage counts against the plan's limits, not per token. The SDK still
  reports a `total_cost_usd`; for these runs it is an *equivalent API cost*, not a charge.
- **API keys are removed.** For the duration of the session, the harness removes from the
  environment the CLI inherits (`nvh_agent.agent.config.scrubbed_environ`):
  - every `ANTHROPIC_*` variable (API key, auth token, base URL, profile, federation);
  - `CLAUDE_CODE_USE_BEDROCK` / `_VERTEX` / `_FOUNDRY`;
  - `AWS_BEARER_TOKEN_BEDROCK`.

  This removal is needed because the SDK passes its whole process environment to the CLI,
  and `options.env` can only add variables, not remove them. `.env` is not read in this
  mode.
- **Settings are ignored.** `setting_sources=[]`, so no user or project settings (for
  example an `apiKeyHelper`) are loaded.
- **Leaked session variables are removed.** In every mode, the harness also drops the
  `CLAUDE_*` variables of an enclosing Claude Code session (except
  `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_GIT_BASH_PATH`). Without
  this, a study started from a Claude Code terminal would inherit that session's ids and
  effort.
- **Plan limits stop the study.** If the plan's usage limit is hit (`RateLimitEvent` with
  status `rejected`, or HTTP 429), the study stops, is saved and logged with the error, and
  is not retried. `scripts/run_studies.py` then stops the series.
- **Checking the login.** Run `claude auth status` with the bundled CLI
  (`<env>\Lib\site-packages\claude_agent_sdk\_bundled\claude.exe`). In the SDK,
  `ClaudeSDKClient.get_server_info()["account"]` shows the subscription. Neither sends a
  prompt.

### `--auth api-key`

- `ANTHROPIC_API_KEY` from the environment, or from a gitignored `.env` at the repository
  root (`ANTHROPIC_API_KEY=...`).
- Billed per token to the key's Claude Console organisation; `total_cost_usd` is then the
  real cost.

In both modes, the harness never writes or logs a key. A study row records only the auth
mode and the names of the removed variables (in `study.json`).

## Options

| option | default | meaning |
|---|---|---|
| `--solver-budget` | 8 | FE calls allowed |
| `--max-turns` | 40 | agent turn limit (SDK) |
| `--model` | `claude-opus-5-5` | model id |
| `--effort` | high | low / medium / high / xhigh / max |
| `--max-cost` | 10 | hard cost cap in USD (SDK `max_budget_usd`) |
| `--approve-above N` | off | console approval before FE call N+1 |
| `--dry-run` | off | surrogate only |
| `--targets JSON` | parsed | override the targets |
| `--fix NAME=VALUE` | parsed | add or override fixed parameters |
| `--auth` | login | login (subscription) or api-key |
| `--no-log` | off | skip the DuckDB row |

Exit code: 0 if the claim was verified, 1 otherwise, 2 for usage errors.

## Studies (step 9, measured)

Three studies were run on 2026-12-04 with `python scripts/run_studies.py --auth login
--max-cost 3`. Settings: `claude-opus-5-5`, effort high, solver budget 8, Claude Pro
subscription login. The numbers are in the CLAUDE.md Results log. Transcripts and reports
are in `docs/examples/agent_{easy,band_avoid,infeasible}/`, and the summary in
`docs/examples/agent_studies_summary.json`. No study hit a plan limit; every rate-limit
event was `allowed`. No tool call was denied in any study, so the budget and envelope
guards were never triggered live; they are covered by the unit tests.

**(a) Easy: f1 >= 350 Hz, mass <= +15 %, envelope fixed** (study-20261204-194234-c429).
- **Behaviour:** the agent used the surrogate as the trust table allows for f1 and mass.
  It made one `suggest_designs` call in the envelope and took the lightest safe
  candidate.
- **Result:** it verified the candidate with one FE run (`modal-08e9c47433e2`): f1 =
  383.84 Hz at -18.68 % mass. It stopped on the first FE pass and generated the report.
- **Surrogate check:** it compared the prediction with FE (f1 -0.1 %, mass -0.9 %).
- **Side effects:** it reported all six modes with MAC. It flagged the drops of fore_aft_2
  (-28.5 %) and torsion_z_1 (-16.9 %), and the unmatched baseline modes 5 and 6 (lateral_2
  moved to mode 8).
- **Verification:** the claim was verified.

**(b) Band avoid: modes 1-6 outside 1168-1427 Hz, f1 >= 260 Hz, mass <= 0 %, envelope
fixed** (study-20261204-194350-0cab).
- **Behaviour:** the surrogate proposed the candidate, and FE decided the band target, as
  the trust table requires. One FE run (`modal-b888ed5cef1e`) passed: f1 = 282.65 Hz,
  mass -33.1 %, closest mode 4 at 952.0 Hz, 216 Hz below the band.
- **Surrogate check:** the agent reported that the surrogate's f3 was off by -7.6 % (over
  the 5 % limit) and explained why that error does not affect the band result.
- **Side effects:** it flagged the >10 % drops of modes 3-6 and explained that modes 3 and
  4 had to drop to leave the band.
- **Verification:** the claim was verified.

**(c) Infeasible: f1 >= 800 Hz, mass <= 0 %, envelope fixed** (study-20261204-194454-8600).

> **Correction (step 10).** This verdict holds only inside the DOE parameter ranges (web >= 2 mm).
> With a 1 mm web (CAD minimum, envelope unchanged), FE reaches 908.33 Hz at -0.03 % mass. See
> `docs/benchmark.md`.
- **Screening:** the agent started from the sensitivity note's limit. It ran `pareto_front`
  (best predicted point 566 Hz, upper bound 616 Hz), `suggest_designs` (none safe) and
  three `predict` calls.
- **FE check:** it then ran one FE check of a hand-picked design near the mass limit
  (base 6.5 mm, web 2.0 mm, 1 rib, no lip). The skill asks for 1-2 front points; this
  was a deviation.
- **Result:** FE gave 670.42 Hz at -0.88 % mass. That is 14 % above the surrogate
  prediction and outside its 95 % interval, which the agent flagged.
- **Report:** it reported "not feasible within the envelope" with:
  - the best FE value and the gap (-129.6 Hz, -16.2 %);
  - three ways out, labelled as estimates: about +12 to +15 % mass allowance, a shorter
    base or lower web, or a target near 670 Hz.
- **Side effects:** it reported the mode switches (lateral_1 / torsion_z_1) and the
  unmatched modes 5-6.
- **Verification:** the harness confirmed that no FE run of the study passed.

**Findings for step 10.**
- **Budget use:** each study needed one FE run, so the 8-run budget was never the limit.
- **Resources:** the agent cannot read MCP resources (`nvh://surrogate/accuracy`), because
  the built-in tools that read them are off. The design-change skill now says so, and the
  trust table carries the accuracy information.
- **New best FE value:** study (c) found 670.4 Hz at <= 0 % mass. This beats the step-8
  best (616.6 Hz) and the step-8 surrogate upper bound (667.5 Hz). It was added to
  `parameter_sensitivity.md`.
- **Harness fix after the studies:** the harness side-effect table flagged "drop > 10 %"
  on unmatched pairs (MAC < 0.7) as well. It now flags drops only for good matches. The
  copied `report.md` files show the original output.

## Tests

`tests/test_agent_guards.py` and `tests/test_agent_harness.py` make no API calls. The
model is replaced by a scripted fake client that drives the real hook and emits real SDK
message objects. They cover:

- the budget denial of call N+1;
- envelope denials;
- approval and dry run;
- request parsing;
- structured-output parsing;
- verification of true and deliberately wrong claims, including against the real
  baseline run;
- study logging;
- two mocked end-to-end studies;
- a failed-server abort.

`tests/test_agent_live.py` (`@pytest.mark.live`) runs a short dry-run study against the
API. It is skipped unless `NVH_LIVE=1`.
