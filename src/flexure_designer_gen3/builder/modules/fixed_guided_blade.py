"""Primitive: fixed_guided_blade — a single straight beam-flexure with
fixed-guided end conditions.

Per spec §4.1 + user feedback 2026-05-17 evening (builder catalog must be
PRIMITIVES, not finished mechanisms):

- Geometry: rectangle, length × thickness (in-plane), with out-of-plane
  thickness as a sheet-stock parameter.
- Two ports:
    fixed_end (mount role): clamped to ground. Local (0, 0).
    guided_end (output role): translates perpendicular to the beam's long
      axis. Rotation locked by the connected rigid body (or by the audit
      harness when the primitive is exercised in isolation).
- analysis_model: returns a NonlinearModelFragment with n_seg+1 nodes and
  n_seg CorotationalBeamElements wired in series. This is REAL solver-ready
  output; no shortcuts.
- audit_model: takes parameters + optional target_output_stroke_mm, builds
  the fragment, promotes it to a single-primitive NonlinearModel, calls
  verify_finite_stroke, and returns the converged metrics (signed ratio,
  bending stress, sign honesty, convergence). This is REAL finite-stroke
  audit; no canonical-seed cache.

Physical setup:
- Length along +x (module-local frame).
- Beam axis horizontal; transverse bending in the y direction.
- Cross-section: t (in-plane, thickness_mm) × h (out-of-plane,
  out_of_plane_thickness_mm).
- A = t * h.
- I_z (for in-plane bending) = h * t^3 / 12.
- Linear stiffness for fixed-guided transverse loading at the guided end:
  k = 12 * E * I / L^3.

Default canonical numerics (spring steel sheet, 30 mm long, 0.5 mm thick,
3 mm out-of-plane sheet):
- E = 200 GPa.
- k_linear ≈ 2.78 N/mm.
- At 0.025 mm output stroke: P ≈ 0.069 N; max bending stress ≈ 8.3 MPa.
"""
from __future__ import annotations

import math
from dataclasses import replace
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
# Geometry: rectangle of length × thickness at module-local origin.
# ---------------------------------------------------------------------------

def _port_fixed_end(params: dict[str, float]) -> tuple[float, float]:
    return (0.0, 0.0)


def _port_guided_end(params: dict[str, float]) -> tuple[float, float]:
    return (float(params.get("length_mm", 30.0)), 0.0)


def _rotation_components(rotation_deg: float) -> tuple[float, float]:
    """Avoid spurious transverse offsets when reversing an axis-aligned blade."""
    angle = rotation_deg % 360.0
    if angle in (0, 90, 180, 270):
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[int(angle / 90)]
    theta = math.radians(rotation_deg)
    return math.cos(theta), math.sin(theta)


def _geometry(
    params: dict[str, Any], world_x_mm: float, world_y_mm: float,
    rotation_deg: float = 0.0,
) -> dict[str, list]:
    """Rest-state rectangle outline; rotates around the module's local
    origin (the fixed_end port) by rotation_deg before translating to
    (world_x_mm, world_y_mm).
    """
    L = float(params.get("length_mm", 30.0))
    t = float(params.get("thickness_mm", 0.5))
    half = t / 2.0
    # Local coords with origin at fixed_end (0,0); beam extends along +x.
    local = [
        (0.0, -half),
        (L, -half),
        (L, half),
        (0.0, half),
        (0.0, -half),
    ]
    c, s = _rotation_components(rotation_deg)
    outline = [
        (world_x_mm + c * x - s * y, world_y_mm + s * x + c * y)
        for (x, y) in local
    ]
    return {"outline": [outline], "holes": []}


# ---------------------------------------------------------------------------
# Kinematic model (PRBM, live preview).
# ---------------------------------------------------------------------------

