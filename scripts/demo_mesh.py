"""Mesh the step-2 bracket variants; write decks, quality JSON and previews.

Run inside the nvh-agent environment after scripts/demo_cad.py:
    python scripts/demo_mesh.py [--cad runs/cad_demo] [--out runs/mesh_demo] [--size 3.0]

Per variant, writes to the output directory:
    <name>.inp            CalculiX model deck (C3D10, sets, steel)
    <name>.quality.json   quality report, bolt-hole matching, timings
    <name>_mesh.png       mesh preview, fixed bolt-hole nodes in red
For the default variant also:
    default_check.inp     static deck check, run with ccx
    default_convergence.json
"""

import argparse
import json
from pathlib import Path

from nvh_agent.cad.variants import DEMO_VARIANTS
from nvh_agent.mesh.ccx_deck import write_ccx_deck, write_static_check_deck
from nvh_agent.mesh.mesher import mesh_convergence, mesh_step
from nvh_agent.mesh.preview import render_mesh_preview
from nvh_agent.solver.ccx import read_node_print, run_ccx

CONVERGENCE_SIZES = (6.0, 4.0, 3.0, 2.0)


def main() -> None:
    """Mesh every variant, then deck-check and convergence-study the default."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cad", type=Path, default=Path("runs/cad_demo"))
    parser.add_argument("--out", type=Path, default=Path("runs/mesh_demo"))
    parser.add_argument("--size", type=float, default=3.0, help="element size in mm")
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    for name in DEMO_VARIANTS:
        step, tags = args.cad / f"{name}.step", args.cad / f"{name}.tags.json"
        mesh = mesh_step(step, tags, args.size)
        q = mesh.quality
        assert q is not None
        write_ccx_deck(mesh, out / f"{name}.inp")
        report = {
            "variant": name,
            "element_size_mm": args.size,
            "refinement": mesh.refinement,
            "element_type": mesh.element_type,
            "quality": q.to_dict(),
            "hole_surfaces": {str(k): v for k, v in mesh.hole_surfaces.items()},
            "fillet_surfaces": mesh.fillet_surfaces,
            "n_fixed_nodes": len(mesh.fixed_node_ids),
            "source": mesh.source,
        }
        (out / f"{name}.quality.json").write_text(json.dumps(report, indent=2))
        render_mesh_preview(mesh, out / f"{name}_mesh.png", title=f"{name} ({args.size} mm)")
        print(
            f"{name:18s} elements={q.n_elements:7d} nodes={q.n_nodes:7d} "
            f"fixed={len(mesh.fixed_node_ids):5d} minSJ={q.min_scaled_jacobian:.3f} "
            f"meanSJ={q.mean_scaled_jacobian:.3f} minGamma={q.min_gamma:.3f} "
            f"maxEdgeRatio={q.max_edge_ratio:.2f} poorSJ={q.pct_poor_scaled_jacobian:.2f}% "
            f"poorGamma={q.pct_poor_gamma:.2f}% volume={q.mesh_volume:.1f} mm^3 "
            f"time={mesh.source['mesh_time_s']:.2f} s"
        )
        if name == "default":
            check = run_ccx(write_static_check_deck(mesh, out / f"{name}.inp"))
            ux = next(iter(read_node_print(check.output(".dat")).values()))[0]
            print(
                f"{'':18s} ccx deck check: ok={check.ok} errors={len(check.errors)} "
                f"ux(load node)={ux:.6e} mm time={check.wall_time_s:.2f} s"
            )

    rows = mesh_convergence(
        args.cad / "default.step", args.cad / "default.tags.json", CONVERGENCE_SIZES
    )
    (out / "default_convergence.json").write_text(json.dumps(rows, indent=2))
    for r in rows:
        print(
            f"convergence size={r['element_size']:4.1f} elements={r['n_elements']:7d} "
            f"nodes={r['n_nodes']:7d} minSJ={r['min_scaled_jacobian']:.3f} "
            f"minGamma={r['min_gamma']:.3f} volume={r['mesh_volume']:.2f} usable={r['usable']}"
        )
    print(f"outputs written to {out.resolve()}")


if __name__ == "__main__":
    main()
