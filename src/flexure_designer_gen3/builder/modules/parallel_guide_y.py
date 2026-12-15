"""Module: parallel_guide_y — 1:1 Z-stage guide, y-motion.

V1 alpha:
- geometry_model reuses composer.py's z-guide module geometry (the 4-blade
  compound parallelogram landed 2026-05-17 in commit c6ab579).
- kinematic_model reuses composer.py's z-guide PRBM forward kinematics.
- analysis_model is V1 beta — for V1 alpha we only surface the
  canonical-seed evidence; the audit function reads parallel_guide_cand_0001
  refined-fidelity metrics from canonical_seed_pool.

Manufacturing tier: caveated (blocking_until_process_audit_clears) per
spec §4.5 — Q-Day98-PG-spacing geometric-crossing audit pending M2.
"""
from __future__ import annotations

import math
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


_PLATE_W = 60.0
_PLATE_H = 60.0


def _port_input_pos(params: dict[str, float]) -> tuple[float, float]:
    # Stage center is at plate center; input is the same point (1:1 guide).
    return (_PLATE_W / 2.0, _PLATE_H / 2.0)


def _port_output_pos(params: dict[str, float]) -> tuple[float, float]:
    return (_PLATE_W / 2.0, _PLATE_H / 2.0)


def _port_mount_bl(params: dict[str, float]) -> tuple[float, float]:
    return (2.5, 2.5)


def _port_mount_br(params: dict[str, float]) -> tuple[float, float]:
    return (_PLATE_W - 6.5, 2.5)


def _port_mount_tl(params: dict[str, float]) -> tuple[float, float]:
    return (2.5, _PLATE_H - 6.5)


def _port_mount_tr(params: dict[str, float]) -> tuple[float, float]:
    return (_PLATE_W - 6.5, _PLATE_H - 6.5)


def _geometry(params: dict[str, float], world_x_mm: float, world_y_mm: float) -> dict[str, list]:
    """Return polylines in world frame: {"outline": [...], "holes": [...]}.

    Reuses composer.py's _z_guide_module_geometry which produces the
    fixed-corrected 4-blade compound parallelogram pattern.
    """
    # Build a CompositionModule-like dummy to pass to the existing geometry fn.
    class _M:
        instance_id = "_builder_zg"
        module_id = "parallel_blade_z_guide"
        x_mm = world_x_mm
        y_mm = world_y_mm

        @property
        def parameters(self):
            return {
                "blade_thickness_mm": params.get("blade_thickness_mm", 0.55),
                "plate_thickness_mm": params.get("plate_thickness_mm", 3.0),
            }

    return _composer._z_guide_module_geometry(_M())


def _kinematic(input_value_mm: float, params: dict[str, float]) -> dict[str, float]:
    """PRBM forward kinematics for the parallel-blade z-guide.

    Returns: output_displacement_mm, parasitic_x_mm, parasitic_y_mm,
    parasitic_tip_rad, deformed_polylines (None for V1 alpha — the
    canvas applies a rigid stage translation visually).
    """
    return _composer.module_forward_kinematics(
        "parallel_blade_z_guide", input_value_mm, params or {}
    )


def _analysis_stub(*args, **kwargs):
    """V1 beta: live FE analysis. For V1 alpha, raises NotImplementedError;
    the audit function in builder/audit.py falls back to canonical-seed
    evidence.
    """
    raise NotImplementedError(
        "parallel_guide_y.analysis: live FE lowering pending V1 beta — see "
        "docs/superpowers/specs/2026-05-17-builder-design.md §10.1 Slice A "
        "task 3 (per-module analysis models)."
    )


