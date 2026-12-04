"""Project-wide unit system and reference material data.

All quantities in NVH-Agent use the consistent unit set
mm, tonne, s, N, MPa. In this system density is expressed in t/mm^3,
so that stiffness (MPa = N/mm^2) and mass (t) yield frequencies in Hz
without conversion factors.
"""

from dataclasses import dataclass

LENGTH_UNIT = "mm"
MASS_UNIT = "t"
TIME_UNIT = "s"
FORCE_UNIT = "N"
STRESS_UNIT = "MPa"


@dataclass(frozen=True)
class IsotropicMaterial:
    """Linear elastic isotropic material in project units.

    Attributes:
        name: Human-readable material name.
        youngs_modulus: Young's modulus E in MPa.
        poisson_ratio: Poisson's ratio nu (dimensionless).
        density: Mass density rho in t/mm^3.

    """

    name: str
    youngs_modulus: float
    poisson_ratio: float
    density: float


STEEL = IsotropicMaterial(
    name="steel",
    youngs_modulus=210000.0,
    poisson_ratio=0.3,
    density=7.85e-9,
)
