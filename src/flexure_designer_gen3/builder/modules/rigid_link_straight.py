"""Module: rigid_link_straight — collinear rigid extension between two ports.

Two ports, length_mm and link_width_mm parameters. Rigid translation; no
bending. Geometric audit gates per process (length/width bounds, no self-
crossing, min web thickness for the destination process).
"""
from __future__ import annotations

import math
from typing import Any

from flexure_designer_gen3.builder.fragments import (
    NonlinearModelFragment,
    PortTerminal,
    namespace,
)
from flexure_designer_gen3.builder.registry import (
    AttachableRegionSpec,
    ModuleCatalogEntry,
    ParameterSpec,
    PortSpec,
    ProcessLimits,
    register_model,
    register_module,
)
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearNode

_RIGID_STIFFNESS_RATIO = 1000.0
_E_MPA_RIGID = 200_000.0  # rigid-stub convention (not a material claim); see materials.py
_PLATE_THICKNESS_MM = 3.0


def _port_in_pos(params: dict[str, float]) -> tuple[float, float]:
    return (0.0, 0.0)


def _port_out_pos(params: dict[str, float]) -> tuple[float, float]:
    return (float(params.get("length_mm", 30.0)), 0.0)


def _geometry(params: dict[str, float], world_x_mm: float, world_y_mm: float,
              rotation_deg: float = 0.0) -> dict[str, list]:
    """Rectangle from (0,-w/2) to (length,+w/2); rotates around the module's
    local origin (the 'in' port) by rotation_deg before translating to
    (world_x_mm, world_y_mm)."""
    import math
    L = float(params.get("length_mm", 30.0))
    w = float(params.get("link_width_mm", 4.0))
    half = w / 2.0
    local = [
        (0.0, -half),
        (L, -half),
        (L, half),
        (0.0, half),
        (0.0, -half),
    ]
    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)
    outline = [
        (world_x_mm + c * x - s * y, world_y_mm + s * x + c * y)
        for (x, y) in local
    ]
    return {"outline": [outline], "holes": []}


def _kinematic(input_value_mm: float, params: dict[str, float]) -> dict[str, float]:
    """Rigid: zero internal deflection. The whole body translates rigidly
    with its base port (handled by the server's world_offset propagation).

    output_displacement_mm is the LOCAL-FRAME deflection of the output port
    relative to the base port. For a rigid link this is always 0 — the
    output port maintains its rest distance (L, 0) from the base port.
    Body motion comes from the upstream chain, not from this kinematic.
    """
    L = float(params.get("length_mm", 30.0))
    w = float(params.get("link_width_mm", 4.0))
    half = w / 2.0
    rest_outline = [
        (0.0, -half), (L, -half), (L, half), (0.0, half), (0.0, -half),
    ]
    return {
        "output_displacement_mm": 0.0,  # rigid: no internal deflection
        "parasitic_x_mm": 0.0,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "deformed_outline_local": [rest_outline],
    }


def _analysis(params, world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0,
              instance_id="rigid_link_straight", extra_snap_points=()):
    L = float(params.get("length_mm", 30.0))
    w = float(params.get("link_width_mm", 4.0))
    A = w * _PLATE_THICKNESS_MM * _RIGID_STIFFNESS_RATIO
    I = (_PLATE_THICKNESS_MM * w ** 3 / 12.0) * _RIGID_STIFFNESS_RATIO
    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def to_world(lx, ly):
        return (world_x_mm + c * lx - s * ly, world_y_mm + s * lx + c * ly)

    x0, y0 = to_world(0.0, 0.0)
    x1, y1 = to_world(L, 0.0)
    n_in = NonlinearNode(name=namespace(instance_id, "in"), x_mm=x0, y_mm=y0,
                         role="connector", fixed=False)
    n_out = NonlinearNode(name=namespace(instance_id, "out"), x_mm=x1, y_mm=y1,
                          role="connector", fixed=False)
    elem = CorotationalBeamElement(
        name=namespace(instance_id, "link"), node_a=n_in.name, node_b=n_out.name,
        E_mpa=_E_MPA_RIGID, area_mm2=A, inertia_mm4=I, length_mm=L,
        family="rigid_stub", blade_count=1)
    terms = (PortTerminal("in", n_in.name, x0, y0),
             PortTerminal("out", n_out.name, x1, y1))
    snap_nodes, snap_elems, snap_terms = [], [], []
    for sp in extra_snap_points:
        sid = str(sp["id"])
        sx, sy = to_world(float(sp["local_x_mm"]), float(sp["local_y_mm"]))
        if math.hypot(sx - x0, sy - y0) < 1e-6:
            # snap coincides with the 'in' node -> bind directly there (no zero-length spoke)
            snap_terms.append(PortTerminal(sid, n_in.name, sx, sy))
            continue
        snode = NonlinearNode(name=namespace(instance_id, sid), x_mm=sx, y_mm=sy,
                              role="connector", fixed=False)
        snap_elems.append(CorotationalBeamElement(
            name=namespace(instance_id, f"spoke_{sid}"), node_a=n_in.name, node_b=snode.name,
            E_mpa=_E_MPA_RIGID, area_mm2=A, inertia_mm4=I,
            length_mm=max(math.hypot(sx - x0, sy - y0), 0.01), family="rigid_stub", blade_count=1))
        snap_nodes.append(snode)
        snap_terms.append(PortTerminal(sid, snode.name, sx, sy))
    return NonlinearModelFragment(
        instance_id=instance_id, nodes=(n_in, n_out) + tuple(snap_nodes),
        elements=(elem,) + tuple(snap_elems), port_terminals=terms + tuple(snap_terms),
        motion_transforms=(), notes=())


