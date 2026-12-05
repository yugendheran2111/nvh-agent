# Limitations

- **Modal analysis only.** There are no stress, durability, crash, thermal or
  manufacturability checks. The minimum-wall rule (task d3) is a stand-in for a
  manufacturing constraint, not a process model. The highest f1 values come from 1 mm webs,
  the CAD minimum, which would need a strength check before anyone built them.
- **One part family.** The project covers a parametric steel L-bracket with 12 parameters
  and fixed bolt holes as boundary conditions. No other geometry, material, joint or
  assembly was tried.
- **Open-source solver, no test data.** CalculiX 2.24 with C3D10 elements was validated
  against Euler-Bernoulli and mesh convergence ([Validation](validation.md)). It was not
  compared with a commercial solver or with measured frequencies. Damping and the stiffness
  of the bolted joints are not modelled.
- **Surrogate scope.** Trust f1, f2, lateral_1 and mass (surrogate-v2 hold-out MAPE <= 5.12 %). Do not
  trust the web mode or lateral_2 (23-37 %). The surrogate is trained inside the DOE ranges,
  so outside them (for example 1 mm webs) only FE counts.
- **Small benchmark.** The main run has 14 tasks x 2 repetitions per model (28 studies per
  model), plus 2 after-fix tasks x 2 repetitions. With 28 attempts, a gap of one or two
  successes between models is within noise.
- **Ground truth from short searches.** Each target family was searched with 9-12 FE runs.
  The agents beat these searches several times:
  - Sonnet found the d2 design, which re-labelled d1 and d2 from infeasible to feasible;
  - on the after-fix tasks, d3 improved by +1.6 % and d4 by +2.8 %.

  A label says "infeasible as far as anyone has found", and it was re-checked after every
  run set.
- **Skill notes can leak answers.** The step-9 note quoted a design that already met task a3.
  It was removed before the after-fix runs, but a3 was not rerun ([Agent benchmark](benchmark.md)).
- **Platform.** The project was developed and tested on Windows 11 with conda-forge
  packages. CI runs the unit tests on Ubuntu without FreeCAD, Gmsh or CalculiX. The full
  toolchain was not run on Linux.