def _deformed_blade_outline_local(L: float, t: float, delta: float, n_samples: int = 24) -> list[tuple[float, float]]:
    """Return the deformed blade outline as a closed polygon ring in
    module-local coordinates.

    Fixed-guided cubic centerline:
      y(x) = δ * (3*(x/L)² - 2*(x/L)³)  for 0 ≤ x ≤ L
      dy/dx = (δ/L) * (6*(x/L) - 6*(x/L)²)
    At x=0: y=0, y'=0 (clamped).  At x=L: y=δ, y'=0 (rotation-locked).

    The outline thickness ±t/2 is laid perpendicular to the local tangent.
    """
    import math
    if L <= 0:
        return [(0.0, 0.0)]
    half = t / 2.0
    # Walk the top edge in +x.
    pts: list[tuple[float, float]] = []
    for i in range(n_samples + 1):
        x = L * i / n_samples
        u = x / L
        y = delta * (3 * u * u - 2 * u * u * u)
        dydx = (delta / L) * (6 * u - 6 * u * u)
        norm = math.sqrt(1.0 + dydx * dydx)
        nx = -dydx / norm  # left-perpendicular
        ny = 1.0 / norm
        pts.append((x + half * nx, y + half * ny))
    # Walk the bottom edge back in -x.
    for i in range(n_samples, -1, -1):
        x = L * i / n_samples
        u = x / L
        y = delta * (3 * u * u - 2 * u * u * u)
        dydx = (delta / L) * (6 * u - 6 * u * u)
        norm = math.sqrt(1.0 + dydx * dydx)
        nx = -dydx / norm
        ny = 1.0 / norm
        pts.append((x - half * nx, y - half * ny))
    pts.append(pts[0])  # close the ring
    return pts


def _kinematic(input_value_mm: float, params: dict[str, Any]) -> dict[str, Any]:
    """Linear PRBM: output_displacement = input (1:1 spring).

    Parasitic: chord shortening along the beam axis = δ² / (2L).
    Also returns the deformed blade outline in module-local coords so the
    canvas can render the S-shaped bend instead of bulk-translating the
    rest-shape rectangle.
    """
    L = float(params.get("length_mm", 30.0))
    t = float(params.get("thickness_mm", 0.5))
    out = float(input_value_mm)
    parasitic_axial = (input_value_mm ** 2) / (2.0 * L) if L > 0 else 0.0
    deformed = _deformed_blade_outline_local(L, t, out)
    return {
        "output_displacement_mm": out,
        "parasitic_x_mm": parasitic_axial,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "deformed_outline_local": [deformed],
    }


# ---------------------------------------------------------------------------
# Analysis model: produces NonlinearModelFragment.
# ---------------------------------------------------------------------------

def _make_section_properties(params: dict[str, Any]) -> dict[str, float]:
    """Compute area + in-plane bending inertia for the rectangular section."""
    t = float(params.get("thickness_mm", 0.5))
    h = float(params.get("out_of_plane_thickness_mm", 3.0))
    A = t * h
    I = h * (t ** 3) / 12.0
    return {"A_mm2": A, "I_mm4": I}


def _analysis(
    params: dict[str, Any],
    world_x_mm: float = 0.0,
    world_y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    instance_id: str = "fixed_guided_blade",
) -> NonlinearModelFragment:
    """Produce a solver-ready NonlinearModelFragment for this blade.

    Returns a fragment with n_seg+1 nodes (uniformly spaced along the
    beam's long axis) and n_seg CorotationalBeamElements between them.
    Port terminals: fixed_end on node 0, guided_end on node n_seg.

    NOTE: the fragment carries module-local coordinates plus the world
    offset applied. Fragment node names are namespaced under instance_id
    so multiple instances don't collide when merged (V1 beta).
    """
    L = float(params.get("length_mm", 30.0))
    n_seg = int(params.get("n_seg", 16))
    if n_seg < 5:
        n_seg = 5  # verify_finite_stroke requires n_seg >= 5

    mat = params.get("material", "spring_steel")
    E = material_E_mpa(mat)
    section = _make_section_properties(params)
    seg_length = L / n_seg

    cs, sn = _rotation_components(rotation_deg)

    def _to_world(lx: float, ly: float) -> tuple[float, float]:
        return (world_x_mm + cs * lx - sn * ly, world_y_mm + sn * lx + cs * ly)

    # Build nodes (uniformly spaced in module-local coords, rotated and
    # shifted to world frame). Names like "B1::n0", "B1::n1", ...
    nodes: list[NonlinearNode] = []
    for i in range(n_seg + 1):
        wx, wy = _to_world(i * seg_length, 0.0)
        nodes.append(NonlinearNode(
            name=namespace(instance_id, f"n{i}"),
            x_mm=wx,
            y_mm=wy,
            role="fixed_end" if i == 0 else ("guided_end" if i == n_seg else "blade_interior"),
            fixed=False,  # the audit harness specifies per-DOF Dirichlet pins
        ))

    # Build elements.
    elements: list[CorotationalBeamElement] = []
    for i in range(n_seg):
        elements.append(CorotationalBeamElement(
            name=namespace(instance_id, f"e{i}"),
            node_a=nodes[i].name,
            node_b=nodes[i + 1].name,
            E_mpa=E,
            area_mm2=section["A_mm2"],
            inertia_mm4=section["I_mm4"],
            length_mm=seg_length,
            family="blade",  # tells the verifier this is a compliant element
            blade_count=1,
        ))

    fe_wx, fe_wy = _to_world(0.0, 0.0)
    ge_wx, ge_wy = _to_world(L, 0.0)
    terminals = (
        PortTerminal(
            port_id="fixed_end",
            node_name=nodes[0].name,
            world_x_mm=fe_wx,
            world_y_mm=fe_wy,
        ),
        PortTerminal(
            port_id="guided_end",
            node_name=nodes[-1].name,
            world_x_mm=ge_wx,
            world_y_mm=ge_wy,
        ),
    )

    return NonlinearModelFragment(
        instance_id=instance_id,
        nodes=tuple(nodes),
        elements=tuple(elements),
        port_terminals=terminals,
        motion_transforms=(),
        notes=(),
    )


