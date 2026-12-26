"""Primitive: fixed_fixed_blade — a single straight beam-flexure clamped at
BOTH ends, with the moving (guided) port at MIDSPAN.

Per plan 2026-06-13:

- Geometry: full-span rectangle, length_mm × thickness_mm (in-plane), with
  out_of_plane_thickness_mm as a sheet-stock parameter.
- Three ports:
    end_a (mount role): clamped to ground (or frame) at local (0, 0).
    end_b (mount role): clamped to ground (or frame) at local (L, 0).
    guided_mid (output role): translates perpendicular to the beam's long
      axis at midspan (L/2, 0). Rotation locked by the connected rigid stage.
- analysis_model: returns a NonlinearModelFragment with n_seg+1 nodes and
  n_seg CorotationalBeamElements wired in series. The midspan node (index
  n_seg//2) is tagged as guided_mid. n_seg is always kept even (round up if
  odd, minimum 6) so a node lands exactly at midspan.
- audit_model: takes parameters + optional target_output_stroke_mm, builds
  the fragment, promotes it to a single-primitive NonlinearModel, calls
  verify_finite_stroke, and returns the converged metrics (signed ratio,
  bending stress, sign honesty, convergence). This is REAL finite-stroke
  audit; no canonical-seed cache.

Physical setup:
- Length along +x (module-local frame). Origin at end A (0, 0); end B at (L, 0).
- Beam axis horizontal; transverse bending in the y direction.
- Cross-section: t (in-plane, thickness_mm) × h (out-of-plane,
  out_of_plane_thickness_mm).
- A = t * h.
- I_z (for in-plane bending) = h * t^3 / 12.
- By symmetry, the midspan translates with ZERO rotation under a transverse
  guided load — a natural guided point. No external rotation constraint is
  needed: it is the loading symmetry, not a clamp, that holds the midspan
  level. The audit harness adds a redundant midspan-rotation clamp as
  belt-and-suspenders; it is VERIFIED non-load-bearing — the audit returns
  bit-identical k / ratio / stress with the clamp removed. And through
  NORMAL composition lowering (both ends mounted, guided_mid free, no manual
  clamp) the lowered fragment reproduces k = 192·E·I/L³ exactly with midspan
  rotation ≈ 1e-17 rad. See test_fixed_fixed_blade.py::
  test_composition_lowering_free_midspan_matches_theory (reviewer F2,
  2026-06-13). For ASYMMETRIC loading the attached rigid stage governs the
  midspan rotation, as in any guide.

Default canonical numerics (spring steel sheet, 60 mm full span, 0.5 mm thick,
3 mm out-of-plane sheet):
- E = 200 GPa.
- k_linear (central load, fixed-fixed) = 192 * E * I / L^3.
- L=60: I = 3.0*(0.5^3)/12 = 0.03125 mm^4; k ≈ 5.556 N/mm.
- At 0.025 mm output stroke: P ≈ 0.139 N; max bending stress ≈ 8.33 MPa.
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
# Geometry: rectangle of length × thickness at module-local origin.
# ---------------------------------------------------------------------------

def _port_end_a(params: dict[str, float]) -> tuple[float, float]:
    return (0.0, 0.0)


def _port_end_b(params: dict[str, float]) -> tuple[float, float]:
    return (float(params.get("length_mm", 60.0)), 0.0)


def _port_guided_mid(params: dict[str, float]) -> tuple[float, float]:
    return (float(params.get("length_mm", 60.0)) / 2.0, 0.0)


def _geometry(
    params: dict[str, Any], world_x_mm: float, world_y_mm: float,
    rotation_deg: float = 0.0,
) -> dict[str, list]:
    """Rest-state rectangle outline; rotates around the module's local
    origin (the end_a port, at (0,0)) by rotation_deg before translating to
    (world_x_mm, world_y_mm).
    """
    L = float(params.get("length_mm", 60.0))
    t = float(params.get("thickness_mm", 0.5))
    half = t / 2.0
    # Local coords with origin at end_a (0,0); beam extends along +x.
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


# ---------------------------------------------------------------------------
# Kinematic model (PRBM, live preview).
# ---------------------------------------------------------------------------

def _deformed_blade_outline_local_ffb(
    L: float, t: float, delta: float, n_samples: int = 24,
) -> list[tuple[float, float]]:
    """Return the deformed blade outline as a closed polygon ring in
    module-local coordinates for a fixed-fixed blade.

    The blade bends as TWO mirrored fixed-guided cubics meeting at midspan.
    For the left half 0 ≤ x ≤ L/2 (clamped at x=0, guided at x=L/2):
      y(x) = δ * (3u² - 2u³),  u = x / Lh,  Lh = L/2
      dy/dx = (δ/Lh) * (6u - 6u²)

    For the right half L/2 ≤ x ≤ L, mirror it by symmetry:
      let x' = L - x; same cubic in x', but slope sign is opposite.

    The outline thickness ±t/2 is laid perpendicular to the local tangent.
    """
    if L <= 0:
        return [(0.0, 0.0)]
    Lh = L / 2.0
    half = t / 2.0

    pts_top: list[tuple[float, float]] = []
    pts_bot: list[tuple[float, float]] = []

    def _centerline_and_tangent(x: float) -> tuple[float, float, float, float]:
        """Returns (cx, cy, nx, ny) where (nx, ny) is the left-pointing normal."""
        if x <= Lh:
            u = x / Lh
            y = delta * (3 * u * u - 2 * u * u * u)
            dydx = (delta / Lh) * (6 * u - 6 * u * u)
        else:
            # mirror: x' = L - x, same cubic but slope flips sign
            xp = L - x
            u = xp / Lh
            y = delta * (3 * u * u - 2 * u * u * u)
            dydx = -((delta / Lh) * (6 * u - 6 * u * u))
        norm = math.sqrt(1.0 + dydx * dydx)
        # Left-perpendicular (pointing away from +y side)
        nx = -dydx / norm
        ny = 1.0 / norm
        return x, y, nx, ny

    total_samples = 2 * n_samples  # double the samples for two halves
    for i in range(total_samples + 1):
        x = L * i / total_samples
        cx, cy, nx, ny = _centerline_and_tangent(x)
        pts_top.append((cx + half * nx, cy + half * ny))
        pts_bot.append((cx - half * nx, cy - half * ny))

    # Build the ring: top edge forward, bottom edge backward, close.
    ring = pts_top + list(reversed(pts_bot)) + [pts_top[0]]
    return ring


def _kinematic(input_value_mm: float, params: dict[str, Any]) -> dict[str, Any]:
    """Linear PRBM: output_displacement = input (1:1).

    Parasitic: by symmetry the midspan stays on the beam axis:
    - parasitic_x_mm = 0.0 (axial chord-shortening is absorbed symmetrically
      into the two clamped ends; the OUTPUT point does not translate axially)
    - parasitic_y_mm = 0.0
    - parasitic_tip_rad = 0.0

    Returns deformed blade outline in module-local coords (two mirrored cubics).
    """
    L = float(params.get("length_mm", 60.0))
    t = float(params.get("thickness_mm", 0.5))
    out = float(input_value_mm)
    deformed = _deformed_blade_outline_local_ffb(L, t, out)
    return {
        "output_displacement_mm": out,
        "parasitic_x_mm": 0.0,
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


def _effective_n_seg(raw_n_seg: int) -> int:
    """Enforce n_seg is even and >= 6."""
    n = max(int(raw_n_seg), 6)
    if n % 2 != 0:
        n += 1  # round up to next even
    return n


def _analysis(
    params: dict[str, Any],
    world_x_mm: float = 0.0,
    world_y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    instance_id: str = "fixed_fixed_blade",
) -> NonlinearModelFragment:
    """Produce a solver-ready NonlinearModelFragment for this blade.

    Returns a fragment with n_seg+1 nodes (uniformly spaced along the
    beam's long axis) and n_seg CorotationalBeamElements between them.
    Port terminals: end_a on node 0, end_b on node n_seg, guided_mid on
    node n_seg//2.

    n_seg is forced even (minimum 6) so a node lands exactly at midspan.
    """
    L = float(params.get("length_mm", 60.0))
    n_seg = _effective_n_seg(int(params.get("n_seg", 16)))
    mid = n_seg // 2

    mat = params.get("material", "spring_steel")
    E = material_E_mpa(mat)
    section = _make_section_properties(params)
    seg_length = L / n_seg

    theta = math.radians(rotation_deg)
    cs, sn = math.cos(theta), math.sin(theta)

    def _to_world(lx: float, ly: float) -> tuple[float, float]:
        return (world_x_mm + cs * lx - sn * ly, world_y_mm + sn * lx + cs * ly)

    # Build nodes (uniformly spaced in module-local coords, rotated and
    # shifted to world frame). Names like "ffb1::n0", "ffb1::n1", ...
    nodes: list[NonlinearNode] = []
    for i in range(n_seg + 1):
        wx, wy = _to_world(i * seg_length, 0.0)
        if i == 0:
            role = "fixed_end_a"
        elif i == n_seg:
            role = "fixed_end_b"
        elif i == mid:
            role = "guided_mid"
        else:
            role = "blade_interior"
        nodes.append(NonlinearNode(
            name=namespace(instance_id, f"n{i}"),
            x_mm=wx,
            y_mm=wy,
            role=role,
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
            family="blade",
            blade_count=1,
        ))

    # Port terminal world coordinates.
    ea_wx, ea_wy = _to_world(0.0, 0.0)
    eb_wx, eb_wy = _to_world(L, 0.0)
    mid_wx, mid_wy = _to_world(L / 2.0, 0.0)

    terminals = (
        PortTerminal(
            port_id="end_a",
            node_name=nodes[0].name,
            world_x_mm=ea_wx,
            world_y_mm=ea_wy,
        ),
        PortTerminal(
            port_id="end_b",
            node_name=nodes[n_seg].name,
            world_x_mm=eb_wx,
            world_y_mm=eb_wy,
        ),
        PortTerminal(
            port_id="guided_mid",
            node_name=nodes[mid].name,
            world_x_mm=mid_wx,
            world_y_mm=mid_wy,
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
    """Run a real finite-stroke audit for a single fixed_fixed_blade.

    Default target stroke: 0.025 mm. Returns metrics from FiniteStrokeResult
    plus per-parameter linear-theory sanity values.

    The fixed-fixed central-point stiffness formula:
        k = 192 * E * I / L^3
    Max bending stress (at ends and midspan, M = P*L/8):
        sigma_max = 12 * E * t * delta / L^2
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    if target_output_stroke_mm is None:
        target_output_stroke_mm = 0.025

    try:
        # Build fragment in module-local frame.
        fragment = _analysis(params, world_x_mm=0.0, world_y_mm=0.0,
                             instance_id="fixed_fixed_blade_audit")

        # Resolve terminal nodes.
        by_port = {t.port_id: t for t in fragment.port_terminals}
        end_a_node = by_port["end_a"].node_name
        end_b_node = by_port["end_b"].node_name
        mid_node = by_port["guided_mid"].node_name

        # Motion transform: input ty at mid → output ty at mid, sign "same", ratio 1.0.
        mt = (
            {"input_port": mid_node, "input_dof": "y",
             "output_port": mid_node, "output_dof": "y",
             "ratio_input_to_output": 1.0, "sign": "same"},
        )

        model = NonlinearModel(
            nodes=fragment.nodes,
            elements=fragment.elements,
            input_port=mid_node,
            output_port=mid_node,
            motion_transforms=mt,
            witness_motion_transforms=(),
            mode="parametric",
            model_warnings=(),
        )

        # BCs:
        # - end_a: clamp all 3 DOFs (ux=0, uy=1, theta=2).
        # - end_b: clamp all 3 DOFs (ux=0, uy=1, theta=2).
        # - guided_mid: clamp rotation (theta=2). This is REDUNDANT under the
        #   symmetric transverse load (the midspan rotation is zero by symmetry
        #   regardless) — verified non-load-bearing: removing it yields a
        #   bit-identical result. Kept as a harness belt-and-suspenders so the
        #   audit also stands in for a real rigid-stage attachment. Normal
        #   composition lowering does NOT add it and reproduces the same k
        #   (regression test, reviewer F2). ux (dof 0) left free for residual
        #   axial; uy (dof 1) is the input/output DOF — driven by the load.
        fixed_dofs = [
            (end_a_node, 0),
            (end_a_node, 1),
            (end_a_node, 2),
            (end_b_node, 0),
            (end_b_node, 1),
            (end_b_node, 2),
            (mid_node, 2),
        ]

        # Load: unit transverse force at mid_node in +y.
        base_loads = {mid_node: (0.0, 1.0, 0.0)}

        result = verify_finite_stroke(
            model,
            input_dof=(mid_node, 1),
            output_dof=(mid_node, 1),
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
    L = float(params.get("length_mm", 60.0))
    mat = params.get("material", "spring_steel")
    E = material_E_mpa(mat)
    section = _make_section_properties(params)
    I = section["I_mm4"]
    # Fixed-fixed beam, central point load: k = 192 E I / L^3
    k_linear = 192.0 * E * I / (L ** 3) if L > 0 else 0.0
    P_linear = k_linear * float(target_output_stroke_mm)
    # Max bending stress at ends and midspan (M_max = P*L/8):
    # sigma_max = M_max * (t/2) / I = (P*L/8) * (t/2) / I
    # Substituting P = k_linear * delta and k_linear = 192*E*I/L^3:
    # sigma_max = (192*E*I/L^3 * delta * L/8) * (t/2) / I = 12 * E * t * delta / L^2
    sigma_max_linear = (
        12.0 * E * float(params.get("thickness_mm", 0.5)) * float(target_output_stroke_mm)
        / (L * L)
    ) if L > 0 else 0.0

    return {
        "available": True,
        "tier": "live FE (V1)",
        **strength_verdict(params, result, float(target_output_stroke_mm)),
        "n_seg": _effective_n_seg(int(params.get("n_seg", 16))),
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
            "Single-primitive isolation audit: both ends fully clamped (3 DOFs each), "
            "transverse unit force at midspan. The harness also clamps midspan "
            "rotation, but that clamp is REDUNDANT (verified bit-identical with it "
            "removed) — the midspan rotation is zero by loading symmetry, not by the "
            "clamp; normal composition lowering leaves it free and reproduces the same "
            "k. Physics: fixed-fixed beam, k = 192*E*I/L^3, "
            "sigma_max = 12*E*t*delta/L^2. By symmetry the midspan has zero rotation "
            "and zero axial parasitic; the axial chord shortening is absorbed "
            "symmetrically by both clamped ends."
        ),
    }


# ---------------------------------------------------------------------------
# Register models in the registry.
# ---------------------------------------------------------------------------

register_model("fixed_fixed_blade.port.end_a", _port_end_a)
register_model("fixed_fixed_blade.port.end_b", _port_end_b)
register_model("fixed_fixed_blade.port.guided_mid", _port_guided_mid)
register_model("fixed_fixed_blade.geometry", _geometry)
register_model("fixed_fixed_blade.kinematic", _kinematic)
register_model("fixed_fixed_blade.analysis", _analysis)
register_model("fixed_fixed_blade.audit", _audit)


# ---------------------------------------------------------------------------
# Catalog entry.
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="fixed_fixed_blade",
    display_name="Fixed-fixed blade (full-span guide)",
    family="primitive_blade",
    validation_tier="refined",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Full-span straight beam clamped at both ends; moving (guided) stage "
        "attached at midspan. The midspan translates transversely with zero "
        "rotation by LOADING SYMMETRY (not an external clamp) — a natural guided "
        "point replacing two collinear fixed-guided cantilevers. Refined evidence "
        "holds through normal composition lowering with the midspan rotation FREE: "
        "the lowered fragment (both ends mounted, guided_mid free) reproduces "
        "k=192*E*I/L^3 with midspan rotation ~1e-17 rad (regression test, reviewer "
        "F2). Audit calls verify_finite_stroke at n_seg=16 (even enforced); its "
        "midspan-rotation clamp is verified redundant (bit-identical without it). "
        "For asymmetric loading the attached rigid stage governs midspan rotation."
    ),
    schematic_svg_path="builder/schematics/fixed_fixed_blade.svg",
    parameters=(
        ParameterSpec(
            name="length_mm",
            label="Full beam span",
            units="mm",
            default=60.0,
            min=4.0,
            max=240.0,
            validated_band=(10.0, 160.0),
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
            label="FE segments (must be even; rounds up if odd)",
            units="-",
            default=16,
            min=6,
            max=64,
            validated_band=(8, 32),
            seed_ticks=(16,),
        ),
    ),
    ports=(
        PortSpec(
            id="end_a",
            role="mount",
            dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="fixed_fixed_blade.port.end_a",
            groundable=True,
            display_name="clamp A",
        ),
        PortSpec(
            id="end_b",
            role="mount",
            dof_axis_local="fixed",
            allowed_connection_roles=("mount",),
            local_position_model="fixed_fixed_blade.port.end_b",
            groundable=True,
            display_name="clamp B",
        ),
        PortSpec(
            id="guided_mid",
            role="output",
            dof_axis_local="ty",
            allowed_connection_roles=("input", "mount"),
            local_position_model="fixed_fixed_blade.port.guided_mid",
            sign_convention="+",
            display_name="moving center",
        ),
    ),
    geometry_model="fixed_fixed_blade.geometry",
    analysis_model="fixed_fixed_blade.analysis",
    kinematic_model="fixed_fixed_blade.kinematic",
    audit_model="fixed_fixed_blade.audit",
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