def _audit_cached_evidence(params: dict[str, float]) -> dict[str, Any]:
    """V1 alpha audit: return canonical-seed-cached evidence for
    parallel_guide_cand_0001 (refined-fidelity, manufacturing-caveated).
    """
    from flexure_designer_gen3 import canonical_seed_pool as cp

    seeds = cp.production_seeds("parallel_guide")
    seed = seeds[0] if seeds else None
    if seed is None:
        return {"available": False, "reason": "no production seed for parallel_guide"}
    return {
        "available": True,
        "tier": "canonical-seed-cached (V1 alpha)",
        "candidate_id": seed.candidate_id,
        "refined_signed_ratio": seed.refined_signed_ratio,
        "refined_max_bending_mpa": seed.refined_max_bending_stress_proxy_in_plane_mpa,
        "refined_n_seg": seed.refined_n_seg,
        "refined_sign_ok": seed.refined_sign_ok,
        "note": (
            "Evidence is from the canonical-seed pool at default parameters. "
            "Tuned parameters are not yet re-audited at refined fidelity "
            "(V1 beta). Manufacturing audit (geometric crossings under "
            "physical-spacing) is also pending — see spec §4.4 "
            "blocking_until_process_audit_clears."
        ),
    }


# ---------------------------------------------------------------------------
# Register models in the registry.
# ---------------------------------------------------------------------------

register_model("parallel_guide_y.port.input", _port_input_pos)
register_model("parallel_guide_y.port.output", _port_output_pos)
register_model("parallel_guide_y.port.mount_bl", _port_mount_bl)
register_model("parallel_guide_y.port.mount_br", _port_mount_br)
register_model("parallel_guide_y.port.mount_tl", _port_mount_tl)
register_model("parallel_guide_y.port.mount_tr", _port_mount_tr)
register_model("parallel_guide_y.geometry", _geometry)
register_model("parallel_guide_y.kinematic", _kinematic)
register_model("parallel_guide_y.analysis", _analysis_stub)
register_model("parallel_guide_y.audit", _audit_cached_evidence)


# ---------------------------------------------------------------------------
# Catalog entry.
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="parallel_guide_y",
    display_name="Parallel-blade Z-stage guide (y-motion)",
    family="parallel_guide",
    validation_tier="refined",
    manufacturing_tier="caveated",
    caveat_class="blocking_until_process_audit_clears",
    caveat_message=(
        "Q-Day98-PG-spacing geometric-crossing audit pending under "
        "physical_blade_spacing=True. Polish export blocked in V1 until the "
        "M2 manufacturability arc clears."
    ),
    evidence_summary=(
        "parallel_guide_cand_0001 (production, refined): ratio 1.001 / "
        "bending 14.45 MPa @ n_seg=8. Manufacturing audit pending."
    ),
    schematic_svg_path="builder/schematics/parallel_guide_y.svg",
    parameters=(
        ParameterSpec(
            name="blade_thickness_mm",
            label="Blade thickness",
            units="mm",
            default=0.55,
            min=0.30,
            max=1.50,
            validated_band=(0.40, 0.80),
            seed_ticks=(0.55,),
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
            local_position_model="parallel_guide_y.port.input",
            sign_convention="+",
        ),
        PortSpec(
            id="output", role="output", dof_axis_local="ty",
            allowed_connection_roles=("input",),
            local_position_model="parallel_guide_y.port.output",
            sign_convention="+",
        ),
        PortSpec(
            id="mount_bl", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="parallel_guide_y.port.mount_bl",
        ),
        PortSpec(
            id="mount_br", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="parallel_guide_y.port.mount_br",
        ),
        PortSpec(
            id="mount_tl", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="parallel_guide_y.port.mount_tl",
        ),
        PortSpec(
            id="mount_tr", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="parallel_guide_y.port.mount_tr",
        ),
    ),
    geometry_model="parallel_guide_y.geometry",
    analysis_model="parallel_guide_y.analysis",
    kinematic_model="parallel_guide_y.kinematic",
    audit_model="parallel_guide_y.audit",
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.40},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.40, 0.50, 0.60, 0.80],
            "min_in_plane_blade_width_mm": 3.0,
        },
    ),
    process_compat=("wire_edm", "spring_steel"),
    is_connector=False,
    v1_export_blocked_reason=(
        "manufacturing_tier=caveated, caveat_class=blocking_until_process_audit_clears"
    ),
)

register_module(_ENTRY)
