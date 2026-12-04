# study-20261204-194234-c429

**Request:** Raise f1 of the default bracket to at least 350 Hz with at most 15% added mass; packaging envelope fixed (outer dimensions and bolt pattern).

## Study result: the target is met

The redesign meets both targets in the FE solve: **f1 = 383.84 Hz (target: at least 350 Hz)**, and the bracket is **18.68 % lighter** than the default instead of up to 15 % heavier. The outer dimensions and bolt pattern are unchanged.

### Chosen design: run `modal-08e9c47433e2`
Only the changed parameters are listed.

| parameter | baseline | chosen |
|---|---|---|
| base_thickness (mm) | 4 | 4.58 |
| web_thickness (mm) | 4 | 2.48 |
| rib_count | 2 | 5 |
| rib_thickness (mm) | 3 | 2.18 |
| rib_height_ratio | 0.6 | 0.3 |
| flange_width (lip, mm) | 15 | 0 (no lip) |
| fillet_radius (mm) | 4 | 2.54 |

### Frequencies from the FE solve (Hz)
| mode | baseline | chosen |
|---|---|---|
| 1 | 261.54 fore_aft_1 | 383.84 fore_aft_1 |
| 2 | 479.47 lateral_1 | 687.08 lateral_1 |
| 3 | 1297.32 fore_aft_2 | 927.89 fore_aft_2 |
| 4 | 1574.43 torsion_z_1 | 1308.03 torsion_z_1 |
| 5 | 3472.90 fore_aft_3 | 2868.51 local_web_1 |
| 6 | 4323.93 lateral_2 | 3264.97 fore_aft_3 |

### Mass
0.42159 kg → 0.34283 kg (**−18.68 %**)

### Targets
| criterion | value | limit | result | margin |
|---|---|---|---|---|
| f1_min_hz | 383.84 Hz | ≥ 350 Hz | pass | +33.84 Hz (9.67 %) |
| mass_increase_max_pct | −18.68 % | ≤ 15 % | pass | 33.68 points |

### Side effects on modes 1–6 (modes matched by shape, MAC)
| baseline mode → new mode | MAC | shift |
|---|---|---|
| 1 fore_aft_1 → 1 | 0.971 | +46.8 % |
| 2 lateral_1 → 2 | 0.991 | +43.3 % |
| 3 fore_aft_2 → 3 | 0.903 | **−28.5 % (drop of more than 10 %)** |
| 4 torsion_z_1 → 4 | 0.958 | **−16.9 % (drop of more than 10 %)** |
| 5 fore_aft_3 → 6 | 0.529 (poor match) | −6.0 % |
| 6 lateral_2 → 5 local_web_1 | 0.000 (no match) | — |

- **Mode switches:** none were flagged.
- **Unmatched baseline modes:** 5 and 6. A new local web mode appears at 2868.5 Hz, and lateral_2 has moved above mode 6 (to mode 8, 4961.9 Hz).
- **Why the drops:** the web mode (fore_aft_2) and torsion come down because the web is thinner. That is acceptable here because no web-mode or band target was set. If those modes matter in the vehicle, they need checking.

### Solver runs used: 1 of 8
- `modal-08e9c47433e2` was the only run. The baseline `modal-0bb46087782c` was reused, not re-solved.
- **Prediction vs FE:** the predicted values were f1 = 384.2 Hz (95 % range 353.8–417.2) and mass = 0.3396 kg. FE gave 383.84 Hz (error −0.1 %) and 0.34283 kg (error −0.9 %). Both errors are well under 5 %.
- **Why this design:** it was the lightest candidate the prediction tool expected to meet both targets with its uncertainty margin.

Limitations: modal analysis only - no stress, durability or manufacturability check.

---

## Harness verification (independent of the agent's text)

Verified status: **verified** (targets from the harness: `{"f1_min_hz": 350, "mass_increase_max_pct": 15}`)

| check | ok | detail |
|---|---|---|
| baseline | yes | claimed modal-0bb46087782c, study baseline modal-0bb46087782c |
| chosen_run_exists | yes | modal-08e9c47433e2 status ok |
| chosen_run_from_study | yes | modal-08e9c47433e2 was returned by an FE tool in this study |
| claimed_passed | yes | claimed passed=True, registry passed=True |
| claimed_frequencies | yes | f1..f6 match the registry within 0.5 % |
| claimed_mass | yes | claimed 0.34283 kg, registry 0.34283 kg |
| claimed_mass_increase | yes | claimed -18.68 %, registry -18.68 % |
| chosen_in_envelope | yes | fixed params kept |
| success_passes_fe | yes | chosen run passes the targets on FE: True |

Target evaluation of modal-08e9c47433e2 from the registry:

| criterion | value | limit | status | margin |
|---|---|---|---|---|
| f1_min_hz | 383.8365 Hz | 350.0 | pass | 33.8365 |
| mass_increase_max_pct | -18.6819 % | 15.0 | pass | 33.6819 |

Modes 1-6, modal-0bb46087782c -> modal-08e9c47433e2, tracked by MAC:

| baseline mode | label | Hz | new mode | label | Hz | shift % | MAC | flag |
|---|---|---|---|---|---|---|---|---|
| 1 | fore_aft_1 | 261.54 | 1 | fore_aft_1 | 383.84 | +46.8 | 0.971 | - |
| 2 | lateral_1 | 479.47 | 2 | lateral_1 | 687.08 | +43.3 | 0.991 | - |
| 3 | fore_aft_2 | 1297.32 | 3 | fore_aft_2 | 927.89 | -28.5 | 0.903 | drop > 10 % |
| 4 | torsion_z_1 | 1574.43 | 4 | torsion_z_1 | 1308.03 | -16.9 | 0.958 | drop > 10 % |
| 5 | fore_aft_3 | 3472.9 | 6 | fore_aft_3 | 3264.97 | -6.0 | 0.529 | no good match (MAC < 0.7) |
| 6 | lateral_2 | 4323.93 | 5 | local_web_1 | 2868.51 | -33.7 | 0.000 | drop > 10 %, no good match (MAC < 0.7) |
