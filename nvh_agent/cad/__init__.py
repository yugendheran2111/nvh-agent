"""Parametric CAD (FreeCAD) for NVH-Agent.

``params`` is importable without FreeCAD; ``bracket`` and ``preview`` require it.
"""

from nvh_agent.cad.params import PARAM_RANGES, BracketParams

__all__ = ["PARAM_RANGES", "BracketParams"]
