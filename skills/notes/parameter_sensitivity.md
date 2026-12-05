# Parameter sensitivity of the L bracket (measured, DOE step 7)

> **Source:** 300 training designs of the step-7 DOE. Setup: C3D10 at
> 3 mm, steel, bolt holes fixed, 10 modes. The parameter ranges are in
> `docs/dataset_card.md`. Analysis: `notebooks/01_eda.ipynb`, numbers in the
> CLAUDE.md Results log.
>
> The sensitivities are global log-log fits over the whole design space.
> R^2 is 0.96 for mass and for f1, 0.93 for lateral_1 and 0.75 for the web
> mode. They give the direction and rough size of an effect, not an exact
> local answer. Always confirm with `evaluate_design`. The last section
> ("Inside the packaging envelope") comes from the step-8 surrogate study
> with 13 FE-checked designs.

## Which mode is which

- **Mode 1 is always fore_aft_1** (300 of 300 designs). It is the base
  flange bending between the corner and the bolt line, with the web rocking
  fore-aft. f1 by index and fore_aft_1 by label are the same thing.
- **Mode 2 is lateral_1 in 96 %** of the designs.
- **From mode 3 up, the order changes.** Only 20 % of the designs keep the
  default order over modes 1-6. Common changes from the default order:
  - torsion_z_1 before fore_aft_2;
  - fore_aft_3 and lateral_2 swapping;
  - local_web_1 or local_base_1 appearing among modes 5-6.
- **Refer to modes 3 and up by label, never by index.** The "web mode" is the
  first mode whose deformation sits mostly in the web. In the default
  bracket it is fore_aft_2, mode 3.

## Levers per target (elasticity e: about e % output change per 1 % parameter change)

| parameter | f1 (fore_aft_1) | lateral_1 | web mode | mass | use it for |
|---|---|---|---|---|---|
| base_thickness | **+1.33** | **+1.06** | +0.10 | +0.43 | f1, lateral_1: the lightest strong lever (f1 gain / mass cost about 3) |
| base_length | **-1.28** | -0.98 | +0.62 | +0.65 | a shorter base raises f1 and lowers mass (if packaging allows) |
| web_height | -0.88 | **-1.03** | **-1.73** | +0.47 | a lower web raises every mode and saves mass (if packaging allows) |
| web_thickness | -0.23 | -0.14 | **+0.81** | +0.38 | the web mode only; it *lowers* f1 (adds mass at the top) |
| rib_height_ratio | +0.17 | +0.10 | +0.57 | +0.17 | the web mode (longer ribs) |
| rib_thickness | -0.02 | +0.10 | +0.18 | +0.09 | the web mode, weakly |
| hole_diameter | +0.27 | +0.25 | 0.00 | -0.06 | small f1 gain at no mass cost (larger clamped area) |
| base_width | -0.07 | -0.09 | -0.65 | **+0.94** | not a frequency lever; mass scales with it |
| fillet_radius | +0.01 | +0.01 | -0.03 | 0.00 | no measurable effect on frequency or mass |

Discrete parameters, as the change of ln(output) per unit (about % / 100):

| change | f1 | lateral_1 | web mode | mass |
|---|---|---|---|---|
| +1 rib | +0.02 | +0.04 | **+0.10** | +0.03 |
| +1 bolt hole | +0.03 | +0.04 | -0.03 | -0.005 |
| add a lip | +0.03 | +0.03 | +0.12 | -0.03 |
| flange_width +1 mm (with a lip) | -0.008 | -0.013 | -0.025 | +0.005 |

## How to use this note (agent)

- **Raise f1 or lateral_1 under a mass budget:** increase base_thickness
  first.
  - Measured on the default bracket (envelope unchanged):
    - base_thickness 4 -> 4.7 mm: f1 261.5 -> 327.1 Hz at +7.7 % mass;
    - base_thickness 4 -> 5.0 mm: f1 356.1 Hz at +11.0 % mass.
  - Either meets `{"f1_min_hz": 320, "mass_increase_max_pct": 15}`.
  - Do not thicken the web for f1: it lowers f1 and costs mass.
- **Raise the web mode (fore_aft_2 / local_web):** use web_thickness, longer
  ribs (rib_height_ratio), more ribs or a lip. A lower web is strongest, if
  packaging allows.
