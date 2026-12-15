"""Primitive: cross_spring_pivot — a monolithic crossed-leaf revolute joint.

A cross-spring pivot is two thin leaf-springs that cross near a common point;
the crossing point is the (approximate) instantaneous centre of rotation. The
canonical small-angle revolute of the compliant-mechanism literature (Howell,
*Handbook of Compliant Mechanisms*, ch. 3).

NEGATIVE-SPACE / SLOT-CUT AUTHORING (Arc CS, 2026-06-17)
-------------------------------------------------------
The crossing leaves OVERLAP at the centre — that crossing is *intended fused
material*, not an accidental primitive overlap. The Gen3 builder's
union-of-disjoint-primitives model cannot express that with two blade modules
(the gate flags the overlap / the slot-plate fuses). So we author the shape as
ONE solid plate minus a set of slot voids: the material is everything the slots
don't carve out. ``geometry_model`` returns ``{"outline":[plate_ring],
"holes":[void rings]}``; ``composition_outline`` unions outlines then SUBTRACTS
holes (export.py), giving ONE shapely Polygon with interior rings = the slots.

Because ``render_members`` emits ONE member per ModuleInstance, the gate's
per-member crossing/overlap checks (which iterate distinct members) can't fire
on the internal crossing — it is invisible to them. A single cross_spring_pivot
primitive = one member = one connected solid the realized-FEA mesher meshes
natively (exterior + interior holes).

LOCAL frame: origin at the crossing centre (0, 0), +x right, +y up.
  - A square plate of side ``plate_span_mm`` centred at the origin.
  - Two crossed leaf strips of width ``blade_width_mm`` along directions
    ``90 ± crossing_angle_deg`` (measured from +x; the symmetric X-cross is at
    crossing_angle_deg = 45 → leaves at +45° and +135°).
  - Two rigid mount pads: the bottom band (ground side) and the top band (body
    / output side). The leaves bridge the two pads through the crossing.
  - The leftover voids (plate minus leaves minus pads) are emitted as ``holes``.

Ports:
  port_ground — bottom pad centre, role "mount", groundable.
  port_body   — top pad centre, role "output", rotates about the crossing.

Parameters:
  crossing_angle_deg        default 45.0  [15, 75]  half-angle of each leaf from vertical
  blade_width_mm            default 0.5   [0.2, 3.0] in-plane leaf thickness
  plate_span_mm             default 24.0  [10, 80]   square plate side
  slot_width_mm             default 1.5   [0.5, 8.0]  (informational; voids derive from geometry)
  out_of_plane_thickness_mm default 3.0   [0.5, 20]  sheet-stock thickness

TIER: research / surrogate. The geometry + realized-FEA rotary response are
FE-smoke-verified (docs/experiments/2026-06-17-arcCS-slotcut-crossspring.md +
artifact 2026-06-17-cross-spring-pivot.json); the analysis_model leaf fragment
is a co-rotational beam approximation for the matched-stress comparison, not a
refined whole-part validation.
"""
from __future__ import annotations

import math
from typing import Any

from shapely.affinity import rotate as _shp_rotate
from shapely.affinity import translate as _shp_translate
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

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
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.builder.materials import material_E_mpa

_RIGID_STIFFNESS_RATIO = 1000.0
STRESS_CEILING_MPA = 1500.0

#: Fraction of the half-span the rigid mount pads occupy (top + bottom bands).
_PAD_FRAC = 0.22


# ---------------------------------------------------------------------------
# Parameter helpers
# ---------------------------------------------------------------------------

def _p(params: dict[str, Any]) -> dict[str, float]:
    return {
        "crossing_angle_deg": float(params.get("crossing_angle_deg", 45.0)),
        "blade_width_mm": float(params.get("blade_width_mm", 0.5)),
        "plate_span_mm": float(params.get("plate_span_mm", 24.0)),
        "slot_width_mm": float(params.get("slot_width_mm", 1.5)),
        "oop": float(params.get("out_of_plane_thickness_mm", 3.0)),
    }


def _half_span(params: dict[str, Any]) -> float:
    return _p(params)["plate_span_mm"] / 2.0


def _pad_y(params: dict[str, Any]) -> float:
    """Local y of the pad band CENTRES (±). Ground pad at −pad_y, body at +pad_y."""
    hs = _half_span(params)
    return hs * (1.0 - _PAD_FRAC)


# ---------------------------------------------------------------------------
# Port local-position models
# ---------------------------------------------------------------------------

