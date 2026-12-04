# Parameter sensitivity of the L bracket (measured, DOE step 7)

> **Source:** 300 training designs of the step-7 DOE. Setup: C3D10 at
> 3 mm, steel, bolt holes fixed, 10 modes. The parameter ranges are in
> `docs/dataset_card.md`. Analysis: `notebooks/01_eda.ipynb`, numbers in the
> CLAUDE.md Results log.
>
> The sensitivities are global log-log fits over the whole design space.
> R^2 is 0.96 for mass and for f1, 0.93 for lateral_1 and 0.75 for the web
> mode. They give the direction and rough size of an effect, not an exact
> local answer. Always confirm with `evaluate_design`.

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
