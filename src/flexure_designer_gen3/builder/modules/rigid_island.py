"""Module: rigid_island — a rectangular rigid body with 4 attachment ports.

4 ports at the N/E/S/W edge midpoints of the rectangle.  Designed for
compound-flexure compositions where intermediate stages need multiple blade
attachments (e.g., compound parallelogram).

Coordinate convention
---------------------
Local frame: origin at the rectangle's centre, +x right, +y up.
Rectangle spans (-width/2, -height/2) to (+width/2, +height/2).

Port positions (local)
-----------------------
  port_n : (0,          +height/2)   north midpoint
  port_e : (+width/2,   0)           east midpoint
  port_s : (0,          -height/2)   south midpoint
  port_w : (-width/2,   0)           west midpoint

Connectivity notes
------------------
- All 4 ports have role="output" so any blade attached to any island port
  treats the island as its upstream motion source.
- All ports are groundable=True — bolting any port to a mount anchor makes
  the island the structural frame. The island can also be held up by
  attached blades (whose fixed_end provides ground) when used as an
  intermediate moving stage in a compound flexure.
- At least one port must end up coincident with a chain that reaches the
  input anchor; the connectivity graph's BFS closure from the input anchor
  naturally propagates through any coincident blade port → island port edge.

Kinematic model
---------------
Zero internal deflection (rigid body).  Body motion comes from the upstream
chain's world_offset propagation, exactly like rigid_link_straight.

Audit model
-----------
Geometric-tier: width/height bounds, minimum area, aspect-ratio cap.
No FE.

Analysis model
--------------
NotImplementedError — V1 beta.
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


# ---------------------------------------------------------------------------
# Port local-position models
# ---------------------------------------------------------------------------

def _port_n_pos(params: dict[str, float]) -> tuple[float, float]:
    h = float(params.get("height_mm", 20.0))
    return (0.0, h / 2.0)


def _port_e_pos(params: dict[str, float]) -> tuple[float, float]:
    w = float(params.get("width_mm", 30.0))
    return (w / 2.0, 0.0)


def _port_s_pos(params: dict[str, float]) -> tuple[float, float]:
    h = float(params.get("height_mm", 20.0))
    return (0.0, -h / 2.0)


def _port_w_pos(params: dict[str, float]) -> tuple[float, float]:
    w = float(params.get("width_mm", 30.0))
    return (-w / 2.0, 0.0)


# ---------------------------------------------------------------------------
# Geometry model
# ---------------------------------------------------------------------------

def _geometry(
    params: dict[str, float],
    world_x_mm: float,
    world_y_mm: float,
    rotation_deg: float = 0.0,
) -> dict[str, list]:
    """Rectangle outline centred at the local origin, rotated by rotation_deg,
    then translated to (world_x_mm, world_y_mm).

    The module's local origin is at the rectangle's centre (unlike
    rigid_link_straight where the origin is at the 'in' port endpoint).
    """
    w = float(params.get("width_mm", 30.0))
    h = float(params.get("height_mm", 20.0))
    hw = w / 2.0
    hh = h / 2.0
    # Local corners (CCW from bottom-left); close with repeated first point.
    local = [
        (-hw, -hh),
        ( hw, -hh),
        ( hw,  hh),
        (-hw,  hh),
        (-hw, -hh),  # close
    ]
    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)
    outline = [
        (world_x_mm + c * x - s * y, world_y_mm + s * x + c * y)
        for (x, y) in local
    ]
    return {"outline": [outline], "holes": []}


# ---------------------------------------------------------------------------
# Kinematic model
# ---------------------------------------------------------------------------

def _kinematic(
    input_value_mm: float,
    params: dict[str, float],
) -> dict[str, Any]:
    """Rigid island: zero internal deflection.

    output_displacement_mm is the LOCAL-FRAME deflection of any output port
    relative to the module's local origin.  For a rigid body this is always
    0.  Body motion comes from the upstream chain (same as rigid_link_straight).
    """
    w = float(params.get("width_mm", 30.0))
    h = float(params.get("height_mm", 20.0))
    hw = w / 2.0
    hh = h / 2.0
    rest_outline = [
        (-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh),
    ]
    return {
        "output_displacement_mm": 0.0,
        "parasitic_x_mm": 0.0,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "deformed_outline_local": [rest_outline],
    }


# ---------------------------------------------------------------------------
# Audit model (geometric tier)
# ---------------------------------------------------------------------------

def _audit(params: dict[str, float]) -> dict[str, Any]:
    """Geometric audit: dimension bounds, minimum area, aspect-ratio cap."""
    w = float(params.get("width_mm", 30.0))
    h = float(params.get("height_mm", 20.0))
    issues: list[str] = []

    if w < 5.0:
        issues.append(f"width {w:.1f} mm below minimum 5.0 mm")
    if w > 200.0:
        issues.append(f"width {w:.1f} mm above maximum 200.0 mm")
    if h < 5.0:
        issues.append(f"height {h:.1f} mm below minimum 5.0 mm")
    if h > 200.0:
        issues.append(f"height {h:.1f} mm above maximum 200.0 mm")

    area = w * h
    if area < 25.0:
        issues.append(
            f"area {area:.1f} mm² below minimum 25 mm² "
            "(width × height must be ≥ 25 mm²)"
        )

    aspect = max(w, h) / max(min(w, h), 1e-9)
    if aspect > 20.0:
        issues.append(
            f"aspect ratio {aspect:.1f} > 20 (sliver risk); "
            "reduce the ratio of width to height (or vice versa)."
        )

    return {
        "available": True,
        "tier": "geometric (V1 alpha)",
        "passed": not issues,
        "issues": issues,
        "width_mm": w,
        "height_mm": h,
        "area_mm2": area,
        "aspect_ratio": aspect,
    }


# ---------------------------------------------------------------------------
# Analysis model: hub-and-spoke rigid star
# ---------------------------------------------------------------------------

def _analysis(params, world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0,
              instance_id="rigid_island", extra_snap_points=()):
    w = float(params.get("width_mm", 30.0))
    h = float(params.get("height_mm", 20.0))
    ref_w = max(min(w, h) * 0.25, 2.0)
    A = ref_w * _PLATE_THICKNESS_MM * _RIGID_STIFFNESS_RATIO
    I = (_PLATE_THICKNESS_MM * ref_w ** 3 / 12.0) * _RIGID_STIFFNESS_RATIO
    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def to_world(lx, ly):
        return (world_x_mm + c * lx - s * ly, world_y_mm + s * lx + c * ly)

    local_ports = {"port_n": (0.0, h / 2.0), "port_e": (w / 2.0, 0.0),
                   "port_s": (0.0, -h / 2.0), "port_w": (-w / 2.0, 0.0)}
    hx, hy = to_world(0.0, 0.0)
    hub = NonlinearNode(name=namespace(instance_id, "hub"), x_mm=hx, y_mm=hy,
                        role="connector", fixed=False)
    nodes = [hub]
    elements = []
    terminals = []
    for pid, (lx, ly) in local_ports.items():
        px, py = to_world(lx, ly)
        pnode = NonlinearNode(name=namespace(instance_id, pid), x_mm=px, y_mm=py,
                              role="connector", fixed=False)
        spoke_len = math.hypot(px - hx, py - hy)
        elements.append(CorotationalBeamElement(
            name=namespace(instance_id, f"spoke_{pid}"),
            node_a=hub.name, node_b=pnode.name,
            E_mpa=_E_MPA_RIGID, area_mm2=A, inertia_mm4=I,
            length_mm=max(spoke_len, 0.01), family="rigid_stub", blade_count=1))
        nodes.append(pnode)
        terminals.append(PortTerminal(pid, pnode.name, px, py))
    # User-defined snap points become additional rigid attach nodes (hub spokes),
    # so another module's port can bind anywhere on this body. This is the basis
    # for nesting: an inner stage grounds to this (moving) body, not to world.
    for sp in extra_snap_points:
        sid = str(sp["id"])
        lx, ly = float(sp["local_x_mm"]), float(sp["local_y_mm"])
        px, py = to_world(lx, ly)
        if math.hypot(px - hx, py - hy) < 1e-6:
            # snap coincides with the hub -> bind the port directly there (a
            # single-mount inner auto-placed onto the body centre lands here);
            # a separate node would make a zero-length spoke the solver rejects.
            terminals.append(PortTerminal(sid, hub.name, px, py))
            continue
        snode = NonlinearNode(name=namespace(instance_id, sid), x_mm=px, y_mm=py,
                              role="connector", fixed=False)
        elements.append(CorotationalBeamElement(
            name=namespace(instance_id, f"spoke_{sid}"),
            node_a=hub.name, node_b=snode.name,
            E_mpa=_E_MPA_RIGID, area_mm2=A, inertia_mm4=I,
            length_mm=max(math.hypot(px - hx, py - hy), 0.01),
            family="rigid_stub", blade_count=1))
        nodes.append(snode)
        terminals.append(PortTerminal(sid, snode.name, px, py))
    return NonlinearModelFragment(
        instance_id=instance_id, nodes=tuple(nodes), elements=tuple(elements),
        port_terminals=tuple(terminals), motion_transforms=(), notes=())


# ---------------------------------------------------------------------------
# Region body polygon model
# ---------------------------------------------------------------------------

def _region_body(params):
    w = float(params.get("width_mm", 30.0)); h = float(params.get("height_mm", 20.0))
    return [(-w/2, -h/2), (w/2, -h/2), (w/2, h/2), (-w/2, h/2), (-w/2, -h/2)]


# ---------------------------------------------------------------------------
# Register models
# ---------------------------------------------------------------------------

register_model("rigid_island.port.n", _port_n_pos)
register_model("rigid_island.port.e", _port_e_pos)
register_model("rigid_island.port.s", _port_s_pos)
register_model("rigid_island.port.w", _port_w_pos)
register_model("rigid_island.geometry", _geometry)
register_model("rigid_island.kinematic", _kinematic)
register_model("rigid_island.analysis", _analysis)
register_model("rigid_island.audit", _audit)
register_model("rigid_island.region.body", _region_body)


# ---------------------------------------------------------------------------
# Catalog entry
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="rigid_island",
    display_name="Rigid island (4-port rectangle)",
    family="rigid_island",
    validation_tier="geometric",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Rigid rectangular body with 4 attachment ports (N/E/S/W midpoints). "
        "Geometric audit only — stress transfer and whole-composition kinematic "
        "compounding assumed; will be validated in whole-composition FE (V1 beta)."
    ),
    schematic_svg_path="builder/schematics/rigid_island.svg",
    parameters=(
        ParameterSpec(
            name="width_mm",
            label="Width",
            units="mm",
            default=30.0,
            min=5.0,
            max=200.0,
            validated_band=(10.0, 100.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="height_mm",
            label="Height",
            units="mm",
            default=20.0,
            min=5.0,
            max=200.0,
            validated_band=(10.0, 100.0),
            seed_ticks=(),
        ),
    ),
    ports=(
        PortSpec(
            id="port_n",
            role="output",
            dof_axis_local="ty",
            allowed_connection_roles=("output", "input", "mount"),
            local_position_model="rigid_island.port.n",
            groundable=True,
            display_name="top edge",
        ),
        PortSpec(
            id="port_e",
            role="output",
            dof_axis_local="tx",
            allowed_connection_roles=("output", "input", "mount"),
            local_position_model="rigid_island.port.e",
            groundable=True,
            display_name="right edge",
        ),
        PortSpec(
            id="port_s",
            role="output",
            dof_axis_local="ty",
            allowed_connection_roles=("output", "input", "mount"),
            local_position_model="rigid_island.port.s",
            groundable=True,
            display_name="bottom edge",
        ),
        PortSpec(
            id="port_w",
            role="output",
            dof_axis_local="tx",
            allowed_connection_roles=("output", "input", "mount"),
            local_position_model="rigid_island.port.w",
            groundable=True,
            display_name="left edge",
        ),
    ),
    attachable_regions=(
        AttachableRegionSpec(
            id="body", display_name="Body",
            region_geometry_model="rigid_island.region.body",
            rigid_body_ref="hub", connects_to_ports=("port_n", "port_e", "port_s", "port_w"),
        ),
    ),
    geometry_model="rigid_island.geometry",
    analysis_model="rigid_island.analysis",
    kinematic_model="rigid_island.kinematic",
    audit_model="rigid_island.audit",
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.40},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.40, 0.50, 0.60, 0.80, 1.00],
            "min_in_plane_blade_width_mm": 1.0,
        },
    ),
    process_compat=("wire_edm", "fdm_extrude", "spring_steel"),
    is_connector=True,
    v1_export_blocked_reason=None,
)

register_module(_ENTRY)
