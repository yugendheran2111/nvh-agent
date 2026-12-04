"""Locate and import the FreeCAD Python modules headlessly.

conda-forge installs the FreeCAD modules (FreeCAD.pyd / FreeCAD.so) in the
environment's library directory, which is not always on ``sys.path``.
"""

import sys
from pathlib import Path
from types import ModuleType


def _candidate_dirs() -> list[Path]:
    """Return directories that may contain the FreeCAD extension modules."""
    prefix = Path(sys.prefix)
    return [prefix / "Library" / "bin", prefix / "Library" / "lib", prefix / "lib"]


def import_freecad() -> tuple[ModuleType, ModuleType]:
    """Import and return the ``FreeCAD`` and ``Part`` modules.

    Raises:
        ImportError: If FreeCAD cannot be found in the active environment.

    """
    try:
        import FreeCAD
    except ImportError:
        for d in _candidate_dirs():
            if d.is_dir() and str(d) not in sys.path:
                sys.path.append(str(d))
        import FreeCAD
    import Part

    return FreeCAD, Part
