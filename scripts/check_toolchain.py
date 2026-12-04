"""Verify that every external tool in the NVH-Agent toolchain is usable.

Run inside the nvh-agent conda environment:
    python scripts/check_toolchain.py
Exits with status 1 if any check fails.
"""

import importlib
import shutil
import subprocess
import sys
from collections.abc import Callable

CCX_CANDIDATES = ["ccx", "ccx_static", "ccx_2.22", "ccx_2.21", "ccx_2.20"]


def check_freecad() -> str:
    """Import FreeCAD headlessly and return its version string."""
    from nvh_agent.cad.freecad_env import import_freecad

    freecad, _ = import_freecad()
    if freecad.GuiUp:
        raise RuntimeError("FreeCAD GUI is up; expected headless import")
    return ".".join(freecad.Version()[:3])


def check_gmsh() -> str:
    """Import gmsh and return its version string."""
    import gmsh

    return gmsh.__version__


def check_ccx() -> str:
    """Locate the CalculiX binary and return the version line it prints."""
    for name in CCX_CANDIDATES:
        path = shutil.which(name)
        if path is None:
            continue
        proc = subprocess.run([path, "-v"], capture_output=True, text=True, timeout=60, check=False)
        output = (proc.stdout + proc.stderr).strip()
        for line in output.splitlines():
            if "version" in line.lower():
                return f"{line.strip()} ({path})"
        return f"{output.splitlines()[0] if output else 'no output'} ({path})"
    raise FileNotFoundError(f"no CalculiX binary found among {CCX_CANDIDATES}")


def module_version(name: str) -> Callable[[], str]:
    """Build a check that imports a module and reports its version."""

    def _check() -> str:
        module = importlib.import_module(name)
        version = getattr(module, "__version__", None)
        if version is None:
            from importlib.metadata import version as dist_version

            version = dist_version(name.replace("_", "-"))
        return str(version)

    return _check


CHECKS: dict[str, Callable[[], str]] = {
    "python": lambda: sys.version.split()[0],
    "FreeCAD": check_freecad,
    "gmsh": check_gmsh,
    "CalculiX": check_ccx,
    "mcp": module_version("mcp"),
    "claude_agent_sdk": module_version("claude_agent_sdk"),
    "numpy": module_version("numpy"),
    "scipy": module_version("scipy"),
    "pandas": module_version("pandas"),
    "duckdb": module_version("duckdb"),
    "pyarrow": module_version("pyarrow"),
    "pyvista": module_version("pyvista"),
    "matplotlib": module_version("matplotlib"),
    "sklearn": module_version("sklearn"),
    "torch": module_version("torch"),
}


def main() -> int:
    """Run all checks and print one line per tool."""
    failures = 0
    for name, check in CHECKS.items():
        try:
            print(f"[ OK ] {name:18s} {check()}")
        except Exception as exc:  # noqa: BLE001 - report any failure
            failures += 1
            print(f"[FAIL] {name:18s} {type(exc).__name__}: {exc}")
    print(f"{len(CHECKS) - failures}/{len(CHECKS)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
