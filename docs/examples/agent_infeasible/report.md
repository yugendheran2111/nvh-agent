# study-20261204-194454-8600

**Request:** Raise f1 of the default bracket to at least 800 Hz with mass <= 0 %; packaging envelope fixed (outer dimensions and bolt pattern).

**Not feasible within the fixed envelope.** Best FE result: f1 = 670.4 Hz at -0.88 % mass (run `modal-c310ba3533ca`), 129.6 Hz (16.2 %) short of the 800 Hz target. 1 of 8 solver runs used.

## Chosen design: `modal-c310ba3533ca`
Envelope fixed: base 80 x 80 mm, web height 70 mm, 2 x 8.5 mm bolt holes.

| parameter | baseline | chosen |
|---|---|---|
| base_thickness (mm) | 4.0 | 6.5 |
| web_thickness (mm) | 4.0 | 2.0 |
| rib_count | 2 | 1 |
| flange_width / lip (mm) | 15 | 0 (no lip) |

## Frequencies (FE)
| mode | baseline (`modal-0bb46087782c`) | chosen (`modal-c310ba3533ca`) |
|---|---|---|
| 1 | 261.54 fore_aft_1 | 670.42 fore_aft_1 |
| 2 | 479.47 lateral_1 | 954.18 torsion_z_1 |
| 3 | 1297.32 fore_aft_2 | 1187.95 lateral_1 |
| 4 | 1574.43 torsion_z_1 | 1293.34 fore_aft_2 |
| 5 | 3472.90 fore_aft_3 | 2494.41 local_web_1 |
| 6 | 4323.93 lateral_2 | 3498.72 torsion_z_2 |

## Mass
0.42159 kg -> 0.41788 kg (-0.88 %).

## Targets
| criterion | value | limit | result | margin |
|---|---|---|---|---|
| f1_min_hz | 670.4 Hz | >= 800 Hz | **fail** | -129.6 Hz (-16.2 %) |
| mass_increase_max_pct | -0.88 % | <= 0 % | pass | +0.88 % |

## Side effects on modes 1-6 (MAC tracking)
| baseline mode -> new mode | MAC | shift |
|---|---|---|
| 1 fore_aft_1 -> 1 | 0.954 | +156.3 % |
| 2 lateral_1 -> 3 | 0.880 | +147.8 % (**switched**) |
| 3 fore_aft_2 -> 4 | 0.776 | -0.3 % (**switched**) |
| 4 torsion_z_1 -> 2 | 0.791 | **-39.4 %** (**switched**, drops by more than 10 %) |
| 5 fore_aft_3 | 0.177 | **unmatched**; new mode 5 is local_web_1 at 2494 Hz |
| 6 lateral_2 | 0.091 | **unmatched**; new mode 6 is torsion_z_2 at 3499 Hz |

The thin web lowers the torsion and web modes, so any later web-mode or band target would need its own check.

## Surrogate vs FE
- **Predicted vs FE, this design:**
  - f1: predicted 576.4 Hz (95 % interval 533.8-622.3 Hz); FE 670.4 Hz. The surrogate is 14.0 % low, more than the 5 % limit.
  - mass: predicted 0.4136 kg; FE 0.4179 kg (-1.0 %).
- **Screening:** before FE, no surrogate candidate at <= 0 % mass reached 800 Hz, not even by its central prediction. The best predicted front point was 566 Hz (upper bound 616 Hz).
- **Why only one run:** the surrogate is low near the front, so FE was the deciding check. That run is still 16 % short, with only 0.9 % mass left in the allowance. The remaining free parameters (ribs, fillet) hardly move f1, so further runs would not close the gap.

## What would have to change (estimates, not FE-checked)
- **More mass allowance:** about +12 to +15 % mass, with base_thickness about 7.3-7.5 mm, a 2 mm web and no lip. Earlier FE checks back this range: 772.6 Hz at +11.6 % and 886.8 Hz at +36.1 %.
- **Or free an envelope dimension, keeping the mass budget:**
  - shorten base_length to about 70 mm;
  - or lower web_height to about 57 mm.
- **Or lower the target:** about 670 Hz is achievable with no added mass (FE).

Limitations: modal analysis only - no stress, durability or manufacturability check.

---

## Harness verification (independent of the agent's text)

Verified status: **verified** (targets from the harness: `{"f1_min_hz": 800, "mass_increase_max_pct": 0}`)

| check | ok | detail |
|---|---|---|
| baseline | yes | claimed modal-0bb46087782c, study baseline modal-0bb46087782c |
| chosen_run_exists | yes | modal-c310ba3533ca status ok |
| chosen_run_from_study | yes | modal-c310ba3533ca was returned by an FE tool in this study |
| claimed_passed | yes | claimed passed=False, registry passed=False |
| claimed_frequencies | yes | f1..f6 match the registry within 0.5 % |
| claimed_mass | yes | claimed 0.41788 kg, registry 0.41788 kg |
| claimed_mass_increase | yes | claimed -0.88 %, registry -0.88 % |
| chosen_in_envelope | yes | fixed params kept |
| no_missed_pass | yes | no FE run of the study passes |

Target evaluation of modal-c310ba3533ca from the registry:

| criterion | value | limit | status | margin |
|---|---|---|---|---|
| f1_min_hz | 670.4168 Hz | 800.0 | fail | -129.5832 |
| mass_increase_max_pct | -0.8817 % | 0.0 | pass | 0.8817 |

Modes 1-6, modal-0bb46087782c -> modal-c310ba3533ca, tracked by MAC:

| baseline mode | label | Hz | new mode | label | Hz | shift % | MAC | flag |
|---|---|---|---|---|---|---|---|---|
| 1 | fore_aft_1 | 261.54 | 1 | fore_aft_1 | 670.42 | +156.3 | 0.954 | - |
| 2 | lateral_1 | 479.47 | 3 | lateral_1 | 1187.95 | +147.8 | 0.880 | order switched |
| 3 | fore_aft_2 | 1297.32 | 4 | fore_aft_2 | 1293.34 | -0.3 | 0.776 | order switched |
| 4 | torsion_z_1 | 1574.43 | 2 | torsion_z_1 | 954.18 | -39.4 | 0.791 | drop > 10 %, order switched |
| 5 | fore_aft_3 | 3472.9 | 5 | local_web_1 | 2494.41 | -28.2 | 0.177 | drop > 10 %, no good match (MAC < 0.7) |
| 6 | lateral_2 | 4323.93 | 6 | torsion_z_2 | 3498.72 | -19.1 | 0.091 | drop > 10 %, no good match (MAC < 0.7) |
