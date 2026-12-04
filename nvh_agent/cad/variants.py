"""Named bracket variants used by the demos and tests (lengths in mm)."""

from dataclasses import replace

from nvh_agent.cad.params import BracketParams

DEFAULT = BracketParams()

DEMO_VARIANTS: dict[str, BracketParams] = {
    "default": DEFAULT,
    "thick_wall_4_ribs": replace(DEFAULT, base_thickness=6.0, web_thickness=6.0, rib_count=4),
    "no_ribs_no_lip": replace(DEFAULT, rib_count=0, flange_width=0.0, fillet_radius=0.0),
    "tall_4_holes": replace(
        DEFAULT, web_height=120.0, base_width=100.0, hole_count=4, rib_height_ratio=0.85
    ),
}
"""Default bracket plus three variants, keyed by run name."""
