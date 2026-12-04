# Engineering insights from the bracket variants

All numbers on this page come from the measured runs in the Results log of
`CLAUDE.md`: steps 4 and 5, C3D10 at 3 mm, steel, bolt holes fixed. Mode
labels, member deformation shares and MAC values come from
`python scripts/demo_report.py`, written to `runs/report_demo/labels.json` and
`mac_vs_default.json`. No new solver runs were made for this page.

## Why the ribs barely change f1 / f2 but strongly change f3

The two variants differ in more than the ribs. `no_ribs_no_lip` has no ribs,
no return lip and no corner fillet, and it is 14 % lighter (0.3632 vs
0.4216 kg). The comparison therefore shows the combined effect of the three
features, not the ribs alone.

| mode | label (both) | default [Hz] | no_ribs_no_lip [Hz] | change | MAC (sensor grid) | deformation share, default |
|---|---|---|---|---|---|---|
| 1 | fore_aft_1 | 261.54 | 262.59 | +0.4 % | 0.969 | base 0.996, web 0.004, ribs 0.0001 |
| 2 | lateral_1 | 479.47 | 480.14 | +0.1 % | 0.993 | base 0.855, web 0.125, ribs 0.019 |
| 3 | fore_aft_2 | 1297.32 | 725.03 | -44.1 % | 0.957 | base 0.306, web 0.690, ribs 0.004 |
| 4 | torsion_z_1 | 1574.43 | 1409.26 | -10.5 % | 0.958 | base 0.049, web 0.933, ribs 0.015 |

*Deformation share* is the part of a mode's deformation, after removing each
member's rigid-body motion, that occurs in that member (see
`nvh_agent/post/modes.py`). MAC near 1 means each mode keeps its shape in
both variants, so the frequency changes compare like with like.

**Modes 1 and 2 are base-flange modes.** Almost all of the deformation (85 to
100 %) is in the base flange, between the bolt line and the corner. The web,
lip and ribs ride on it nearly rigidly. Mode 1 nods fore-aft (effective mass
x 16.6 %, z 42.5 %) and mode 2 sways sideways (y 28.5 %). The spring is the
base plate, whose span and thickness are the same in both variants. The ribs
end at 60 % of the free base length and stay clear of the bolt keep-out, so
they do not stiffen the base region that bends. They carry 0.01 % (mode 1)
and 1.9 % (mode 2) of the deformation. Removing them, the fillet and the
lip changes these frequencies by less than 0.5 %.
The lip and the ribs also add mass high on the web, which lowers f1. That
f1 stays almost unchanged when they are removed suggests that their stiffness
and mass contributions roughly cancel for this mode. With four variants this
cannot be separated.

**Mode 3 is web bending about the corner.** The deformation moves into the web
(69 % web, 31 % base), and the web flexes relative to the base along the
corner line. This is exactly the joint the ribs and the fillet reinforce. The
ribs barely deform (0.4 % share) because they act as stiff gussets: they
force the web and the base to rotate together at the corner. The web then
has to bend as a plate above the rib tips instead of hinging at the corner.
Without ribs and fillet the corner acts as a much softer hinge, and f3 drops
from 1297 to 725 Hz (-44 %), while MAC 0.957 confirms it is the same mode.
Torsion about z (mode 4) depends partly on the corner, so it drops by 10.5 %.

Figures (`docs/img/`, written by `demo_report.py`): `default_mode1.png`,
`no_ribs_no_lip_mode1.png`, `default_mode3.png`, `no_ribs_no_lip_mode3.png`.

![default mode 3](img/default_mode3.png)
![no_ribs_no_lip mode 3](img/no_ribs_no_lip_mode3.png)

**Design consequence:** to raise f1 or f2, stiffen the base flange between
the bolts and the corner: a thicker base, a shorter free span (move the bolt
line closer to the web) or ribs that reach the bolt region. Corner ribs do not
help these modes. Corner ribs and the fillet are the right tool when a target
concerns the third mode (web bending about the corner) or a band near it.
Thickening the whole wall (`thick_wall_4_ribs`: 4 to 6 mm plus 4 ribs) raises
f1 to f4 by 53 to 62 %, but adds 48 % mass.

## Mode order changes between variants

MAC tracking against the default bracket finds these changes in mode order:

- `thick_wall_4_ribs`: modes 5 and 6 swap (fore_aft_3 and lateral_2).
  lateral_2 rises only 4.4 %, while every other mode rises by more than 53 %.
- `tall_4_holes`: modes 3 and 4 swap. In the taller web (120 mm), torsion
  (1012 Hz) falls below the second fore-aft mode (1471 Hz).

A target such as "f3 >= X" can therefore refer to a different physical mode
in another design. Targets on a specific mode family should use the mode
label (`{"f_min_hz": {"mode": "torsion_z_1", "hz": ...}}`), or the agent
should check the MAC tracking table.
