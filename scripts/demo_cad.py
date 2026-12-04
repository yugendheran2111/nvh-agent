"""Build the default bracket and three variants; write STEP, tag JSON and PNG.

Run inside the nvh-agent environment:
    python scripts/demo_cad.py [--out runs/cad_demo]
"""

import argparse
from dataclasses import replace
from pathlib import Path

from nvh_agent.cad.bracket import (
    build_bracket,
    compute_mass_properties,
    export_step,
    find_bolt_hole_faces,
    write_face_tags,
)
from nvh_agent.cad.params import BracketParams
from nvh_agent.cad.preview import render_preview
from nvh_agent.units import STEEL

DEFAULT = BracketParams()
VARIANTS: dict[str, BracketParams] = {
    "default": DEFAULT,
    "thick_wall_4_ribs": replace(DEFAULT, wall_thickness=6.0, rib_count=4),
    "no_ribs_no_lip": replace(DEFAULT, rib_count=0, flange_width=0.0, fillet_radius=0.0),
    "tall_4_holes": replace(
        DEFAULT, web_height=120.0, base_width=100.0, hole_count=4, rib_height_ratio=0.85
    ),
}


def main() -> None:
    """Build every variant and print its mass properties."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/cad_demo"))
    out: Path = parser.parse_args().out
    for name, params in VARIANTS.items():
        shape = build_bracket(params)
        step = export_step(shape, out / f"{name}.step")
        tags = find_bolt_hole_faces(shape, params)
        write_face_tags(tags, params, step)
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