def _port_ground_pos(params: dict[str, Any]) -> tuple[float, float]:
    # On the plate's BOTTOM EDGE (the ground-pad band reaches the edge), so a
    # mount anchor placed here coincides with the plate boundary and the
    # slot-plate frame's keep-pad ties the ground pad to the frame.
    return (0.0, -_half_span(params))


def _port_body_pos(params: dict[str, Any]) -> tuple[float, float]:
    # On the plate's TOP EDGE (the body-pad band reaches the edge).
    return (0.0, _half_span(params))


# ---------------------------------------------------------------------------
# Geometry model (negative-space slot-cut authoring)
# ---------------------------------------------------------------------------

def _leaf_strip(angle_from_x_deg: float, w: float, length: float) -> Polygon:
    """A blade strip of width w, length `length`, centred at the origin, whose
    AXIS makes angle_from_x_deg with +x."""
    half_l = length / 2.0
    body = Polygon([
        (-half_l, -w / 2.0),
        (half_l, -w / 2.0),
        (half_l, w / 2.0),
        (-half_l, w / 2.0),
    ])
    return _shp_rotate(body, angle_from_x_deg, origin=(0, 0), use_radians=False)


def _local_solid(params: dict[str, Any]) -> Polygon:
    """The KEPT material as a single shapely polygon in LOCAL coords (before the
    world transform): square plate intersect (two crossed leaves ∪ two mount
    pads). This is exactly plate − (the slot voids); we compute the kept solid
    so we can both (a) emit the void rings as holes and (b) confirm connectivity.
    """
    pp = _p(params)
    hs = pp["plate_span_mm"] / 2.0
    w = pp["blade_width_mm"]
    ang = pp["crossing_angle_deg"]
    plate = Polygon([(-hs, -hs), (hs, -hs), (hs, hs), (-hs, hs)])

    # Leaf axis directions: 90 ± crossing_angle_deg measured from +x.
    diag = 2.0 * math.hypot(hs, hs)  # long enough to span corner-to-corner
    leaf_a = _leaf_strip(90.0 - ang, w, diag)
    leaf_b = _leaf_strip(90.0 + ang, w, diag)

    pad_y = _pad_y(params)
    pad_h = hs - pad_y + w  # pad band reaches from |y|=pad_y-... up to the edge
    pad_top = Polygon([(-hs, pad_y - w), (hs, pad_y - w), (hs, hs), (-hs, hs)])
    pad_bot = Polygon([(-hs, -hs), (hs, -hs), (hs, -(pad_y - w)), (-hs, -(pad_y - w))])
    _ = pad_h

    kept = unary_union([leaf_a, leaf_b, pad_top, pad_bot]).intersection(plate)
    return kept


def _geometry(
    params: dict[str, Any],
    world_x_mm: float,
    world_y_mm: float,
    rotation_deg: float = 0.0,
) -> dict[str, list]:
    """Return {"outline":[plate ring], "holes":[void rings]} in WORLD coords.

    The plate is the positive outline; the slot voids (plate − kept solid) are
    emitted as hole rings. ``composition_outline`` subtracts them, recovering the
    kept solid as one Polygon with interior rings.
    """
    pp = _p(params)
    hs = pp["plate_span_mm"] / 2.0
    plate = Polygon([(-hs, -hs), (hs, -hs), (hs, hs), (-hs, hs)])
    kept = _local_solid(params)
    voids = plate.difference(kept)

    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def to_world_ring(coords) -> list[tuple[float, float]]:
        out = []
        for (x, y) in coords:
            out.append((world_x_mm + c * x - s * y, world_y_mm + s * x + c * y))
        return out

    plate_ring = to_world_ring(list(plate.exterior.coords))

    hole_rings: list[list[tuple[float, float]]] = []
    void_geoms = list(getattr(voids, "geoms", [voids]))
    for g in void_geoms:
        if not isinstance(g, Polygon) or g.is_empty or g.area < 1e-9:
            continue
        hole_rings.append(to_world_ring(list(g.exterior.coords)))

    return {"outline": [plate_ring], "holes": hole_rings}


# ---------------------------------------------------------------------------
# Crossing-neck diagnostic (the make-or-break geometric quantity)
# ---------------------------------------------------------------------------

def _kinematic(input_value_mm: float, params: dict[str, Any]) -> dict[str, Any]:
    """PRBM preview stub: rotation about the crossing. The realized-FEA
    verify_rotary is the source of truth; this is a cheap canvas preview only."""
    pad_y = _pad_y(params)
    dphi = float(input_value_mm) / max(pad_y, 1e-6)
    return {
        "output_displacement_mm": float(input_value_mm),
        "parasitic_x_mm": 0.0,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": dphi,
        "deformed_outline_local": _geometry(params, 0.0, 0.0, 0.0)["outline"],
    }


