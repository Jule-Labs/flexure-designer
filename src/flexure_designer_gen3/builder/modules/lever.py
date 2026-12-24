"""Primitive: lever — a compliant flexural-pivot lever.

LOCAL frame: hinge root at (0, 0).
  - Hinge: short compliant blade running +y from (0, 0) to P=(0, hinge_length_mm).
  - Input arm: rigid stub from P to (-input_arm_mm, hinge_length_mm).
  - Output arm: rigid stub from P to (+output_arm_mm, hinge_length_mm).

Kinematics: the hinge acts as a flexural pivot. When the input tip is pushed
+y, the lever rotates about P and the output tip moves −y (inversion). The
mechanical advantage is output_arm_mm / input_arm_mm.

The fragment declares a motion_transform with sign="opposite" so that
verify_finite_stroke computes sign_ok=True for an inverting output.

Ports:
  base   — hinge root (0, 0), role "mount", clamp to ground.
  input  — input-arm tip (−input_arm_mm, hinge_length_mm), drive end.
  output — output-arm tip (+output_arm_mm, hinge_length_mm), readout end.

Parameters:
  input_arm_mm              default 8.0  [3.0, 120.0] validated  # Q-GCS-6(b) 2026-06-11 — reducer regime; evidence = coupled-fidelity single-stage 100:1 (audit-valid, -100.09, 10.5 MPa) + p7 capstone winner (lever 100:1 -> compound_parallelogram, -99.970, 5.4 MPa, EDM survival 1.0)
  output_arm_mm             default 24.0 [1.0, 60.0] validated  # Q-GCS-6(b) 2026-06-11 — reducer regime; evidence = coupled-fidelity single-stage 100:1 (audit-valid, -100.09, 10.5 MPa) + p7 capstone winner (lever 100:1 -> compound_parallelogram, -99.970, 5.4 MPa, EDM survival 1.0)
  hinge_length_mm           default 4.0  [4, 20] validated
  hinge_thickness_mm        default 0.5  [0.4, 1.5] validated
  out_of_plane_thickness_mm default 3.0  [1, 8] validated
  n_seg                     default 8    [5, 32] validated (hinge FE segments)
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
from flexure_designer_gen3.builder.modules._stress import strength_verdict

# ---------------------------------------------------------------------------
# Geometry constants.
# ---------------------------------------------------------------------------

_RIGID_STIFFNESS_RATIO = 1000.0
_ARM_WIDTH_MM = 4.0         # in-plane width of the rigid arms


# ---------------------------------------------------------------------------
# Port local-position models (module-local coords)
# ---------------------------------------------------------------------------

def _port_base_pos(params: dict[str, float]) -> tuple[float, float]:
    """Hinge root — local origin."""
    return (0.0, 0.0)


def _port_input_pos(
    params: dict[str, float],
    mirror_x: bool = False,
) -> tuple[float, float]:
    """Input-arm tip — left side of the pivot (non-mirrored); right when mirror_x=True.

    When mirror_x=True the local x is negated (matching what _analysis does with
    mx=-1), so the input port moves from (−a, h) to (+a, h).
    """
    a = float(params.get("input_arm_mm", 8.0))
    h = float(params.get("hinge_length_mm", 4.0))
    mx = -1.0 if mirror_x else 1.0
    return (mx * -a, h)


def _port_output_pos(
    params: dict[str, float],
    mirror_x: bool = False,
) -> tuple[float, float]:
    """Output-arm tip — right side of the pivot (non-mirrored); left when mirror_x=True.

    When mirror_x=True the local x is negated (matching what _analysis does with
    mx=-1), so the output port moves from (+b, h) to (−b, h).
    """
    b = float(params.get("output_arm_mm", 24.0))
    h = float(params.get("hinge_length_mm", 4.0))
    mx = -1.0 if mirror_x else 1.0
    return (mx * b, h)


# ---------------------------------------------------------------------------
# Geometry model (outline polygons for canvas rendering)
# ---------------------------------------------------------------------------

def _geometry(
    params: dict[str, Any],
    world_x_mm: float,
    world_y_mm: float,
    rotation_deg: float = 0.0,
    mirror_x: bool = False,
) -> dict[str, list]:
    """Return rest-state outline polygons for the lever.

    Three rectangles:
    1. Hinge: vertical strip from (0, 0) to (hinge_thickness, hinge_length).
       Centred on x=0, thickness thin.
    2. Input arm: horizontal strip from (-input_arm_mm, hinge_length) to
       (0, hinge_length ± arm_half_width).
    3. Output arm: horizontal strip from (0, hinge_length) to
       (+output_arm_mm, hinge_length ± arm_half_width).

    When mirror_x=True, all local x coordinates are negated before the world
    transform (true x-reflection in local frame): input arm swaps to +x side,
    output arm swaps to -x side, hinge stays centred on x=0.

    All rotated by rotation_deg around the local origin (0,0) then shifted
    to (world_x_mm, world_y_mm).
    """
    a = float(params.get("input_arm_mm", 8.0))
    b = float(params.get("output_arm_mm", 24.0))
    h = float(params.get("hinge_length_mm", 4.0))
    t = float(params.get("hinge_thickness_mm", 0.5))
    aw = _ARM_WIDTH_MM
    half_t = t / 2.0
    half_aw = aw / 2.0

    mx = -1.0 if mirror_x else 1.0  # x-reflection factor

    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def _to_world(pts):
        return [
            (world_x_mm + c * (mx * x) - s * y, world_y_mm + s * (mx * x) + c * y)
            for (x, y) in pts
        ]

    # Hinge strip (vertical) — symmetric in x; x-coords negate cleanly
    hinge_local = [
        (-half_t, 0.0),
        (half_t, 0.0),
        (half_t, h),
        (-half_t, h),
        (-half_t, 0.0),
    ]
    # Input arm (horizontal, normally to the left; right when mirrored)
    input_arm_local = [
        (-a, h - half_aw),
        (0.0, h - half_aw),
        (0.0, h + half_aw),
        (-a, h + half_aw),
        (-a, h - half_aw),
    ]
    # Output arm (horizontal, normally to the right; left when mirrored)
    output_arm_local = [
        (0.0, h - half_aw),
        (b, h - half_aw),
        (b, h + half_aw),
        (0.0, h + half_aw),
        (0.0, h - half_aw),
    ]

    return {
        "outline": [
            _to_world(hinge_local),
            _to_world(input_arm_local),
            _to_world(output_arm_local),
        ],
        "holes": [],
    }


# ---------------------------------------------------------------------------
# Kinematic model (PRBM preview)
# ---------------------------------------------------------------------------

def _kinematic(
    input_value_mm: float,
    params: dict[str, Any],
    mirror_x: bool = False,
) -> dict[str, Any]:
    """PRBM: lever inverts and amplifies by b/a.

    output_displacement_mm = −(b/a) × input_value_mm.
    Parasitic motions (x, y, tip rotation) approximated as zero for preview.

    When mirror_x=True, the deformed outline is reflected (local x → -x)
    but the kinematic output_displacement_mm is unchanged: a mirrored lever
    still inverts (input +y → output −y) with the same magnitude.
    """
    a = float(params.get("input_arm_mm", 8.0))
    b = float(params.get("output_arm_mm", 24.0))
    if a <= 0:
        a = 1e-9
    out = -(b / a) * float(input_value_mm)

    # Deformed outline (PRBM preview): the rigid arms rotate about the hinge top
    # (0, h) by φ = −input_value / a, so the input-arm tip moves by input_value and
    # the output-arm tip by −(b/a)·input_value (consistent with `out`). The hinge
    # strip is the pivot and stays put. (Previously this returned the rest outline,
    # so the lever never appeared to move in the preview — invisible for a reducer
    # whose whole picture is the long input arm. The full FE audit remains the
    # source of truth for the real elastic shape and stress.)
    a_val = float(params.get("input_arm_mm", 8.0))
    b_val = float(params.get("output_arm_mm", 24.0))
    h = float(params.get("hinge_length_mm", 4.0))
    t = float(params.get("hinge_thickness_mm", 0.5))
    half_aw = _ARM_WIDTH_MM / 2.0
    half_t = t / 2.0
    mx = -1.0 if mirror_x else 1.0  # x-reflection factor for local frame

    # For mirrored lever, φ sign is the same: rotation about hinge top still
    # determined by the (mirrored) input-arm being pushed ±y. The rotation
    # angle is the same because the arm length is unchanged.
    phi = -(float(input_value_mm) / a_val) if a_val > 0 else 0.0
    cphi, sphi = math.cos(phi), math.sin(phi)

    def _rot_hinge_top(pts):
        # Rotate local points about the hinge top (0, h) by phi.
        # Apply x-reflection AFTER rotation so both transforms compose correctly.
        res = []
        for (x, y) in pts:
            dx, dy = x, y - h
            rx = cphi * dx - sphi * dy
            ry = h + sphi * dx + cphi * dy
            res.append((mx * rx, ry))
        return res

    hinge_local = [
        (-half_t, 0.0), (half_t, 0.0), (half_t, h), (-half_t, h), (-half_t, 0.0),
    ]
    input_arm_local = [
        (-a_val, h - half_aw), (0.0, h - half_aw),
        (0.0, h + half_aw), (-a_val, h + half_aw), (-a_val, h - half_aw),
    ]
    output_arm_local = [
        (0.0, h - half_aw), (b_val, h - half_aw),
        (b_val, h + half_aw), (0.0, h + half_aw), (0.0, h - half_aw),
    ]
    return {
        "output_displacement_mm": out,
        "parasitic_x_mm": 0.0,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "deformed_outline_local": [
            [(mx * x, y) for (x, y) in hinge_local],
            _rot_hinge_top(input_arm_local),
            _rot_hinge_top(output_arm_local),
        ],
    }


# ---------------------------------------------------------------------------
# Analysis model: produces NonlinearModelFragment
# ---------------------------------------------------------------------------

def _analysis(
    params: dict[str, Any],
    world_x_mm: float = 0.0,
    world_y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    instance_id: str = "lever",
    extra_snap_points=(),
    mirror_x: bool = False,
) -> NonlinearModelFragment:
    """Build solver-ready NonlinearModelFragment for the lever.

    Hinge: n_seg compliant 'blade' CorotationalBeamElements along +y.
    Input arm: one rigid_stub from pivot to input tip.
    Output arm: one rigid_stub from pivot to output tip.

    Returns a fragment with the motion_transform declaring sign="opposite"
    (input_tip → output_tip, y dof, inverted).

    When mirror_x=True, all local x coordinates are negated before the world
    transform (true x-reflection in the local frame): the input arm moves to
    the +x side and the output arm moves to the -x side. The motion_transform
    sign is unchanged (the lever still inverts: input +y → output −y).
    """
    E = material_E_mpa(params.get("material", "spring_steel"))
    a = float(params.get("input_arm_mm", 8.0))
    b = float(params.get("output_arm_mm", 24.0))
    h = float(params.get("hinge_length_mm", 4.0))
    t = float(params.get("hinge_thickness_mm", 0.5))
    out_of_plane = float(params.get("out_of_plane_thickness_mm", 3.0))
    n_seg = int(params.get("n_seg", 8))
    if n_seg < 5:
        n_seg = 5

    # Hinge blade section
    hinge_A = t * out_of_plane
    hinge_I = out_of_plane * (t ** 3) / 12.0
    hinge_seg_len = h / n_seg

    # Rigid arm section: _ARM_WIDTH_MM × out_of_plane × stiffness-ratio
    arm_A = _ARM_WIDTH_MM * out_of_plane * _RIGID_STIFFNESS_RATIO
    arm_I = (out_of_plane * (_ARM_WIDTH_MM ** 3) / 12.0) * _RIGID_STIFFNESS_RATIO

    # x-reflection factor: negates all local x coords when mirror_x=True.
    # This is a proper improper transform (det=-1 reflection about x=0 in local frame)
    # that cannot be reproduced by any rotation.
    mx = -1.0 if mirror_x else 1.0

    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def _to_world(lx: float, ly: float) -> tuple[float, float]:
        # Apply x-reflection first (local frame), then rotation + translation.
        rx = mx * lx
        return (world_x_mm + c * rx - s * ly, world_y_mm + s * rx + c * ly)

    # ----- Build hinge nodes (n_seg + 1, from root at y=0 to pivot at y=h) -----
    # Hinge runs along local +y (x=0); x-reflection does not change their positions.
    hinge_nodes: list[NonlinearNode] = []
    for i in range(n_seg + 1):
        ly = i * hinge_seg_len
        wx, wy = _to_world(0.0, ly)
        role = "fixed_end" if i == 0 else ("pivot" if i == n_seg else "hinge_interior")
        hinge_nodes.append(NonlinearNode(
            name=namespace(instance_id, f"h{i}"),
            x_mm=wx,
            y_mm=wy,
            role=role,
            fixed=False,
        ))

    # ----- Hinge beam elements -----
    hinge_elems: list[CorotationalBeamElement] = []
    for i in range(n_seg):
        hinge_elems.append(CorotationalBeamElement(
            name=namespace(instance_id, f"he{i}"),
            node_a=hinge_nodes[i].name,
            node_b=hinge_nodes[i + 1].name,
            E_mpa=E,
            area_mm2=hinge_A,
            inertia_mm4=hinge_I,
            length_mm=hinge_seg_len,
            family="blade",
            blade_count=1,
        ))

    pivot_node = hinge_nodes[-1]  # top of hinge

    # ----- Input-arm node -----
    # Non-mirrored: local (-a, h); mirrored: local (+a, h) due to mx=-1
    in_wx, in_wy = _to_world(-a, h)
    input_node = NonlinearNode(
        name=namespace(instance_id, "in_tip"),
        x_mm=in_wx,
        y_mm=in_wy,
        role="input_tip",
        fixed=False,
    )
    # Input-arm element (rigid stub): pivot → input_tip
    in_arm_len = a  # purely horizontal arm (local), length unchanged by reflection
    input_arm_elem = CorotationalBeamElement(
        name=namespace(instance_id, "in_arm"),
        node_a=pivot_node.name,
        node_b=input_node.name,
        E_mpa=E,
        area_mm2=arm_A,
        inertia_mm4=arm_I,
        length_mm=in_arm_len,
        family="rigid_stub",
        blade_count=1,
    )

    # ----- Output-arm node -----
    # Non-mirrored: local (+b, h); mirrored: local (-b, h) due to mx=-1
    out_wx, out_wy = _to_world(b, h)
    output_node = NonlinearNode(
        name=namespace(instance_id, "out_tip"),
        x_mm=out_wx,
        y_mm=out_wy,
        role="output_tip",
        fixed=False,
    )
    # Output-arm element (rigid stub): pivot → output_tip
    out_arm_len = b
    output_arm_elem = CorotationalBeamElement(
        name=namespace(instance_id, "out_arm"),
        node_a=pivot_node.name,
        node_b=output_node.name,
        E_mpa=E,
        area_mm2=arm_A,
        inertia_mm4=arm_I,
        length_mm=out_arm_len,
        family="rigid_stub",
        blade_count=1,
    )

    # ----- Port terminals -----
    hinge_root_wx, hinge_root_wy = _to_world(0.0, 0.0)
    terminals = (
        PortTerminal("base", hinge_nodes[0].name, hinge_root_wx, hinge_root_wy),
        PortTerminal("input", input_node.name, in_wx, in_wy),
        PortTerminal("output", output_node.name, out_wx, out_wy),
    )

    # ----- Motion transform: input_tip → output_tip, y DOF, inverts -----
    # FSR convention: ratio_input_to_output = in_stroke / out_stroke.
    # For a lever: out = −(b/a)×in  →  in/out = −a/b.
    # The x-reflection does NOT change the sign: the lever still inverts.
    # (Reflection swaps left/right, not up/down; the hinge still bends the
    # same way and the arms still rotate the same sense.)
    motion_transforms = (
        {
            "input_port": input_node.name,
            "input_dof": "y",
            "output_port": output_node.name,
            "output_dof": "y",
            "ratio_input_to_output": a / b,   # magnitude; sign tracked by "sign" field
            "sign": "opposite",
        },
    )

    pvx, pvy = _to_world(0.0, h)  # pivot world, for spoke length
    snap_nodes, snap_elems, snap_terms = [], [], []
    for sp in extra_snap_points:
        sid = str(sp["id"])
        # Apply the same x-reflection to snap point local coordinates
        sx, sy = _to_world(float(sp["local_x_mm"]), float(sp["local_y_mm"]))
        if math.hypot(sx - pvx, sy - pvy) < 1e-6:
            # snap coincides with the pivot -> bind directly there (no zero-length spoke)
            snap_terms.append(PortTerminal(sid, pivot_node.name, sx, sy))
            continue
        snode = NonlinearNode(name=namespace(instance_id, sid), x_mm=sx, y_mm=sy,
                              role="connector", fixed=False)
        snap_elems.append(CorotationalBeamElement(
            name=namespace(instance_id, f"spoke_{sid}"), node_a=pivot_node.name, node_b=snode.name,
            E_mpa=E, area_mm2=arm_A, inertia_mm4=arm_I,
            length_mm=max(math.hypot(sx - pvx, sy - pvy), 0.01), family="rigid_stub", blade_count=1))
        snap_nodes.append(snode)
        snap_terms.append(PortTerminal(sid, snode.name, sx, sy))

    all_nodes = tuple(hinge_nodes) + (input_node, output_node) + tuple(snap_nodes)
    all_elems = tuple(hinge_elems) + (input_arm_elem, output_arm_elem) + tuple(snap_elems)

    return NonlinearModelFragment(
        instance_id=instance_id,
        nodes=all_nodes,
        elements=all_elems,
        port_terminals=terminals + tuple(snap_terms),
        motion_transforms=motion_transforms,
        notes=(),
    )


# ---------------------------------------------------------------------------
# Audit model: isolated FE solve
# ---------------------------------------------------------------------------

def _audit(
    params: dict[str, Any],
    *,
    target_output_stroke_mm: float | None = None,
) -> dict[str, Any]:
    """Run a real finite-stroke audit for a single lever in isolation.

    BCs:
    - Base node (hinge root): clamp all 3 DOFs.
    - Load: unit y-force at the input-tip node.
    - Output: input-tip y displacement → output-tip y displacement.

    Returns metrics compatible with verify_finite_stroke.
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    if target_output_stroke_mm is None:
        target_output_stroke_mm = 0.05

    try:
        frag = _analysis(params, world_x_mm=0.0, world_y_mm=0.0, instance_id="lever_audit")

        # Locate port nodes.
        term_by_id = {t.port_id: t.node_name for t in frag.port_terminals}
        base_node = term_by_id["base"]
        input_tip = term_by_id["input"]
        output_tip = term_by_id["output"]

        # Pass the fragment's motion_transform through to the model so
        # finite_transform_sign_ok is computed against sign="opposite".
        model = NonlinearModel(
            nodes=frag.nodes,
            elements=frag.elements,
            input_port=input_tip,
            output_port=output_tip,
            motion_transforms=frag.motion_transforms,
            witness_motion_transforms=(),
            mode="parametric",
            model_warnings=(),
        )

        # BCs: clamp base completely.
        fixed_dofs = [
            (base_node, 0),
            (base_node, 1),
            (base_node, 2),
        ]
        # Load: unit y-force at the input tip.
        base_loads = {input_tip: (0.0, 1.0, 0.0)}

        result = verify_finite_stroke(
            model,
            input_dof=(input_tip, 1),
            output_dof=(output_tip, 1),
            target_output_stroke_mm=float(target_output_stroke_mm),
            base_loads=base_loads,
            fixed_dofs=fixed_dofs,
        )
    except Exception as e:
        return {
            "available": True,
            "tier": "live FE (V1)",
            "ok": False,
            "converged": False,
            "error": f"{type(e).__name__}: {e}",
            "params_used": dict(params),
        }

    return {
        "available": True,
        "tier": "live FE (V1)",
        **strength_verdict(params, result),
        "converged": bool(result.converged),
        "n_seg": int(params.get("n_seg", 8)),
        "target_output_stroke_mm": float(target_output_stroke_mm),
        "actual_input_stroke_mm": float(result.final_input_stroke_mm),
        "actual_output_stroke_mm": float(result.final_output_stroke_mm),
        "finite_signed_ratio": float(result.finite_transform_signed_ratio),
        "sign_ok": result.finite_transform_sign_ok,
        "bending_stress_proxy_in_plane_mpa": float(result.bending_stress_proxy_in_plane_mpa),
        "stress_proxy_mpa": float(result.stress_proxy_mpa),
        "converged": bool(result.converged),
        "note": (
            "Single-primitive isolation audit: base (hinge root) clamped 3 DOFs, "
            "unit y-force at input-arm tip, output read from output-arm tip."
        ),
    }


