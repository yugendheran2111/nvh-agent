"""Shared fixtures: CAD and mesh artifacts built once per test session."""

import os
from pathlib import Path

import pytest

MESH_SIZE = 3.0  # mm, demo default


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip tests marked ``live`` (they call the Claude API) unless NVH_LIVE=1."""
    if os.environ.get("NVH_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live API test; set NVH_LIVE=1 to run (costs money)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def cad_variants(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    """Build the demo variants into a directory whose name contains spaces.

    Returns:
        Variant name -> {"step", "tags", "volume" (mm^3)}.

    """
    pytest.importorskip("nvh_agent.cad.bracket", reason="FreeCAD not available")
    from nvh_agent.cad.bracket import (
        build_bracket,
        export_step,
        find_bolt_hole_faces,
        write_face_tags,
    )
    from nvh_agent.cad.variants import DEMO_VARIANTS

    out = tmp_path_factory.mktemp("cad") / "cad dir with space"
    result = {}
    for name, params in DEMO_VARIANTS.items():
        shape = build_bracket(params)
        step = export_step(shape, out / f"{name}.step")
        tags = write_face_tags(
            find_bolt_hole_faces(shape, params), params, step, volume=shape.Volume
        )
        result[name] = {"step": step, "tags": tags, "volume": shape.Volume}
    return result


@pytest.fixture(scope="session")
def demo_meshes(cad_variants: dict[str, dict]) -> dict:
    """Mesh every demo variant at MESH_SIZE with default settings."""
    pytest.importorskip("gmsh", reason="Gmsh not available")
    from nvh_agent.mesh.mesher import mesh_step

    return {
        name: mesh_step(Path(v["step"]), Path(v["tags"]), MESH_SIZE)
        for name, v in cad_variants.items()
    }