- **Ribs and the fillet barely move f1 or lateral_1.** Use them for the
  web / corner modes, or to separate modes 3-6.
- **Shortening the base or lowering the web** raises several modes while
  saving mass. These change the envelope: only use them if the task allows
  geometry outside thicknesses, ribs, lip and holes.
- **After any change, check mode switches.** Use the labels and
  `compare_runs` (MAC) before reasoning about "f3" or a band target.

## Inside the packaging envelope (measured, step 8)

Envelope: base_length 80, base_width 80, web_height 70 mm and the bolt
pattern (2 x 8.5 mm) fixed. The free parameters stay within the DOE ranges:
base_thickness 2-8, web_thickness 2-7, rib_count 0-6, rib_thickness 2-6,
rib_height_ratio 0.3-0.9, flange_width 0 or 8-30, fillet_radius 1-8. Source:
`docs/surrogate.md` (surrogate Pareto front, 13 designs checked with FE).

**The default bracket is far from optimal.** FE-verified mass vs f1 front:

| design | base t | web t | ribs | lip | mass vs default | f1 (FE) |
|---|---|---|---|---|---|---|
| default | 4 | 4 | 2 | 15 mm | 0 % | 261.5 Hz |
| verify-002 | 4.21 | 2.36 | 1 | none | -25.8 % | 343.2 Hz |
| verify-003 | 5.05 | 2.03 | 1 | none | -14.9 % | 498.1 Hz |
| verify-004 | 5.93 | 2.20 | 1 | none | -1.0 % | 616.6 Hz |
| verify-005 | 7.16 | 2.17 | 2 | none | +11.6 % | 772.6 Hz |
| verify-007 | 7.96 | 2.18 | 3 | none | +36.1 % | 886.8 Hz |

- **Recipe for f1 or lateral_1 under a mass budget:**
  - take the web to about 2 mm;
  - drop the lip;
  - put the saved mass into base_thickness;
  - keep 1-3 ribs.

  At equal mass this more than doubles f1: 261.5 -> 616.6 Hz.
- **The same moves lower the web mode.** A thin web drops it (default 1297 Hz
  -> 1164 Hz at verify-004, 387 Hz at the lightest design). If the task also
  has a web-mode or band target, check it with FE.
- **Limits inside the DOE ranges (envelope fixed, web >= 2 mm):**
  - f1 at <= 0 % mass: the best FE value is 716.2 Hz (step-10 study,
    base 6.4, web 2.0). Before it: 670.4 Hz (step-9, modal-c310ba3533ca)
    and 616.6 Hz (verify-004). Near this edge the surrogate is pessimistic:
    it predicted 576 Hz for the 670.4 Hz design (14 % low).
  - f1 at <= +15 % mass: the best FE value inside the ranges is 858.1 Hz
    (step-10 study, base 7.5, web 2.0, 1 rib).
- **These are NOT the limits of the task.** The envelope fixes only the
  outer dimensions and the bolt pattern. The CAD accepts web and base
  thickness from 1 to 15 mm. Thin webs, down to the CAD minimum of 1 mm,
  beat every in-range design (FE, step 10, checked at a 1.5 mm mesh within
  0.5 %):
  - 908.3 Hz at -0.03 % mass: web 1.0, base 6.93, 2 ribs x 1.5 mm, rib
    height ratio 0.95, no lip;
  - about 1029 Hz at +15 %.

  The surrogate is not trained there, so use FE only. Flag the
  manufacturability and strength of a 1 mm web in the report.
- **Before reporting "infeasible":** spend at least one FE run at the CAD
  limit of the strongest lever, for example web 1 mm with the saved mass in
  base_thickness. A surrogate bound is not a physical limit.
- **Band around the default f3 (1168-1427 Hz, modes 1-6):** reachable without
  added mass while keeping f1 >= 260 Hz. Example: verify-013, base 3.5 mm,
  web 2 mm, 1 rib, no lip: f1-f6 = 288, 531, 706, 862, 2118, 2592 Hz at
  -36 % mass.
- **Before FE, screen with nvh-surrogate.** `suggest_designs` takes the
  envelope as `fixed_params`. Its f1 is good to about 3 % in the envelope (it
  is conservative on the front). Its web_mode is off by 15-40 % for thin
  webs, so never decide a web-mode target on the surrogate alone.
