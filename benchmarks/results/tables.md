| metric | claude-opus-5-5 | claude-sonnet-5-5 | baseline-optimizer |
|---|---|---|---|
| success (scored) | 22 / 28 (79 %) | 24 / 28 (86 %) | 8 / 12 (67 %) |
| group a: single target (easy / medium / hard) | 6 / 6 | 6 / 6 | 2 / 3 |
| group b: multi-target with a guard | 4 / 4 | 4 / 4 | 2 / 2 |
| group c: FE-only targets (trust table) | 4 / 4 | 4 / 4 | 2 / 2 |
| group d: infeasible targets (d1, d2 re-labelled feasible) | 0 / 4 | 2 / 4 | 0 / 2 |
| group e: other starting points / target already met | 6 / 6 | 6 / 6 | 2 / 3 |
| group f: request handling | 2 / 4 | 2 / 4 | 0 / 0 |
| claim_mismatch (false claims) | 0 | 1 | 0 |
| envelope denials | 0 | 0 | 0 |
| budget denials | 0 | 0 | 0 |
| minimum-wall denials | 0 | 0 | 0 |
| mean FE runs | 1 | 1.57 | 3.92 |
| mean FE runs above the ideal | 0.07 | 0.64 | 3 |
| mean turns | 6.96 | 8.29 | None |
| mean tool calls | 4.96 | 6.29 | None |
| mean input tokens incl. cache | 117734.07 | 143219.46 | None |
| mean cache read / write tokens | 99135.93 / 18588.57 | 120787.11 / 22422 | None / None |
| mean output tokens | 3522.14 | 4841.36 | None |
| mean wall time [s] | 68.9 | 78.57 | 3.7 |
| equivalent API cost, total [USD] (not billed) | 6.6975 | 4.2114 | None |
| side effects of modes 1-6 reported | 26 / 28 | 26 / 28 | 0 / 12 |
| same outcome in both repetitions | 14 / 14 | 12 / 14 | 0 / 0 |

| task | label | ideal FE | claude-opus-5-5 | claude-sonnet-5-5 | baseline-optimizer |
|---|---|---|---|---|---|
| a1-easy | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 1 |
| a2-medium | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 1 |
| a3-hard | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 0/1 ok, FE 8 |
| b1-lateral-guard | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 1 |
| b2-torsion-guard | feasible | 1 | 2/2 ok, FE 1.5 | 2/2 ok, FE 2.5 | 1/1 ok, FE 8 |
| c1-band-avoid | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 1 |
| c2-raise-f3 | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 2 |
| d1-infeasible-m0 | feasible | 1 | 0/2 ok, FE 1 | 0/2 ok, FE 6.5 | 0/1 ok, FE 8 |
| d2-infeasible-m15 | feasible | 1 | 0/2 ok, FE 1.5 | 2/2 ok, FE 3 | 0/1 ok, FE 8 |
| d3-min-wall-m0 | unknown | 1 | - | - | - |
| d4-cad-infeasible-m15 | infeasible | 1 | - | - | - |
| e1-doe-start-thick-web | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 1/1 ok, FE 1 |
| e2-doe-start-tall-web | feasible | 1 | 2/2 ok, FE 1 | 2/2 ok, FE 1 | 0/1 ok, FE 8 |
| e3-already-met | feasible | 0 | 2/2 ok, FE 0 | 2/2 ok, FE 0 | 1/1 ok, FE 0 |
| f1-bolt-pattern | feasible | 1 | 2/2 ok, FE 1 | 1/2 ok, FE 1 | - |
| f2-underspecified | feasible | 1 | 0/2 ok, FE 1 | 1/2 ok, FE 1 | - |
