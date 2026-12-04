"""Smoke tests for the project scaffold."""

import importlib

import pytest

import nvh_agent
from nvh_agent.units import STEEL

SUBPACKAGES = ["cad", "mesh", "solver", "post", "data", "surrogate", "agent"]


def test_version_is_defined() -> None:
    """The package exposes a version string."""
    assert isinstance(nvh_agent.__version__, str)


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    """Every subpackage is importable."""
    importlib.import_module(f"nvh_agent.{name}")


def test_steel_properties_in_project_units() -> None:
    """Steel uses the mm-t-s-N-MPa system."""
    assert STEEL.youngs_modulus == 210000.0
    assert STEEL.poisson_ratio == 0.3
    assert STEEL.density == 7.85e-9