# ---------------------------------------------------------------------------
# Audit model: runs verify_finite_stroke on a single-primitive model.
# ---------------------------------------------------------------------------

def _audit(params: dict[str, Any], *, target_output_stroke_mm: float | None = None) -> dict[str, Any]:
    """Run a real finite-stroke audit for a single fixed_guided_blade.

    Default target stroke: 0.025 mm (the WLI Z-stage canonical micro-target;
    a deliberately small value so the audit converges fast for default
    parameters). The full builder composition audit will override this
    with the input anchor's declared design stroke.

    Returns metrics from FiniteStrokeResult plus per-parameter sanity.
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    if target_output_stroke_mm is None:
        target_output_stroke_mm = 0.025

    try:
        # Build fragment in module-local frame.
        fragment = _analysis(params, world_x_mm=0.0, world_y_mm=0.0,
                             instance_id="fixed_guided_blade_audit")

        # Promote fragment to NonlinearModel.
        fixed_node = fragment.port_terminals[0].node_name      # fixed_end
        guided_node = fragment.port_terminals[1].node_name     # guided_end

        # Carry a motion_transform so sign_ok is meaningful: input ty -> output ty
        # at the same node with sign "+" (same direction, 1:1 spring).
        mt = (
            {"input_port": guided_node, "input_dof": "y",
             "output_port": guided_node, "output_dof": "y",
             "ratio_input_to_output": 1.0, "sign": "same"},
        )

        model = NonlinearModel(
            nodes=fragment.nodes,
            elements=fragment.elements,
            input_port=guided_node,
            output_port=guided_node,
            motion_transforms=mt,
            witness_motion_transforms=(),
            mode="parametric",
            model_warnings=(),
        )

        # BCs:
        # - fixed_end: clamp all 3 DOFs (ux=0, uy=1, theta=2).
        # - guided_end: clamp rotation (theta=2) to simulate the rigid body
        #   the guided end attaches to in a real composition. Translation x
        #   is left free for chord-shortening; y is the input/output DOF.
        fixed_dofs = [
            (fixed_node, 0),
            (fixed_node, 1),
            (fixed_node, 2),
            (guided_node, 2),
        ]

        # Load: unit transverse force at the guided end in +y.
        base_loads = {guided_node: (0.0, 1.0, 0.0)}

        result = verify_finite_stroke(
            model,
            input_dof=(guided_node, 1),
            output_dof=(guided_node, 1),
            target_output_stroke_mm=float(target_output_stroke_mm),
            base_loads=base_loads,
            fixed_dofs=fixed_dofs,
        )
    except Exception as e:
        return {
            "available": True,
            "tier": "live FE (V1)",
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "params_used": dict(params),
        }

    # Linear-theory sanity check.
    L = float(params.get("length_mm", 30.0))
    mat = params.get("material", "spring_steel")
    E = material_E_mpa(mat)
    section = _make_section_properties(params)
    I = section["I_mm4"]
    k_linear = 12.0 * E * I / (L ** 3) if L > 0 else 0.0
    P_linear = k_linear * float(target_output_stroke_mm)
    sigma_max_linear = (
        3.0 * E * float(params.get("thickness_mm", 0.5)) * float(target_output_stroke_mm)
        / (L * L)
    )

    return {
        "available": True,
        "tier": "live FE (V1)",
        **strength_verdict(params, result, float(target_output_stroke_mm)),
        "n_seg": int(params.get("n_seg", 16)),
        "target_output_stroke_mm": float(target_output_stroke_mm),
        "actual_input_stroke_mm": float(result.final_input_stroke_mm),
        "actual_output_stroke_mm": float(result.final_output_stroke_mm),
        "finite_signed_ratio": float(result.finite_transform_signed_ratio),
        "sign_ok": result.finite_transform_sign_ok,
        "bending_stress_proxy_in_plane_mpa": float(result.bending_stress_proxy_in_plane_mpa),
        "stress_proxy_mpa": float(result.stress_proxy_mpa),
        "arc_error_to_stroke_ratio": float(result.arc_error_to_stroke_ratio),
        "scale_target_N": float(result.scale_target),
        # Sanity comparisons against linear theory.
        "linear_stiffness_N_per_mm": k_linear,
        "linear_force_at_target_N": P_linear,
        "linear_max_bending_stress_mpa": sigma_max_linear,
        "converged": bool(result.converged),
        "iterations_per_step": list(result.iterations_per_step),
        "material": mat,
        "note": (
            "Single-primitive isolation audit: fixed end clamped (3 DOFs), "
            "guided end rotation clamped (simulates rigid attachment), "
            "transverse force at guided end. In a composition, the guided "
            "end's rotation constraint comes from the connected rigid body."
        ),
    }


# ---------------------------------------------------------------------------
# Register models in the registry.
# ---------------------------------------------------------------------------

register_model("fixed_guided_blade.port.fixed_end", _port_fixed_end)
register_model("fixed_guided_blade.port.guided_end", _port_guided_end)
register_model("fixed_guided_blade.geometry", _geometry)
register_model("fixed_guided_blade.kinematic", _kinematic)
register_model("fixed_guided_blade.analysis", _analysis)
register_model("fixed_guided_blade.audit", _audit)


# ---------------------------------------------------------------------------
# Catalog entry.
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="fixed_guided_blade",
    display_name="Fixed-guided blade",
    family="primitive_blade",
    validation_tier="refined",  # the audit IS refined-fidelity verify_finite_stroke
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Single straight beam, fixed-clamped on one end, rotation-clamped on "
        "the other. Audit calls verify_finite_stroke directly at n_seg=16. "
        "Linear-theory sanity check included."
    ),
    schematic_svg_path="builder/schematics/fixed_guided_blade.svg",
    parameters=(
        ParameterSpec(
            name="length_mm",
            label="Beam length",
            units="mm",
            default=30.0,
            min=2.0,
            max=200.0,
            validated_band=(5.0, 100.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="thickness_mm",
            label="In-plane thickness (bending dim)",
            units="mm",
            default=0.5,
            min=0.05,
            max=5.0,
            validated_band=(0.20, 2.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="out_of_plane_thickness_mm",
            label="Sheet stock thickness",
            units="mm",
            default=3.0,
            min=0.5,
            max=20.0,
            # Beam against plate solve: docs/experiments/2026-12-17-blade-depth.md
            validated_band=(1.0, 20.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="n_seg",
            label="FE segments (n_seg)",
            units="-",
            default=16,
            min=5,
            max=64,
            validated_band=(8, 32),
            seed_ticks=(16,),
        ),
    ),
    ports=(
        PortSpec(
            id="fixed_end", role="mount", dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="fixed_guided_blade.port.fixed_end",
            groundable=True,
            display_name="clamp to base",
        ),
        PortSpec(
            id="guided_end", role="output", dof_axis_local="ty",
            allowed_connection_roles=("input", "mount"),
            local_position_model="fixed_guided_blade.port.guided_end",
            sign_convention="+",
            display_name="moving tip",
        ),
    ),
    geometry_model="fixed_guided_blade.geometry",
    analysis_model="fixed_guided_blade.analysis",
    kinematic_model="fixed_guided_blade.kinematic",
    audit_model="fixed_guided_blade.audit",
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
