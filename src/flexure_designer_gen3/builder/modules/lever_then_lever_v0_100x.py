"""Module: lever_then_lever_v0_100x — two-stage lever reducer, ~100:1.

V1 alpha:
- geometry_model reuses composer.py's lever module geometry.
- kinematic_model reuses composer.py's lever PRBM forward kinematics.
- analysis_model V1 beta (stubbed for V1 alpha).
- audit_model returns canonical-seed cached evidence for cand_0024
  (refined ratio 77.09, bending 1093 MPa @ n_seg=16).

Manufacturing tier: clear. Multiple production seeds available.
"""
from __future__ import annotations

from typing import Any

import flexure_designer_gen3.composer as _composer
from flexure_designer_gen3.builder.registry import (
    ModuleCatalogEntry,
    ParameterSpec,
    PortSpec,
    ProcessLimits,
    register_model,
    register_module,
)


_PLATE_W = 120.0
_PLATE_H = 80.0


def _port_input_pos(params: dict[str, float]) -> tuple[float, float]:
    return (0.0, _PLATE_H / 2.0)


def _port_output_pos(params: dict[str, float]) -> tuple[float, float]:
    return (_PLATE_W, _PLATE_H / 2.0)


def _port_mount_bl(params: dict[str, float]) -> tuple[float, float]:
    return (0.0, 0.0)


def _port_mount_br(params: dict[str, float]) -> tuple[float, float]:
    return (_PLATE_W, 0.0)


def _geometry(params: dict[str, float], world_x_mm: float, world_y_mm: float) -> dict[str, list]:
    """Reuses composer.py's _lever_module_geometry."""
    class _M:
        instance_id = "_builder_lever"
        module_id = "lever_then_lever_reducer"
        x_mm = world_x_mm
        y_mm = world_y_mm

        @property
        def parameters(self):
            return {
                "target_ratio": params.get("target_ratio", 100.0),
                "plate_thickness_mm": params.get("plate_thickness_mm", 3.0),
            }

    return _composer._lever_module_geometry(_M())


def _kinematic(input_value_mm: float, params: dict[str, float]) -> dict[str, float]:
    return _composer.module_forward_kinematics(
        "lever_then_lever_reducer", input_value_mm, params or {}
    )


def _analysis_stub(*args, **kwargs):
    raise NotImplementedError(
        "lever_then_lever_v0_100x.analysis: live FE lowering pending V1 beta."
    )


def _audit_cached_evidence(params: dict[str, float]) -> dict[str, Any]:
    from flexure_designer_gen3 import canonical_seed_pool as cp

    target_ratio = params.get("target_ratio", 100.0)
    seeds = cp.production_seeds("lever_then_lever")
    seed = None
    for s in seeds:
        if s.candidate_id == "lever_then_lever_cand_0024":
            seed = s
            break
    if seed is None and seeds:
        seed = seeds[0]
    if seed is None:
        return {"available": False, "reason": "no production seed for lever_then_lever"}

    in_band = 70.0 <= target_ratio <= 130.0
    return {
        "available": True,
        "tier": "canonical-seed-cached (V1 alpha)",
        "candidate_id": seed.candidate_id,
        "refined_signed_ratio": seed.refined_signed_ratio,
        "refined_max_bending_mpa": seed.refined_max_bending_stress_proxy_in_plane_mpa,
        "refined_n_seg": seed.refined_n_seg,
        "refined_sign_ok": seed.refined_sign_ok,
        "target_ratio_in_validated_band": in_band,
        "validated_band": (70.0, 130.0),
        "note": (
            "Evidence is from canonical seed at default parameters. Tuned "
            "values not yet re-audited at refined fidelity (V1 beta)."
        ),
    }


# Register all models.
register_model("lever_then_lever_v0_100x.port.input", _port_input_pos)
register_model("lever_then_lever_v0_100x.port.output", _port_output_pos)
register_model("lever_then_lever_v0_100x.port.mount_bl", _port_mount_bl)
register_model("lever_then_lever_v0_100x.port.mount_br", _port_mount_br)
register_model("lever_then_lever_v0_100x.geometry", _geometry)
register_model("lever_then_lever_v0_100x.kinematic", _kinematic)
register_model("lever_then_lever_v0_100x.analysis", _analysis_stub)
register_model("lever_then_lever_v0_100x.audit", _audit_cached_evidence)


_ENTRY = ModuleCatalogEntry(
    id="lever_then_lever_v0_100x",
    display_name="Two-stage lever reducer (WLI 100:1)",
    family="lever_then_lever",
    validation_tier="refined",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "lever_then_lever_cand_0024 (production, refined): ratio 77.09 / "
        "bending 1093 MPa @ n_seg=16. 3 production seeds total."
    ),
    schematic_svg_path="builder/schematics/lever_then_lever_v0_100x.svg",
    parameters=(
        ParameterSpec(
            name="target_ratio",
            label="Target reduction ratio (input:output)",
            units="x",
            default=100.0,
            min=10.0,
            max=250.0,
            validated_band=(70.0, 130.0),
            seed_ticks=(77.09, 100.0),
        ),
        ParameterSpec(
            name="plate_thickness_mm",
            label="Plate thickness (out-of-plane)",
            units="mm",
            default=3.0,
            min=1.0,
            max=12.0,
            validated_band=(2.0, 5.0),
            seed_ticks=(3.0,),
        ),
    ),
    ports=(
        PortSpec(
            id="input", role="input", dof_axis_local="ty",
            allowed_connection_roles=("output",),
            local_position_model="lever_then_lever_v0_100x.port.input",
            sign_convention="+",
        ),
        PortSpec(
            id="output", role="output", dof_axis_local="ty",
            allowed_connection_roles=("input",),
            local_position_model="lever_then_lever_v0_100x.port.output",
            sign_convention="+",
        ),
        PortSpec(
            id="mount_bl", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="lever_then_lever_v0_100x.port.mount_bl",
        ),
        PortSpec(
            id="mount_br", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="lever_then_lever_v0_100x.port.mount_br",
        ),
    ),
    geometry_model="lever_then_lever_v0_100x.geometry",
    analysis_model="lever_then_lever_v0_100x.analysis",
    kinematic_model="lever_then_lever_v0_100x.kinematic",
    audit_model="lever_then_lever_v0_100x.audit",
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.40},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.50, 0.60, 0.80, 1.00],
            "min_in_plane_blade_width_mm": 4.0,
        },
    ),
    process_compat=("wire_edm", "spring_steel"),
    is_connector=False,
    v1_export_blocked_reason=None,
)

register_module(_ENTRY)
