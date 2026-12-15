"""Requirements: what a design must achieve, process-scoped.

RATIO CONVENTION (gen3, signed): ``ratio_in_over_out`` = input stroke / output stroke.
A REDUCER has |ratio_in_over_out| > 1 (the WLI 100:1 stage reads +100: input moves 100x
more than output). An AMPLIFIER has 0 < |ratio_in_over_out| < 1. The inverse quantity
(output/input) is never stored; it is ``realized_gain_output_over_input`` in realized_fea.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, fields
from typing import Any, Literal

from flexure_designer_gen3.builder._json_strict import dumps_strict
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
from flexure_designer_gen3.builder.materials import MATERIALS
from flexure_designer_gen3.builder.realized_fea import RATIO_BAND_MULTIPLIER

KINEMATIC_CLASSES = ("guide", "pivot", "reducer", "amplifier", "stage_multidof")
AXES = ("x", "y", "theta")
TIERS = ("T0", "T1", "T2", "T3", "T4")  # same labels as proposer_bench.BenchGoal.tier
PRIMARY_METRICS = ("footprint", "parasitic", "ratio_error", "stress_margin",
                   "stiffness_ratio", "resonance", "output_rotation")
HIGHER_IS_BETTER = ("stress_margin", "stiffness_ratio", "resonance")
STRESS_GATES = ("combined", "bending")
PROCESSES = tuple(_PROCESS_FLOOR_MM)  # ("fdm", "wire_edm"): same names as gate_manufacturability


@dataclass(frozen=True)
class MultiDofContract:
    """Naming contract so verify_coupling* can address an agent's design."""
    drive_anchor_ids: tuple[str, ...]
    output_instance_id: str


def _pos_finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


