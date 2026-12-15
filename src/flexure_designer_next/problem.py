"""Problem-definition dataclasses for the Gen 2 solver.

Unit convention: mm, N, MPa. All distances in mm, forces in N, stresses
and moduli in MPa. Densities (mass) in kg/m³ to match material datasheets.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Region:
    """Axis-aligned rectangle in mm. Used for ports, masks, and load regions."""

    x_min_mm: float
    y_min_mm: float
    x_max_mm: float
    y_max_mm: float


@dataclass(frozen=True)
class Material2D:
    name: str
    youngs_modulus_mpa: float
    poissons_ratio: float
    yield_mpa: float
    density_kg_m3: float


@dataclass(frozen=True)
class Port:
    name: str
    region: Region
    dof: Literal["x", "y"]


@dataclass(frozen=True)
class PrecisionStageProblem:
    domain_width_mm: float
    domain_height_mm: float
    plate_thickness_mm: float
    material: Material2D
    fixed_solid_regions: tuple[Region, ...]
    fixed_void_regions: tuple[Region, ...]
    input_port: Port
    output_port: Port
    target_stroke_mm: float
    max_input_force_n: float
    stroke_band_pct: float = 10.0
    cross_coupling_max: float = 0.01
    stress_safety_factor: float = 2.0
    volume_fraction_max: float | None = None
    min_feature_mm: float = 1.0