# ---------------------------------------------------------------------------
# Register models
# ---------------------------------------------------------------------------

register_model("lever.port.base", _port_base_pos)
register_model("lever.port.input", _port_input_pos)
register_model("lever.port.output", _port_output_pos)
register_model("lever.geometry", _geometry)
register_model("lever.kinematic", _kinematic)
register_model("lever.analysis", _analysis)
register_model("lever.audit", _audit)


# ---------------------------------------------------------------------------
# Catalog entry
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="lever",
    display_name="Lever (amplifier / reducer)",
    family="lever",
    validation_tier="refined",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Flexural-pivot lever: a short compliant hinge (blade elements) "
        "topped by two rigid arms. Amplifies by b/a and inverts sign. "
        "Audit calls verify_finite_stroke directly at the specified n_seg."
    ),
    schematic_svg_path="builder/schematics/lever.svg",
    parameters=(
        ParameterSpec(
            name="input_arm_mm",
            label="Input arm length",
            units="mm",
            default=8.0,
            min=2.0,
            max=150.0,
            validated_band=(3.0, 120.0),  # Q-GCS-6(b) 2026-06-11 — reducer regime; evidence = coupled-fidelity single-stage 100:1 (audit-valid, -100.09, 10.5 MPa) + p7 capstone winner (lever 100:1 -> compound_parallelogram, -99.970, 5.4 MPa, EDM survival 1.0)
            seed_ticks=(),
        ),
        ParameterSpec(
            name="output_arm_mm",
            label="Output arm length",
            units="mm",
            default=24.0,
            min=0.5,
            max=120.0,
            validated_band=(1.0, 60.0),  # Q-GCS-6(b) 2026-06-11 — reducer regime; evidence = coupled-fidelity single-stage 100:1 (audit-valid, -100.09, 10.5 MPa) + p7 capstone winner (lever 100:1 -> compound_parallelogram, -99.970, 5.4 MPa, EDM survival 1.0)
            seed_ticks=(),
        ),
        ParameterSpec(
            name="hinge_length_mm",
            label="Hinge length",
            units="mm",
            default=4.0,
            min=2.0,
            max=30.0,
            validated_band=(4.0, 20.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="hinge_thickness_mm",
            label="Hinge in-plane thickness",
            units="mm",
            default=0.5,
            min=0.2,
            max=3.0,
            validated_band=(0.4, 1.5),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="out_of_plane_thickness_mm",
            label="Out-of-plane sheet thickness",
            units="mm",
            default=3.0,
            min=0.5,
            max=10.0,
            validated_band=(1.0, 8.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="n_seg",
            label="FE segments (hinge)",
            units="-",
            default=8,
            min=5,
            max=64,
            validated_band=(5, 32),
            seed_ticks=(8,),
        ),
    ),
    ports=(
        PortSpec(
            id="base",
            role="mount",
            dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="lever.port.base",
            groundable=True,
            display_name="clamp to base",
        ),
        PortSpec(
            id="input",
            role="input",
            dof_axis_local="ty",
            allowed_connection_roles=("output", "mount"),
            local_position_model="lever.port.input",
            sign_convention="+",
            display_name="drive end (short arm)",
        ),
        PortSpec(
            id="output",
            role="output",
            dof_axis_local="ty",
            allowed_connection_roles=("input", "mount"),
            local_position_model="lever.port.output",
            sign_convention="-",
            display_name="output end (long arm)",
        ),
    ),
    geometry_model="lever.geometry",
    analysis_model="lever.analysis",
    kinematic_model="lever.kinematic",
    audit_model="lever.audit",
    process_limits=ProcessLimits(
        wire_edm={"min_slot_mm": 0.30, "min_web_mm": 0.40},
        fdm={"min_wall_mm": 0.80},
        spring_steel={
            "sheet_thickness_options_mm": [0.30, 0.40, 0.50, 0.60, 0.80, 1.00],
            "min_in_plane_blade_width_mm": 0.30,
        },
    ),
    process_compat=("wire_edm", "fdm_extrude", "spring_steel"),
    is_connector=False,
    v1_export_blocked_reason=None,
)

register_module(_ENTRY)
