# Validation

The setup is steel (E = 210000 MPa, nu = 0.3, rho = 7.85e-9 t/mm^3), C3D10 elements and
CalculiX 2.24 `*FREQUENCY`. Units are mm, t, s, N and MPa; frequencies are in Hz. Every
number comes from the Results log in `CLAUDE.md`, measured on 2026-12-04.

## Cantilever against Euler-Bernoulli

The test beam is 300 x 10 x 6 mm (L/h = 50), clamped over the x = 0 face. The analytical
reference uses beta1 L = 1.87510 and beta2 L = 4.69409. Modes were matched to direction and
order from their shapes. "z" means deflection along z (h = 6).

| element size [mm] | elements | f1_z | f1_y | f2_z | f2_y |
|---|---|---|---|---|---|
| 6.0 | 1521 | +0.186 % | +0.084 % | +0.006 % | -0.429 % |
| 4.0 | 3045 | +0.148 % | +0.043 % | -0.026 % | -0.470 % |
| 3.0 | 4725 | +0.134 % | +0.035 % | -0.050 % | -0.479 % |
| 2.0 | 14550 | +0.126 % | +0.028 % | -0.060 % | -0.486 % |

The errors plateau with refinement: from 6 to 2 mm, f1 moves by less than 0.06 %. The
remaining difference is the gap between a 3D solid and beam theory, not discretisation:

- f1 lies above Euler-Bernoulli, because the fully clamped end face also suppresses the
  Poisson contraction;
- f2 lies below it, more so in the deeper y direction, because shear deformation and rotary
  inertia are neglected by Euler-Bernoulli.

![Cantilever convergence](img/cantilever_convergence.png)

## Mass check

Every modal run prints the part mass from `*EL PRINT ... EMAS`, and `run_modal` compares it
with the CAD mass (tolerance 0.5 %). On the default bracket the ccx mass was
4.215938e-04 t, +0.00005 % vs CAD. The three other variants were within +0.00004 %.

## Mesh convergence (default bracket)

| size [mm] | elements | nodes | f1 | f2 | f3 | f4 | f5 | f6 |
|---|---|---|---|---|---|---|---|---|
| 6.0 | 5458 | 10525 | 262.24 | 482.22 | 1303.48 | 1583.89 | 3488.73 | 4329.07 |
| 4.0 | 10488 | 20059 | 261.84 | 480.44 | 1299.57 | 1577.62 | 3478.39 | 4325.73 |
| 3.0 | 17667 | 33329 | 261.54 | 479.47 | 1297.32 | 1574.43 | 3472.90 | 4323.93 |
| 2.0 | 47186 | 82950 | 261.07 | 477.76 | 1291.74 | 1568.40 | 3460.11 | 4321.57 |

The largest change from 3 to 2 mm over f1-f6 is 0.432 % (f3), so 3.0 mm is the production
size. For the thin-web designs of the benchmark, 3.0 mm elements on a 1 mm web stayed
within 0.44 % of the 1.5 mm result for f1 (3 designs, 172k-185k nodes at 1.5 mm).

![Bracket convergence](img/bracket_convergence.png)

## Mesh quality

At 3.0 mm on the default bracket the minimum scaled Jacobian is 0.608 and the minimum gamma
is 0.190, with 0.00 % poor elements. Two Gmsh settings matter:

- second-order curving with `HighOrderOptimize = 2`;
- Netgen optimisation, which removes the sliver tets at the rib-web junctions.

Gmsh's 10-node tet orders two mid-side nodes opposite to CalculiX C3D10.
`nvh_agent.mesh.tet10.gmsh_to_ccx_permutation` derives the swap from Gmsh's reference
element. A test confirms that ccx reports `nonpositive jacobian` without it.
