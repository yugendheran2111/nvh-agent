# Comparing mode shapes: MAC, virtual sensor grid and mode tracking

Code: `nvh_agent/post/mac.py`. Tests: `tests/test_post_mac.py`.

## MAC

The Modal Assurance Criterion compares two real mode-shape vectors sampled at
the same points (all three displacement components, flattened):

    MAC(a, b) = |phi_a^T phi_b|^2 / ((phi_a^T phi_a) (phi_b^T phi_b))

MAC = 1 means the shapes are identical up to a scale factor; MAC = 0 means
they are orthogonal. MAC does not depend on how a mode is scaled or on its
sign, so the unit-modal-mass normalisation of CalculiX does not matter. The
plain (unweighted) form is used. Orthogonality in the strict sense holds only
with the mass matrix (phi_a^T M phi_b = 0), so two different modes of the same
run can give a small non-zero MAC on a sparse grid. Values of a few hundredths
(up to about 0.33 between mode 3 and mode 5 of default vs thick) appear in the
measured matrices.

## Common points

MAC needs both shapes at the same points. There are two cases.

**Same design, different meshes** (mesh convergence):
`nearest_node_shapes` maps every node of mesh A to the nearest node of mesh B
(scipy `cKDTree`). The returned distances show how far apart the paired
nodes are, which should be small compared with the element size.

**Different designs** (the main use case): the node sets have nothing in
common, and the geometry moves when a parameter changes. `sensor_grid(design)`
defines 96 virtual sensors in normalised bracket coordinates (u, v), so
sensor k means the same place on every variant:

| surface | plane | along (u) | across (v) | points |
|---|---|---|---|---|
| base flange | mid-plane z = tb/2 | x from tw + r + 2 mm (past the corner fillet) to hole_x - d (one hole radius before the bolt holes) | y = W (j + 0.5)/8 | 6 x 8 = 48 |
| web | mid-plane x = tw/2 | z from tb + r + 2 mm to H - t_lip - 2 mm (below the lip) | y = W (j + 0.5)/8 | 6 x 8 = 48 |

tb = base_thickness, tw = web_thickness, r = fillet radius, d = hole diameter,
W = width, H = web height, t_lip = tw if the design has a lip, else 0.

Choices and their reasons:

- **Mid-surfaces** exist in every variant, and a point there is always inside
  the solid. The test `test_sensor_grid_points_inside_cad_solid` checks this
  against the FreeCAD solid for all four demo variants, and
  `test_sensor_grid_points_inside_mesh` checks it against the meshes.
- **Holes** are avoided by stopping the base grid one hole radius before the
  bolt-hole edge. The fixed region carries no motion anyway.
- **Fillet and lip** are avoided by the margins. The lip is left out because
  `no_ribs_no_lip` has none, so it cannot be a common point.
- **Ribs** cannot be avoided consistently, because their count and position
  change between variants (0, 2 or 4 ribs). Ribs stand on the plates, so a
  sensor under a rib is still a plate mid-surface point. The sensors measure
  plate motion, which is what defines the global modes.

The mode shapes are interpolated at the sensors with the C3D10 quadratic shape
functions: a VTK probe filter (`pyvista` `sample`) on the quadratic-tetra grid,
with ccx node order = VTK node order. Points outside every element are
reported through `vtkValidPointMask`. A linear field u = x is reproduced to
about 6e-5 mm on the 80 mm bracket, which is float32 rounding in VTK, not an
interpolation error. Sampling one run takes under 1 s.

Limits: 96 points are enough to separate the low global modes: the tracked
pairs of modes 1-4 have MAC >= 0.88 against every demo variant. They cannot see local
motion of ribs or the lip. A mode that lives only there has near-zero
amplitude on the grid, and its MAC is meaningless (`no good match`).

## Mode tracking

`track_modes(mac, f_baseline, f_variant)` pairs baseline modes with variant
modes one-to-one by maximising the total MAC (Hungarian algorithm,
`scipy.optimize.linear_sum_assignment`). Taking the maximum per row could give
two baseline modes the same variant mode; the assignment cannot. Each pair is
flagged:

- `good`: MAC >= 0.7. Below that the pair is reported as *no good match*: the
  mode has changed character, or its partner lies above the computed mode
  range.
- `switched`: the pair crosses another good pair (i < i' but j > j'), so the
  modes appear in a different frequency order in the variant.

Measured examples (`runs/report_demo/mac_vs_default.json`, see the Results
log):

- default -> thick_wall_4_ribs: modes 5 and 6 switch. Default mode 5
  (fore_aft_3) pairs with thick mode 6 (MAC 0.995), and default mode 6
  (lateral_2) pairs with thick mode 5 (MAC 0.955). The mode labels show the
  same swap.
- default -> tall_4_holes: modes 3 and 4 switch. The torsion mode drops below
  the second fore-aft mode in the taller bracket.
- default -> no_ribs_no_lip: mode 6 has no good match (MAC 0.000). In that
  variant mode 6 is a local web mode, and default mode 6 has no partner
  among the first 6 modes.

## Heatmap

`plot_mac_heatmap` draws the matrix with the sequential blue ramp of the
project palette (white = 0, dark blue = 1). Every cell is annotated with its
value, and tracked pairs are outlined (dashed if MAC < 0.7). Ticks show the
mode number, label and frequency.