def crossing_neck_mm(params: dict[str, Any]) -> float:
    """Width of the solid material at the crossing, perpendicular to a leaf.

    Two leaves of width w crossing at half-angle α (from vertical) overlap in a
    rhombus; the narrowest solid web between adjacent slot voids, measured along
    the bisector, is w / sin(2α') where the relevant separation is governed by
    the crossing geometry. We report the conservative min cross-section: the
    leaf width itself (each leaf is a continuous w-thick strip through the
    crossing, so the part is never thinner than w there).
    """
    return _p(params)["blade_width_mm"]


# ---------------------------------------------------------------------------
# Analysis model: two leaf blades + a hub (for the beam audit / matched-stress)
# ---------------------------------------------------------------------------

def _analysis(
    params: dict[str, Any],
    world_x_mm: float = 0.0,
    world_y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    instance_id: str = "cross_spring_pivot",
    extra_snap_points=(),
) -> NonlinearModelFragment:
    """Two co-rotational leaf blades sharing a central crossing hub, bridging a
    ground pad node and a body pad node.

    Each leaf runs from the ground pad, through the crossing hub, to the body
    pad. The two leaves are modelled as 2*n_seg blade elements each (ground→hub,
    hub→body). The ground and body pad reference nodes are the ports.
    """
    E = material_E_mpa(params.get("material", "spring_steel"))
    pp = _p(params)
    hs = pp["plate_span_mm"] / 2.0
    w = pp["blade_width_mm"]
    oop = pp["oop"]
    ang = pp["crossing_angle_deg"]
    n_seg = int(params.get("n_seg", 4))
    if n_seg < 1:
        n_seg = 1

    blade_A = w * oop
    blade_I = oop * (w ** 3) / 12.0
    rigid_A = blade_A * _RIGID_STIFFNESS_RATIO
    rigid_I = blade_I * _RIGID_STIFFNESS_RATIO

    # Port pad reference nodes sit on the plate EDGE (matching _port_*_pos), so
    # the fragment terminals coincide with the declared port world positions.
    pad_y = hs

    theta_r = math.radians(rotation_deg)
    cR, sR = math.cos(theta_r), math.sin(theta_r)

    def tw(x: float, y: float) -> tuple[float, float]:
        return (world_x_mm + cR * x - sR * y, world_y_mm + sR * x + cR * y)

    nodes: list[NonlinearNode] = []
    elems: list[CorotationalBeamElement] = []

    # Central crossing hub.
    hx, hy = tw(0.0, 0.0)
    hub = NonlinearNode(name=namespace(instance_id, "hub"), x_mm=hx, y_mm=hy,
                        role="crossing", fixed=False)
    nodes.append(hub)

    # Ground + body pad reference nodes (the ports).
    gx, gy = tw(0.0, -pad_y)
    bx, by = tw(0.0, pad_y)
    g_node = NonlinearNode(name=namespace(instance_id, "ground"), x_mm=gx, y_mm=gy,
                           role="port_ground", fixed=False)
    b_node = NonlinearNode(name=namespace(instance_id, "body"), x_mm=bx, y_mm=by,
                           role="port_body", fixed=False)
    nodes.append(g_node)
    nodes.append(b_node)

    # Each leaf: a straight strip along its axis (90±ang from +x). The leaf
    # endpoints on the plate edge; we represent ground-side and body-side halves
    # so the pads connect through the crossing.
    def leaf_endpoints(axis_deg: float):
        a = math.radians(axis_deg)
        ux, uy = math.cos(a), math.sin(a)
        # extend to the plate edge along ±axis
        t = hs
        return ((-t * ux, -t * uy), (t * ux, t * uy))

    leaf_idx = 0
    for axis_deg in (90.0 - ang, 90.0 + ang):
        (p0, p1) = leaf_endpoints(axis_deg)
        # Order so p_lo has lower y (ground side).
        if p0[1] > p1[1]:
            p0, p1 = p1, p0
        leaf_idx += 1

        def build_half(p_end, tag):
            # crossing hub -> p_end, n_seg blade elements
            prev = hub.name
            seg_nodes = []
            for i in range(1, n_seg + 1):
                fx = i / n_seg
                lx = p_end[0] * fx
                ly = p_end[1] * fx
                wx, wy = tw(lx, ly)
                role = "leaf_tip" if i == n_seg else "leaf_interior"
                nn = NonlinearNode(
                    name=namespace(instance_id, f"l{leaf_idx}{tag}{i}"),
                    x_mm=wx, y_mm=wy, role=role, fixed=False)
                nodes.append(nn)
                seg_nodes.append(nn)
            chain = [hub] + seg_nodes
            for i in range(len(chain) - 1):
                seg_len = math.hypot(chain[i + 1].x_mm - chain[i].x_mm,
                                     chain[i + 1].y_mm - chain[i].y_mm)
                elems.append(CorotationalBeamElement(
                    name=namespace(instance_id, f"e{leaf_idx}{tag}{i}"),
                    node_a=chain[i].name, node_b=chain[i + 1].name,
                    E_mpa=E, area_mm2=blade_A, inertia_mm4=blade_I,
                    length_mm=max(seg_len, 1e-3), family="blade", blade_count=1))
            return seg_nodes[-1]

        lo_tip = build_half(p0, "lo")
        hi_tip = build_half(p1, "hi")

        # Rigid stubs tie the leaf tips into the ground / body pad nodes.
        for tip, pad in ((lo_tip, g_node), (hi_tip, b_node)):
            seg_len = math.hypot(pad.x_mm - tip.x_mm, pad.y_mm - tip.y_mm)
            elems.append(CorotationalBeamElement(
                name=namespace(instance_id, f"tie{leaf_idx}_{pad.role}"),
                node_a=tip.name, node_b=pad.name,
                E_mpa=E, area_mm2=rigid_A, inertia_mm4=rigid_I,
                length_mm=max(seg_len, 1e-3), family="rigid_stub", blade_count=1))

    terminals = (
        PortTerminal("port_ground", g_node.name, gx, gy),
        PortTerminal("port_body", b_node.name, bx, by),
    )
    return NonlinearModelFragment(
        instance_id=instance_id,
        nodes=tuple(nodes),
        elements=tuple(elems),
        port_terminals=terminals,
        motion_transforms=(),
        notes=(),
    )


