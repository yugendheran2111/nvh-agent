"""Modal analysis demo: cantilever validation, bracket variants, mesh convergence.

Run inside the nvh-agent environment after scripts/demo_cad.py:
    python scripts/demo_modal.py [--cad runs/cad_demo] [--out runs/modal_demo]

Writes to the output directory:
    decks/                       mesh decks + meta for every model
    runs/<run_id>/               one folder per ccx modal run (cached)
    cantilever_convergence.json  FE vs Euler-Bernoulli per element size
    bracket_variants.json        f1..f10 of the 4 variants at 3 mm
    bracket_convergence.json     default bracket f1..f6 at 6/4/3/2 mm
and the charts docs/img/cantilever_convergence.png, docs/img/bracket_convergence.png.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from nvh_agent.cad.variants import DEMO_VARIANTS
from nvh_agent.mesh.ccx_deck import write_ccx_deck
from nvh_agent.mesh.mesher import mesh_step
from nvh_agent.post.convergence_plots import plot_cantilever_errors, plot_frequency_convergence
from nvh_agent.solver.modal import run_modal
from nvh_agent.solver.validation import CantileverSpec, cantilever_convergence

N_MODES = 10
PRODUCTION_SIZE = 3.0  # mm
SIZES = (6.0, 4.0, 3.0, 2.0)  # mm, same as the step-3 convergence study
MAX_CHANGE_PCT = 2.0  # 3 mm -> 2 mm change that still justifies 3 mm
DOCS_IMG = Path("docs/img")


def _bracket_run(cad: Path, out: Path, name: str, size: float) -> dict:
    """Mesh, write and solve one bracket variant at one element size."""
    mesh = mesh_step(cad / f"{name}.step", cad / f"{name}.tags.json", size)
    deck = write_ccx_deck(mesh, out / "decks" / f"{name}_{size:g}mm.inp")
    r = run_modal(deck, N_MODES, runs_root=out / "runs")
    return {
        "variant": name,
        "element_size_mm": size,
        "n_elements": len(mesh.element_ids),
        "n_nodes": len(mesh.node_ids),
        "run_id": r.run_id,
        "cached": r.cached,
        "threads": r.threads,
        "wall_time_s": r.wall_time_s,
        "mass_ccx_t": r.mass_ccx_t,
        "mass_rel_error": r.mass_rel_error,
        "frequencies_hz": r.frequencies,
        "effective_mass_t": r.effective_mass,
    }


def main() -> None:
    """Run the three studies and print their tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cad", type=Path, default=Path("runs/cad_demo"))
    parser.add_argument("--out", type=Path, default=Path("runs/modal_demo"))
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    spec = CantileverSpec()
    rows = cantilever_convergence(spec, SIZES, out / "cantilever", N_MODES)
    (out / "cantilever_convergence.json").write_text(json.dumps(rows, indent=2))
    plot_cantilever_errors(
        rows,
        DOCS_IMG / "cantilever_convergence.png",
        f"Cantilever {spec.length:g} x {spec.width:g} x {spec.height:g} mm, steel: "
        "CalculiX C3D10 vs Euler-Bernoulli",
        "Errors plateau with refinement: FE has converged, the rest is Euler-Bernoulli model error",
    )
    print(f"cantilever L={spec.length} b={spec.width} h={spec.height} mm")
    for r in rows:
        t = r["targets"]
        errs = "  ".join(
            f"{k}={t[k]['fe_hz']:.3f}Hz ({100 * t[k]['rel_error']:+.3f}%)"
            for k in ("f1_z", "f1_y", "f2_z", "f2_y")
        )
        print(
            f"  size={r['element_size_mm']:4.1f} elems={r['n_elements']:6d} "
            f"nodes={r['n_nodes']:6d} t={r['wall_time_s']:5.1f}s  {errs}"
        )
    ref = rows[-1]["targets"]
    print("  analytical: " + "  ".join(f"{k}={ref[k]['analytical_hz']:.3f}Hz" for k in ref))

    variants = [_bracket_run(args.cad, out, name, PRODUCTION_SIZE) for name in DEMO_VARIANTS]
    (out / "bracket_variants.json").write_text(json.dumps(variants, indent=2))
    print(f"bracket variants at {PRODUCTION_SIZE} mm, {N_MODES} modes")
    for v in variants:
        f = ", ".join(f"{x:.1f}" for x in v["frequencies_hz"][:6])
        print(
            f"  {v['variant']:18s} f1-f6 = [{f}] Hz  mass err={100 * v['mass_rel_error']:+.5f}% "
            f"nodes={v['n_nodes']} t={v['wall_time_s']:.1f}s threads={v['threads']}"
        )

    conv = [_bracket_run(args.cad, out, "default", s) for s in SIZES]
    freqs = np.array([c["frequencies_hz"][:6] for c in conv])
    i3, i2 = SIZES.index(3.0), SIZES.index(2.0)
    change = (freqs[i3] - freqs[i2]) / freqs[i2] * 100
    worst = float(np.max(np.abs(change)))
    verdict = (
        f"3 mm justified: max |f(3 mm) - f(2 mm)| = {worst:.3f}% <= {MAX_CHANGE_PCT}%"
        if worst <= MAX_CHANGE_PCT
        else f"3 mm NOT justified: max change {worst:.3f}% > {MAX_CHANGE_PCT}%; use 2 mm"
    )
    (out / "bracket_convergence.json").write_text(
        json.dumps(
            {"runs": conv, "change_3_to_2_pct": change.tolist(), "verdict": verdict}, indent=2
        )
    )
    plot_frequency_convergence(
        SIZES,
        freqs,
        DOCS_IMG / "bracket_convergence.png",
        "Default bracket, modes 1-6: frequency vs element size (CalculiX C3D10)",
    )
    print("default bracket convergence (f1-f6 in Hz)")
    for c, f in zip(conv, freqs, strict=True):
        print(
            f"  size={c['element_size_mm']:4.1f} elems={c['n_elements']:6d} "
            f"nodes={c['n_nodes']:6d} t={c['wall_time_s']:5.1f}s  "
            + "  ".join(f"{x:8.2f}" for x in f)
        )
    print("  change 3->2 mm [%]:          " + "  ".join(f"{x:+8.3f}" for x in change))
    print(f"  {verdict}")
    print(f"outputs written to {out.resolve()}")


if __name__ == "__main__":
    main()
