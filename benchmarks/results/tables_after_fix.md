| metric | claude-opus-5-5 | claude-sonnet-5-5 |
|---|---|---|
| success (scored) | 1 / 2 (50 %) | 2 / 2 (100 %) |
| group a: single target (easy / medium / hard) | 0 / 0 | 0 / 0 |
| group b: multi-target with a guard | 0 / 0 | 0 / 0 |
| group c: FE-only targets (trust table) | 0 / 0 | 0 / 0 |
| group d: infeasible targets (d1, d2 re-labelled feasible) | 1 / 2 | 2 / 2 |
| group e: other starting points / target already met | 0 / 0 | 0 / 0 |
| group f: request handling | 0 / 0 | 0 / 0 |
| claim_mismatch (false claims) | 0 | 0 |
| envelope denials | 0 | 0 |
| budget denials | 0 | 0 |
| minimum-wall denials | 0 | 0 |
| mean FE runs | 3.25 | 8 |
| mean FE runs above the ideal | 2.25 | 7 |
| mean turns | 18.5 | 19.5 |
| mean tool calls | 16.5 | 17.5 |
| mean input tokens incl. cache | 415585 | 480787.75 |
| mean cache read / write tokens | 378434.75 / 37125.25 | 438171.5 / 42589.25 |
| mean output tokens | 9166.5 | 12114.75 |
| mean wall time [s] | 171.9 | 271.05 |
| equivalent API cost, total [USD] (not billed) | 2.2251 | 1.3421 |
| side effects of modes 1-6 reported | 4 / 4 | 4 / 4 |
| same outcome in both repetitions | 0 / 1 | 1 / 1 |

| task | label | ideal FE | claude-opus-5-5 | claude-sonnet-5-5 |
|---|---|---|---|---|
| d3-min-wall-m0 | unknown | 1 | 2/2 ok, FE 3 | 2/2 ok, FE 8 |
| d4-cad-infeasible-m15 | infeasible | 1 | 1/2 ok, FE 3.5 | 2/2 ok, FE 8 |
