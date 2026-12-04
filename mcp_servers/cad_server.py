"""cad-mcp: parametric L-bracket designs (FreeCAD), stdio transport.

Run: ``python -m mcp_servers.cad_server`` (or this file by path).
"""

from typing import Any

from nvh_agent import pipeline
from nvh_agent.mcp_support import add_tool, create_server

server = create_server(
    "nvh-cad",
    instructions=(
        "Parametric steel L-bracket (automotive body/chassis mount) built with FreeCAD. "
        "Call get_parameter_schema first, then build_design with any subset of the "
        "parameters. Units: mm, kg. Designs are identified by a content hash "
        "(design_id); building the same parameters again is free (cached)."
    ),
)


def get_parameter_schema() -> dict[str, Any]:
    """Describe every bracket design parameter. Instant, no side effects.

    Returns a dict with:
      parameters: list of {name, unit, type, default, min, max, description}.
        Lengths in mm; rib_count and hole_count are integers; rib_height_ratio
        is a fraction (-).
      constraints: cross-parameter feasibility rules checked by build_design
        (e.g. base_thickness <= min(base_length, web_height, base_width) / 3).
      frame: coordinate convention (x along base flange, y across width, z up the web).
      material: steel, E = 210000 MPa, nu = 0.3, rho = 7.85e-9 t/mm^3.
    """
    return pipeline.parameter_schema()


def build_design(params: dict[str, Any] | None = None, name: str | None = None) -> dict[str, Any]:
    """Build a bracket design: FreeCAD solid, STEP file, bolt-hole tags, mass, PNG preview.

    Args:
        params: Any subset of the parameters from get_parameter_schema, e.g.
            {"base_thickness": 5.0, "rib_count": 4}. Missing names take the
            defaults (the default bracket: 80 x 80 mm base, 70 mm web, 4 mm wall,
            2 ribs, 15 mm lip, 2 x M8 holes (8.5 mm), 4 mm fillet; 0.4216 kg).
            Unknown names, out-of-range values and infeasible combinations
            are rejected with a message naming the parameter and its range.
        name: Optional human-readable name, e.g. "wall 5 mm" (not part of the id).

    Returns:
        design_id (content hash "design-<12 hex>"), name, params (all, after
        defaults), mass_kg, volume_mm3, cog_mm [x, y, z], preview_png (path),
        step_path, cached (true if this design already existed), time_s.

    Cost: 0.3-3 s on first build (the first call of a server process includes the
    FreeCAD import); about 0.05 s when cached.
    """
    return pipeline.build_design(params, name=name)


def list_designs(limit: int = 50) -> list[dict[str, Any]]:
    """List registered designs, newest first. Instant.

    Args:
        limit: Maximum number of designs returned (default 50).

    Returns:
        List of {design_id, name, mass_kg, changed_from_default (parameters that
        differ from the default bracket), updated (UTC time)}.
    """
    return pipeline.list_designs(limit)


for _fn in (get_parameter_schema, build_design, list_designs):
    add_tool(server, _fn)


if __name__ == "__main__":
    server.run()
