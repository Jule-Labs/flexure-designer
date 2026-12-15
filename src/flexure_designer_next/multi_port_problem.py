"""V2(a) multi-port multi-objective problem model.

Designed to express compound, bridge, lever, and amplifier-like flexure problems
within the existing flexure_designer_next FEA/density/optimizer infrastructure.

V1's PrecisionStageProblem stays in problem.py and remains operational. A converter
in this module (Task 2) bridges V1 problems to MultiPortProblem for regression.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from flexure_designer_next.problem import (
    Material2D,
    Port,
    Region,
)


@dataclass(frozen=True)
class AppliedForce:
    """A single (port, dof, magnitude) load entry. Tuple-of-records is fully
    immutable (frozen dataclass containing dict is only shallow-frozen)."""
    port: str
    dof: str            # "x" | "y"
    force_n: float


@dataclass(frozen=True)
class LoadCase:
    """One forward FEA solve. May apply forces at multiple ports simultaneously."""
    name: str
    applied_forces: tuple[AppliedForce, ...]


@dataclass(frozen=True)
class Measurement:
    """A scalar or aggregate read from the displacement field of one load case."""
    name: str
    load_case: str             # which LoadCase produced the displacement
    port: str                  # which Port to measure at
    dof: str                   # "x" | "y"
    kind: str                  # "mean" | "tilt_T" | "per_node"


@dataclass(frozen=True)
class ObjectiveTerm:
    """One contribution to the total loss. References one or more Measurements by name.

    Per kind, expected `measurements` arity:
      - "stroke_band"           → 1 measurement (stroke being penalized against target band)
      - "tilt_normalized"       → 1 measurement (kind="tilt_T")
      - "cross_coupling"        → 2 measurements (numerator first = orthogonal-direction
                                  mean; denominator second = intended-direction mean used
                                  as the stroke scale)
      - "volume"                → 0 measurements (uses the raw density field directly)
      - "transform_ratio_band"  → 2 measurements (output mean first, input mean second;
                                  relative ratio = |input|/|output| penalized against
                                  `target` with `band_pct` tolerance)
      - "stress_pnorm"          → 0 measurements (uses raw density field and stored u
                                  solution; stress allowable cap in MPa via .target)
    """
    name: str
    kind: str
    measurements: tuple[str, ...]
    target: Optional[float]            # mm for stroke_band
    band_pct: Optional[float]          # for stroke_band
    cap: Optional[float]               # for cross_coupling
    weight: float
    normalization_scale: Optional[float]  # for tilt_normalized: divide by this² (constant; Q23 fix)
    coefficients: tuple[float, ...] | None = None  # for linear_relation_band: one per measurement
    expected_sign: int = 0  # for transform_ratio_band: +1 same, -1 opposite, 0 magnitude-only


@dataclass(frozen=True)
class MultiPortProblem:
    """V2(a) problem definition supporting multiple ports, load cases, measurements,
    and objective terms simultaneously."""
    domain_width_mm: float
    domain_height_mm: float
    plate_thickness_mm: float
    material: Material2D
    ports: tuple[Port, ...]
    fixed_solid_regions: tuple[Region, ...]
    fixed_void_regions: tuple[Region, ...]
    load_cases: tuple[LoadCase, ...]
    objective_terms: tuple[ObjectiveTerm, ...]
    measurements: tuple[Measurement, ...]
    target_stroke_mm: float            # used for normalization scales (Q23 convention)
    stress_safety_factor: float = 2.0
    volume_fraction_max: float | None = None
    min_feature_mm: float = 1.0
    passive_solid_regions: tuple[Region, ...] = ()  # density pinned to 1.0, but mechanically free (NOT Dirichlet-fixed)


def precision_stage_to_multiport(v1: "PrecisionStageProblem") -> MultiPortProblem:
    """Convert a V1 PrecisionStageProblem to an equivalent MultiPortProblem.

    Encodes:
      - all V1 geometry (domain, material, fixed_*_regions, ports)
      - a single load case applying max_input_force_n at the input_port DOF
      - measurements for output stroke (mean) and CC (orthogonal mean)
      - objective terms for stroke_band, cross_coupling, volume
    """
    # Avoid circular import at module load
    from flexure_designer_next.problem import PrecisionStageProblem  # noqa: F401

    # Ports — V1 has input_port and output_port (may be the same Region but distinct names)
    ports = tuple({v1.input_port, v1.output_port})

    # Single load case at input port
    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(
                AppliedForce(
                    port=v1.input_port.name,
                    dof=v1.input_port.dof,
                    force_n=v1.max_input_force_n,
                ),
            ),
        ),
    )

    # Measurements
    out_intended = v1.output_port.dof
    out_orth = "x" if out_intended == "y" else "y"
    measurements = (
        Measurement("output_y_mean", "prod", v1.output_port.name, out_intended, "mean"),
        Measurement("output_x_mean", "prod", v1.output_port.name, out_orth, "mean"),
    )

    # Objective terms — match V1 weights from run_v1_smoke defaults
    objective_terms = (
        ObjectiveTerm(
            name="output_stroke",
            kind="stroke_band",
            measurements=("output_y_mean",),
            target=v1.target_stroke_mm,
            band_pct=v1.stroke_band_pct,
            cap=None,
            weight=1e6,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_cc",
            kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None,
            band_pct=None,
            cap=v1.cross_coupling_max,
            weight=1.0,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="volume",
            kind="volume",
            measurements=(),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.5,
            normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=v1.domain_width_mm,
        domain_height_mm=v1.domain_height_mm,
        plate_thickness_mm=v1.plate_thickness_mm,
        material=v1.material,
        ports=ports,
        fixed_solid_regions=v1.fixed_solid_regions,
        fixed_void_regions=v1.fixed_void_regions,
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=v1.target_stroke_mm,
        stress_safety_factor=v1.stress_safety_factor,
        volume_fraction_max=v1.volume_fraction_max,
        min_feature_mm=v1.min_feature_mm,
    )
