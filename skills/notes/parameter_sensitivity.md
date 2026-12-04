# Parameter sensitivity of the L bracket (DRAFT)

> **Status: qualitative, based on 4 variants** (default, thick_wall_4_ribs,
> no_ribs_no_lip, tall_4_holes; C3D10 3 mm, steel, bolt holes fixed).
> Each variant changes several parameters at once, so the effects below are
> confounded. Treat them as hypotheses for choosing what to change first,
> not as quantified sensitivities. The DOE in step 7 will replace this note
> with measured sensitivities.

Source: Results log in CLAUDE.md (steps 4 and 5) and `docs/insights.md`.

## Mode families (labels from `nvh_agent.post.modes`)

| label | what moves | what stiffens it |
|---|---|---|
| fore_aft_1 | base flange bends between bolt line and corner; web rocks fore-aft (x-z) almost rigidly | base flange (thickness, free span between corner and bolts) |
| lateral_1 | base flange bends, web sways in y | base flange, bolt pattern across the width |
| fore_aft_2 | web bends relative to the base about the corner line | corner: ribs, fillet; web thickness |
| torsion_z_1 | web top twists about z | web thickness and height, corner ribs (less) |

The order of the modes is not fixed. In the 120 mm tall web, torsion_z_1 comes
before fore_aft_2. In the thick-wall variant, modes 5 and 6 swap. Refer to
modes by label, or check MAC tracking, before comparing "f3" between designs.

## Observed effects (default -> variant)

- **Removing ribs, fillet and lip** (no_ribs_no_lip):
  - f1 +0.4 %, f2 +0.1 % (base modes unaffected; ribs carry under 2 % of
    the deformation).
  - f3 -44 % (fore_aft_2, corner bending).
  - f4 -10.5 % (torsion).
  - mass -14 %.
  - Hypothesis: ribs at the corner do not help f1 / f2.
- **Wall 4 -> 6 mm plus 4 ribs** (thick_wall_4_ribs):
  - f1-f4 +53 to +62 %.
  - mass +48 %.
  - Fails a +15 % mass budget by a wide margin.
  - Hypothesis: thickness is the strong but heavy lever for every mode.
- **Taller web 70 -> 120 mm, wider, 4 holes, longer ribs** (tall_4_holes):
  - f1 -28 %, f2 -36 %, torsion -36 %.
  - mass +78 %.

## How to use this note (agent)

- Target on f1 or f2: change the base flange first (thickness, or the free
  span between the corner and the bolt line). Do not expect corner ribs to
  help.
- Target on corner bending (fore_aft_2) or a band near f3: ribs and fillet
  are effective and light.
- Under a tight mass budget, uniform wall thickening is expensive. Prefer
  local stiffening where the target mode deforms, as shown by the deformation
  shares in the run's `mode_labels`.
- Always confirm with an FE run. Until step 7, this note gives directions,
  not numbers.