def _audit(params: dict[str, float]) -> dict[str, Any]:
    """Geometric/manufacturing audit: length/width bounds + cross-check."""
    L = float(params.get("length_mm", 30.0))
    w = float(params.get("link_width_mm", 4.0))
    issues = []
    if L < 5.0:
        issues.append(f"length {L:.1f} mm below minimum 5.0 mm")
    if L > 200.0:
        issues.append(f"length {L:.1f} mm above maximum 200.0 mm")
    if w < 1.0:
        issues.append(f"link_width {w:.2f} mm below minimum 1.0 mm")
    if w > 20.0:
        issues.append(f"link_width {w:.2f} mm above maximum 20.0 mm")
    if w < 0.05 * L:
        issues.append(
            f"link_width {w:.2f} mm is < 5% of length {L:.1f} mm; "
            "may buckle under compression."
        )
    return {
        "available": True,
        "tier": "geometric (V1 alpha)",
        "passed": not issues,
        "issues": issues,
        "length_mm": L,
        "link_width_mm": w,
    }


def _region_body(params: dict[str, float]) -> list[tuple[float, float]]:
    """Attachable-region polygon for the link body in LOCAL coordinates.

    The link rectangle spans (0, -half_w) to (length_mm, +half_w) in local
    coords (origin at the 'in' port, +x toward 'out' port, y symmetric about
    the centreline).  The polygon is a closed ring (first point repeated last).
    """
    L = float(params.get("length_mm", 30.0))
    half_w = float(params.get("link_width_mm", 4.0)) / 2.0
    return [
        (0.0,    -half_w),
        (L,      -half_w),
        (L,       half_w),
        (0.0,     half_w),
        (0.0,    -half_w),
    ]


register_model("rigid_link_straight.port.in", _port_in_pos)
register_model("rigid_link_straight.port.out", _port_out_pos)
register_model("rigid_link_straight.geometry", _geometry)
register_model("rigid_link_straight.kinematic", _kinematic)
register_model("rigid_link_straight.analysis", _analysis)
register_model("rigid_link_straight.audit", _audit)
register_model("rigid_link_straight.region.body", _region_body)


_ENTRY = ModuleCatalogEntry(
    id="rigid_link_straight",
    display_name="Rigid link (straight)",
    family="rigid_link",
    validation_tier="geometric",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Rigid extension; geometric audit only (length/width bounds, "
        "buckling heuristic). Stress-transfer validated in whole-composition FE."
    ),
    schematic_svg_path="builder/schematics/rigid_link_straight.svg",
    parameters=(
        ParameterSpec(
            name="length_mm",
            label="Length",
            units="mm",
            default=30.0,
            min=5.0,
            max=200.0,
            validated_band=(10.0, 100.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="link_width_mm",
            label="Width",
            units="mm",
            default=4.0,
            min=1.0,
            max=20.0,
            validated_band=(2.0, 10.0),
            seed_ticks=(),
        ),
    ),
    ports=(
        PortSpec(
            id="in", role="input", dof_axis_local="ty",
            allowed_connection_roles=("output", "mount", "input"),
            local_position_model="rigid_link_straight.port.in",
            groundable=True,
            display_name="base end",
        ),
        PortSpec(
            id="out", role="output", dof_axis_local="ty",
            allowed_connection_roles=("input", "mount", "output"),
            local_position_model="rigid_link_straight.port.out",
            groundable=True,
            display_name="far end",
        ),
    ),
    attachable_regions=(
        AttachableRegionSpec(
            id="body", display_name="Body",
            region_geometry_model="rigid_link_straight.region.body",
            rigid_body_ref="in",
            connects_to_ports=("in", "out"),
        ),
    ),
    geometry_model="rigid_link_straight.geometry",
    analysis_model="rigid_link_straight.analysis",
    kinematic_model="rigid_link_straight.kinematic",
    audit_model="rigid_link_straight.audit",
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.40},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.40, 0.50, 0.60, 0.80, 1.00],
            "min_in_plane_blade_width_mm": 1.0,  # rigid link, not bending
        },
    ),
    process_compat=("wire_edm", "fdm_extrude", "spring_steel"),
    is_connector=True,
    v1_export_blocked_reason=None,
)

register_module(_ENTRY)