# ---------------------------------------------------------------------------
# Audit: isolation finite-stroke (clamp ground, drive moment on body)
# ---------------------------------------------------------------------------

def _audit(
    params: dict[str, Any],
    *,
    target_output_stroke_mm: float | None = None,
) -> dict[str, Any]:
    """Finite-stroke isolation audit: clamp port_ground, unit moment on port_body
    rz, measure achieved rotation + in-plane bending stress.

    target_output_stroke_mm is a rotation in RADIANS (the verify_finite_stroke
    "stroke_mm" field is the established API quirk; for rz DOFs it is rad).
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    if target_output_stroke_mm is None:
        target_output_stroke_mm = 0.03

    try:
        frag = _analysis(params, instance_id="cross_spring_pivot_audit")
        term = {t.port_id: t.node_name for t in frag.port_terminals}
        g = term["port_ground"]
        b = term["port_body"]
        model = NonlinearModel(
            nodes=frag.nodes, elements=frag.elements,
            input_port=b, output_port=b,
            motion_transforms=(), witness_motion_transforms=(),
            mode="parametric", model_warnings=())
        fixed_dofs = [(g, 0), (g, 1), (g, 2)]
        base_loads = {b: (0.0, 0.0, 1.0)}
        result = verify_finite_stroke(
            model, input_dof=(b, 2), output_dof=(b, 2),
            target_output_stroke_mm=float(target_output_stroke_mm),
            base_loads=base_loads, fixed_dofs=fixed_dofs)
    except Exception as e:
        return {
            "available": True, "tier": "live FE (V1)", "ok": False,
            "converged": False, "error": f"{type(e).__name__}: {e}",
            "params_used": dict(params),
        }

    return {
        "available": True,
        "tier": "live FE (V1)",
        "ok": bool(result.converged) and result.bending_stress_proxy_in_plane_mpa < STRESS_CEILING_MPA,
        "converged": bool(result.converged),
        "n_seg": int(params.get("n_seg", 4)),
        "target_output_stroke_mm": float(target_output_stroke_mm),
        "actual_output_stroke_mm": float(result.final_output_stroke_mm),
        "max_abs_element_rotation_rad": float(result.max_abs_element_rotation_rad),
        "bending_stress_proxy_in_plane_mpa": float(result.bending_stress_proxy_in_plane_mpa),
        "stress_proxy_mpa": float(result.stress_proxy_mpa),
        "failure_reason": result.failure_reason,
        "note": (
            "Cross-spring isolation audit: port_ground clamped 3 DOFs, unit moment "
            "on port_body rz; gate = converged + bending < STRESS_CEILING_MPA."
        ),
    }


# ---------------------------------------------------------------------------
# Region polygons (UI hit-testing)
# ---------------------------------------------------------------------------

def _region_ground_pad(params):
    hs = _half_span(params)
    pad_y = _pad_y(params)
    w = _p(params)["blade_width_mm"]
    return [(-hs, -hs), (hs, -hs), (hs, -(pad_y - w)), (-hs, -(pad_y - w)), (-hs, -hs)]


def _region_body_pad(params):
    hs = _half_span(params)
    pad_y = _pad_y(params)
    w = _p(params)["blade_width_mm"]
    return [(-hs, pad_y - w), (hs, pad_y - w), (hs, hs), (-hs, hs), (-hs, pad_y - w)]


# ---------------------------------------------------------------------------
# Register models
# ---------------------------------------------------------------------------

register_model("cross_spring_pivot.port.port_ground", _port_ground_pos)
register_model("cross_spring_pivot.port.port_body", _port_body_pos)
register_model("cross_spring_pivot.geometry", _geometry)
register_model("cross_spring_pivot.kinematic", _kinematic)
register_model("cross_spring_pivot.analysis", _analysis)
register_model("cross_spring_pivot.audit", _audit)
register_model("cross_spring_pivot.region.ground_pad", _region_ground_pad)
register_model("cross_spring_pivot.region.body_pad", _region_body_pad)


# ---------------------------------------------------------------------------
# Catalog entry
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="cross_spring_pivot",
    display_name="Cross-spring pivot (monolithic crossed-leaf revolute)",
    family="cross_spring_pivot",
    validation_tier="research",
    manufacturing_tier="caveated",
    caveat_class="blocking_until_process_audit_clears",
    caveat_message=(
        "Slot-cut crossed-leaf revolute (negative-space authoring). FE-smoke "
        "verified: gate-passing single solid + clean realized rotation about the "
        "crossing. Crossing-neck / slot widths must clear the process floor — "
        "verify gate-pass before trusting any rotation number."
    ),
    evidence_summary=(
        "Monolithic cross-spring revolute authored as one solid plate minus slot "
        "voids (the crossing is intended fused material). Two crossed leaf-springs "
        "rotate a body pad about the crossing centre. Larger angular range than a "
        "notch hinge at equal bending stress (Arc CS, 2026-06-17)."
    ),
    schematic_svg_path=None,
    parameters=(
        ParameterSpec(
            name="crossing_angle_deg", label="Crossing half-angle", units="deg",
            default=45.0, min=15.0, max=75.0, validated_band=(30.0, 60.0),
            seed_ticks=(45.0,),
        ),
        ParameterSpec(
            name="blade_width_mm", label="Leaf thickness", units="mm",
            default=0.5, min=0.2, max=3.0, validated_band=(0.3, 1.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="plate_span_mm", label="Plate span", units="mm",
            default=24.0, min=10.0, max=80.0, validated_band=(16.0, 48.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="slot_width_mm", label="Slot width", units="mm",
            default=1.5, min=0.5, max=8.0, validated_band=(0.8, 4.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="out_of_plane_thickness_mm", label="Plate thickness", units="mm",
            default=3.0, min=0.5, max=20.0, validated_band=(1.0, 10.0),
            seed_ticks=(),
        ),
    ),
    ports=(
        PortSpec(
            id="port_ground", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("output", "mount"),
            local_position_model="cross_spring_pivot.port.port_ground",
            groundable=True, display_name="ground pad (bottom)",
        ),
        PortSpec(
            id="port_body", role="output", dof_axis_local="rz",
            allowed_connection_roles=("input", "mount"),
            local_position_model="cross_spring_pivot.port.port_body",
            sign_convention="+", display_name="body pad (top, rotates)",
        ),
    ),
    geometry_model="cross_spring_pivot.geometry",
    analysis_model="cross_spring_pivot.analysis",
    kinematic_model="cross_spring_pivot.kinematic",
    audit_model="cross_spring_pivot.audit",
    attachable_regions=(
        AttachableRegionSpec(
            id="ground_pad", display_name="Ground pad",
            region_geometry_model="cross_spring_pivot.region.ground_pad",
            rigid_body_ref="ground", connects_to_ports=("port_ground",),
            role_hint="generic",
        ),
        AttachableRegionSpec(
            id="body_pad", display_name="Body pad",
            region_geometry_model="cross_spring_pivot.region.body_pad",
            rigid_body_ref="body", connects_to_ports=("port_body",),
            role_hint="generic",
        ),
    ),
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.20},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.30, 0.40, 0.50, 0.60, 0.80, 1.00],
            "min_in_plane_blade_width_mm": 0.20,
        },
    ),
    process_compat=("wire_edm", "fdm_extrude", "spring_steel"),
    is_connector=False,
    v1_export_blocked_reason=None,
)

register_module(_ENTRY)