@dataclass(frozen=True)
class Requirements:
    spec_id: str
    tier: str
    goal_text: str
    kinematic_class: str
    axis: str                                   # x / y / theta
    process: str                                # key of fabrication._PROCESS_FLOOR_MM
    material_id: str                            # key of materials.MATERIALS
    stroke_mm: float | None = None              # rated INPUT stroke (axis x/y)
    stroke_rad: float | None = None             # rated INPUT stroke (axis theta)
    ratio_in_over_out: float | None = None      # signed input/output; reducer > 1
    ratio_band_in_over_out: tuple[float, float] | None = None
    parasitic_max: float | None = None
    # In-plane floors, all DIMENSIONLESS: translation axes (x/y) gate k_axis/k_travel; 'rz' gates
    # k_rz / (k_travel * stiffness_ref_length_mm**2). z/rx/ry floors are accepted but only REPORTED
    # (out-of-plane stiffness is not gated until Q-STIFFMAP-1 is resolved).
    stiffness_floors: dict[str, float] = field(default_factory=dict)
    stiffness_ref_length_mm: float | None = None   # L_ref (payload moment arm) normalising rz floors
    # Guide parasitics at RATED stroke (beam-coupled-CR): cross-axis output translation as a
    # fraction of the output stroke, and rotation of the output stage in rad.
    cross_translation_max_frac: float | None = None
    parasitic_rotation_max_rad: float | None = None
    envelope_wh_mm: tuple[float, float] | None = None
    stress_fraction_max: float = 0.5            # of yield, at rated stroke
    # Which stress field G3 gates on. 'combined' (default) = bending + axial; 'bending' is an opt-in for
    # lever trains whose rigid couplers carry by-design axial load. Both values are always reported.
    stress_gate: Literal["combined", "bending"] = "combined"
    # Linearity limit (guides/stages): stroke-matched actuation force at the rated stroke / linear-spring
    # prediction. A membrane-stiffened (over-constrained) guide reads well above 1; library guides read 1.00.
    force_ratio_to_linear_max: float | None = None
    # Minimum clear rigid platform (width_x, height_y) mm on the moving output stage, so the stage can carry
    # a payload (e.g. an adapter block bolted to its face). Gated in G2 on the output body's own rectangle.
    stage_min_platform_mm: tuple[float, float] | None = None
    min_f1_hz: float | None = None
    payload_kg: float | None = None
    # Plate depth as a design variable (amendment 17): the allowed [min, max] of the design's single plate
    # thickness (every flexure module's out_of_plane_thickness_mm). Unset = depth not constrained, behaviour as before.
    plate_depth_range_mm: tuple[float, float] | None = None
    # Out-of-plane payload gate (amendment 17), reducers with payload_kg and min_f1_hz: the payload is a rigid body of
    # mass payload_kg whose centre of gravity sits on the output platform centre ``payload_cg_above_face_mm`` above
    # the plate face, a solid cylinder of diameter payload_diameter_mm and length payload_length_mm with its axis
    # along the in-plane motion axis. Gated: lowest out-of-plane mode >= min_f1_hz. All three are controller assumptions.
    payload_cg_above_face_mm: float | None = None
    payload_diameter_mm: float | None = None
    payload_length_mm: float | None = None
    # Along-axis offset (mm, magnitude) of the payload CG from the platform centre (amendment 18). The scorer
    # evaluates both signs and gates on the lower frequency. 0 = CG over the platform centre (amendments 17).
    payload_cg_along_axis_mm: float = 0.0
    multi_dof: MultiDofContract | None = None
    primary_metric: str = "footprint"

    def __post_init__(self) -> None:
        def bad(msg: str) -> None:
            raise ValueError(f"Requirements[{self.spec_id!r}]: {msg}")

        if not self.spec_id:
            raise ValueError("Requirements: spec_id must be non-empty")
        if self.tier not in TIERS:
            bad(f"unknown tier {self.tier!r}; expected one of {TIERS}")
        if self.kinematic_class not in KINEMATIC_CLASSES:
            bad(f"unknown kinematic_class {self.kinematic_class!r}; expected one of {KINEMATIC_CLASSES}")
        if self.axis not in AXES:
            bad(f"unknown axis {self.axis!r}; expected one of {AXES}")
        if self.process not in PROCESSES:
            bad(f"unknown process {self.process!r}; expected one of {PROCESSES}")
        if self.material_id not in MATERIALS:
            bad(f"unknown material_id {self.material_id!r}; expected one of {tuple(MATERIALS)}")
        if self.axis == "theta":
            if not _pos_finite(self.stroke_rad) or self.stroke_mm is not None:
                bad("axis 'theta' needs stroke_rad > 0 (finite) and no stroke_mm")
        else:
            if not _pos_finite(self.stroke_mm) or self.stroke_rad is not None:
                bad(f"axis {self.axis!r} needs stroke_mm > 0 (finite) and no stroke_rad")
        r = self.ratio_in_over_out
        if self.kinematic_class in ("reducer", "amplifier"):
            if r is None or not math.isfinite(r) or r == 0:
                bad(f"{self.kinematic_class} requires a finite non-zero ratio_in_over_out")
            if self.kinematic_class == "reducer" and abs(r) <= 1:
                bad(f"reducer needs |ratio_in_over_out| > 1 (input/output), got {r}")
            if self.kinematic_class == "amplifier" and abs(r) >= 1:
                bad(f"amplifier needs |ratio_in_over_out| < 1 (input/output), got {r}")
        elif r is not None and not math.isfinite(r):
            bad("ratio_in_over_out must be finite")
        if self.ratio_band_in_over_out is not None:
            lo, hi = self.ratio_band_in_over_out
            if r is None:
                bad("ratio_band_in_over_out given without ratio_in_over_out")
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                bad(f"ratio_band_in_over_out must be finite with lo < hi, got {(lo, hi)}")
        if self.parasitic_max is not None and not _pos_finite(self.parasitic_max):
            bad("parasitic_max must be finite and > 0")
        for k, v in self.stiffness_floors.items():
            if not isinstance(k, str) or not _pos_finite(v):
                bad(f"stiffness_floors entries must be {{axis_name: finite > 0}}, got {k!r}: {v!r}")
        for name in ("stiffness_ref_length_mm", "cross_translation_max_frac", "parasitic_rotation_max_rad"):
            v = getattr(self, name)
            if v is not None and not _pos_finite(v):
                bad(f"{name} must be finite and > 0")
        if "rz" in self.stiffness_floors and self.stiffness_ref_length_mm is None:
            bad("an 'rz' stiffness floor needs stiffness_ref_length_mm (floor is k_rz/(k_travel*L_ref^2), "
                "dimensionless)")
        if self.envelope_wh_mm is not None and not all(_pos_finite(x) for x in self.envelope_wh_mm):
            bad("envelope_wh_mm must be (w, h) finite and > 0")
        if not (_pos_finite(self.stress_fraction_max) and self.stress_fraction_max <= 1.0):
            bad("stress_fraction_max must be in (0, 1]")
        if self.stress_gate not in STRESS_GATES:
            bad(f"unknown stress_gate {self.stress_gate!r}; expected one of {STRESS_GATES}")
        if self.plate_depth_range_mm is not None:
            pr = self.plate_depth_range_mm
            if not (isinstance(pr, (tuple, list)) and len(pr) == 2 and all(_pos_finite(x) for x in pr)
                    and pr[0] <= pr[1]):
                bad("plate_depth_range_mm must be (min, max), both finite and > 0, min <= max")
        oop = (self.payload_cg_above_face_mm, self.payload_diameter_mm, self.payload_length_mm)
        if any(v is not None for v in oop):
            if not all(_pos_finite(v) for v in oop):
                bad("payload_cg_above_face_mm, payload_diameter_mm and payload_length_mm must be given together, "
                    "each finite and > 0")
            if self.payload_kg is None or self.min_f1_hz is None or self.kinematic_class != "reducer":
                bad("the out-of-plane payload gate needs a reducer with payload_kg and min_f1_hz")
        if not (isinstance(self.payload_cg_along_axis_mm, (int, float)) and math.isfinite(self.payload_cg_along_axis_mm)
                and self.payload_cg_along_axis_mm >= 0.0):
            bad("payload_cg_along_axis_mm must be finite and >= 0")
        if self.payload_cg_along_axis_mm and self.payload_cg_above_face_mm is None:
            bad("payload_cg_along_axis_mm needs the out-of-plane payload gate fields")
        for name in ("min_f1_hz", "payload_kg"):
            v = getattr(self, name)
            if v is not None and not _pos_finite(v):
                bad(f"{name} must be finite and > 0")
        if self.force_ratio_to_linear_max is not None and not (
                _pos_finite(self.force_ratio_to_linear_max) and self.force_ratio_to_linear_max > 1.0):
            bad("force_ratio_to_linear_max must be finite and > 1.0")
        if self.stage_min_platform_mm is not None:
            p = self.stage_min_platform_mm
            if not (isinstance(p, (tuple, list)) and len(p) == 2
                    and all(_pos_finite(x) for x in p)):
                bad("stage_min_platform_mm must be (width_x, height_y), both finite and > 0")
        if self.kinematic_class == "stage_multidof" and self.multi_dof is None:
            bad("stage_multidof requires a multi_dof naming contract")
        if self.primary_metric not in PRIMARY_METRICS:
            bad(f"unknown primary_metric {self.primary_metric!r}; expected one of {PRIMARY_METRICS}")

    @property
    def resolved_ratio_band(self) -> tuple[float, float] | None:
        """Declared band, else realized multiplier (0.7,1.3) for |ratio|>=10, +/-10% below."""
        if self.ratio_in_over_out is None:
            return None
        if self.ratio_band_in_over_out is not None:
            return tuple(self.ratio_band_in_over_out)  # type: ignore[return-value]
        r = self.ratio_in_over_out
        m = RATIO_BAND_MULTIPLIER if abs(r) >= 10 else (0.9, 1.1)
        a, b = r * m[0], r * m[1]
        return (min(a, b), max(a, b))

    def to_dict(self) -> dict:
        d: dict[str, Any] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name == "multi_dof" and v is not None:
                v = {"drive_anchor_ids": list(v.drive_anchor_ids),
                     "output_instance_id": v.output_instance_id}
            elif isinstance(v, tuple):
                v = list(v)
            d[f.name] = v
        return d

    def to_json(self) -> str:
        return dumps_strict(self.to_dict(), sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict) -> "Requirements":
        names = {f.name for f in fields(cls)}
        unknown = set(d) - names
        if unknown:
            raise ValueError(f"Requirements.from_dict: unknown keys {sorted(unknown)}")
        kw = dict(d)
        for k in ("ratio_band_in_over_out", "envelope_wh_mm", "stage_min_platform_mm", "plate_depth_range_mm"):
            if kw.get(k) is not None:
                kw[k] = tuple(kw[k])
        if kw.get("multi_dof") is not None:
            m = kw["multi_dof"]
            kw["multi_dof"] = MultiDofContract(tuple(m["drive_anchor_ids"]), m["output_instance_id"])
        return cls(**kw)

    @classmethod
    def from_json(cls, s: str) -> "Requirements":
        import json
        return cls.from_dict(json.loads(s))
