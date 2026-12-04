"""Build the default bracket and three variants; write STEP, tag JSON and PNG.

Run inside the nvh-agent environment:
    python scripts/demo_cad.py [--out runs/cad_demo]
"""

import argparse
from pathlib import Path

from nvh_agent.cad.bracket import (
    build_bracket,
    compute_mass_properties,
    export_step,
    find_bolt_hole_faces,
    write_face_tags,
)
from nvh_agent.cad.preview import render_preview
from nvh_agent.cad.variants import DEMO_VARIANTS
from nvh_agent.units import STEEL


def main() -> None:
    """Build every variant and print its mass properties."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/cad_demo"))
    out: Path = parser.parse_args().out
    for name, params in DEMO_VARIANTS.items():
        shape = build_bracket(params)
        step = export_step(shape, out / f"{name}.step")
        tags = find_bolt_hole_faces(shape, params)
        write_face_tags(tags, params, step, volume=shape.Volume)
        render_preview(shape, out / f"{name}.png", title=name)
        mp = compute_mass_properties(shape, STEEL.density)
        cog = ", ".join(f"{c:.2f}" for c in mp.center_of_gravity)
        print(
            f"{name:20s} volume={mp.volume:12.1f} mm^3  mass={mp.mass * 1000:8.4f} kg  "
            f"cog=({cog}) mm  hole_faces={len(tags)}"
        )
    print(f"outputs written to {out.resolve()}")


if __name__ == "__main__":
    main()
