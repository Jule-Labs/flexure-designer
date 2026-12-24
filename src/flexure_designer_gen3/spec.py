"""Gen 3 problem DSL — durable user-facing flexure problem description.

Independent of any optimizer. Compiles into Gen 2 MultiPortProblem +
beam-network model + nonlinear verifier model.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from typing import Literal


@dataclass(frozen=True)
class Region:
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class PassiveBodySpec:
    name: str
    region: Region
    role: Literal["input", "carrier", "output", "grounded_reaction"]


@dataclass(frozen=True)
class LoadCaseSpec:
    name: str
    forces: tuple[tuple[str, Literal["x", "y"], float], ...]  # (port_name, dof, force_n)


@dataclass(frozen=True)
class MotionTarget:
    port: str
    dof: Literal["x", "y"]
    target_mm: float
    band_pct: float


@dataclass(frozen=True)
class MotionTransform:
    """Explicit input/output relation (e.g. 100:1 reduction).

    Multi-stage mechanisms use a tuple of MotionTransforms covering
    input -> carrier_1 -> ... -> output. Each stage is its own transform
    with the carrier port in between as both an output (of stage k) and
    an input (of stage k+1). Intermediate witness transforms are emitted
    by the compiler so the search can see per-stage ratios.
    """
    input_port: str
    input_dof: Literal["x", "y"]
    output_port: str
    output_dof: Literal["x", "y"]
    ratio_input_to_output: float
    sign: Literal["same", "opposite"]
    tolerance_pct: float

    def __post_init__(self) -> None:
        if self.ratio_input_to_output <= 0:
            raise ValueError("ratio_input_to_output must be positive")
        if self.tolerance_pct < 0:
            raise ValueError("tolerance_pct must be >= 0")


@dataclass(frozen=True)
class ParasiticLimit:
    port: str
    intended_dof: Literal["x", "y"]
    forbidden_dof: Literal["x", "y"]
    max_ratio: float


@dataclass(frozen=True)
class RigidBodyLimit:
    port: str
    max_tilt_to_stroke_rms: float
    max_internal_residual_to_stroke_rms: float | None = None


@dataclass(frozen=True)
class FabricationLimits:
    min_feature_mm: float
    min_gap_mm: float
    process: str = "wire_edm"


@dataclass(frozen=True)
class FlexureProblemSpec:
    name: str
    domain_width_mm: float
    domain_height_mm: float
    plate_thickness_mm: float
    material_name: str
    mounts: tuple[Region, ...]
    passive_bodies: tuple[PassiveBodySpec, ...]
    load_cases: tuple[LoadCaseSpec, ...]
    motion_targets: tuple[MotionTarget, ...]
    motion_transforms: tuple[MotionTransform, ...]
    parasitic_limits: tuple[ParasiticLimit, ...]
    rigid_body_limits: tuple[RigidBodyLimit, ...]
    fabrication: FabricationLimits
    # M1 physical blade spacing flag (Tier 3 Milestone 1, 2026-05-12).
    # Default False: all N blades attach to the same two body-centroid nodes
    # (existing behavior, byte-identical canonical-seed FEA semantics).
    # When True: each blade gets its own pair of endpoint nodes offset
    # perpendicular to the source→target chord, making blade_spacing_mm
    # physically meaningful in FEA.  Opt-in for research runs; never flip
    # the default without a full M2 canonical-seed audit.
    physical_blade_spacing: bool = False

    def with_motion_transforms(
        self, transforms: tuple[MotionTransform, ...]
    ) -> "FlexureProblemSpec":
        return replace(self, motion_transforms=transforms)


def spec_to_json(spec: FlexureProblemSpec) -> str:
    return json.dumps(asdict(spec), allow_nan=False, indent=2, sort_keys=True)


def _decode_region(payload: dict) -> Region:
    return Region(**payload)


def _decode_passive_body(payload: dict) -> PassiveBodySpec:
    return PassiveBodySpec(name=payload["name"], region=_decode_region(payload["region"]), role=payload["role"])


def _decode_load_case(payload: dict) -> LoadCaseSpec:
    return LoadCaseSpec(name=payload["name"], forces=tuple(tuple(f) for f in payload["forces"]))


def _decode_motion_target(payload: dict) -> MotionTarget:
    return MotionTarget(**payload)


def _decode_motion_transform(payload: dict) -> MotionTransform:
    return MotionTransform(**payload)


def _decode_parasitic_limit(payload: dict) -> ParasiticLimit:
    return ParasiticLimit(**payload)


def _decode_rigid_body_limit(payload: dict) -> RigidBodyLimit:
    return RigidBodyLimit(**payload)


def spec_from_json(payload: str) -> FlexureProblemSpec:
    raw = json.loads(payload)
    return FlexureProblemSpec(
        name=raw["name"],
        domain_width_mm=raw["domain_width_mm"],
        domain_height_mm=raw["domain_height_mm"],
        plate_thickness_mm=raw["plate_thickness_mm"],
        material_name=raw["material_name"],
        mounts=tuple(_decode_region(r) for r in raw["mounts"]),
        passive_bodies=tuple(_decode_passive_body(b) for b in raw["passive_bodies"]),
        load_cases=tuple(_decode_load_case(lc) for lc in raw["load_cases"]),
        motion_targets=tuple(_decode_motion_target(m) for m in raw["motion_targets"]),
        motion_transforms=tuple(_decode_motion_transform(m) for m in raw["motion_transforms"]),
        parasitic_limits=tuple(_decode_parasitic_limit(p) for p in raw["parasitic_limits"]),
        rigid_body_limits=tuple(_decode_rigid_body_limit(r) for r in raw["rigid_body_limits"]),
        fabrication=FabricationLimits(**raw["fabrication"]),
        # Backward compat: pre-M1 JSON files lack this field; default False.
        physical_blade_spacing=bool(raw.get("physical_blade_spacing", False)),
    )
