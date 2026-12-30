"""Primitive: notch_hinge — a rotary flexure joint.

LOCAL frame: port_a at local origin (0, 0).
  - Lug A: rigid stub from n0=(0,0) along +x to n1=(La, 0).
  - Notch: compliant blade from n1 to n2=(La + Ln·cosθ, Ln·sinθ),
    where θ = radians(rest_angle_deg).
  - Lug B: rigid stub from n2 along direction d=(cosθ,sinθ) to
    n3 = n2 + La·d (= port_b).

With rest_angle_deg=0, the member is straight and n0..n3 are collinear on +x.
Lug visual width W = max(3·notch_thickness_mm, 2.0).

Ports:
  port_a — lug A end (local origin), role "mount", groundable.
  port_b — lug B far tip (n3), role "output", rotates relative to port_a.

Parameters:
  notch_thickness_mm        default 0.4  [0.1, 2.0]
  notch_length_mm           default 3.0  [0.5, 20.0]
  lug_length_mm             default 6.0  [1.0, 60.0]
  rest_angle_deg            default 0.0  [-90, 90]
  out_of_plane_thickness_mm default 3.0  [0.5, 20.0]
  fillet_radius_mm          default 0.3  [0.0, 2.0]  (geometry hint, not yet used in FE)

Internal (Python API only, not a catalog ParameterSpec yet; issue #23):
  profile    "rectangular" (default, unchanged) | "circular" | "elliptical" | "parabolic"
             "parabolic": opposed quadratic cuts with required per-side parabolic_depth_mm.
             This experimental beam model has no validated range.
             "elliptical": axial semiaxis notch_length_mm / 2 and required transverse
             semiaxis ellipse_depth_mm. No validated interval for this rigid-lug model.
             "circular": right-circular notch of radius r = notch_length_mm / 2 with minimum
             thickness notch_thickness_mm at mid-length. The notch outline is the true cut
             (t + 2 r wide at its ends); lugs, ports and regions are unchanged. Modelled
             as a stepped variable-section beam (``variable_section``) with n_seg
             segments (default 16), refined where the thickness changes fast. Against
             plate FEA it is within 5 % for 10 <= r/t <= 20 and too stiff below that range
             (CIRCULAR_VALIDATED_R_OVER_T; docs/experiments/2026-12-19-circular-notch.md).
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
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.builder.materials import material_E_mpa
from flexure_designer_gen3.builder.modules._stress import strength_verdict
from flexure_designer_gen3.builder.variable_section import (
    CircularNotchProfile,
    EllipticalNotchProfile,
    ParabolicNotchProfile,
    stepped_chain,
    stepped_segments,
)

# ---------------------------------------------------------------------------
# Geometry constants.
# ---------------------------------------------------------------------------

_RIGID_STIFFNESS_RATIO = 1000.0


#: Notch profiles the analysis model accepts (``params["profile"]``).
PROFILES = ("rectangular", "circular", "elliptical", "parabolic")
#: Radius / minimum-thickness range in which the stepped circular-notch beam model agreed with plate
#: FEA within 5 % (moment and transverse-force compliance; docs/experiments/2026-12-19-circular-notch.md).
CIRCULAR_VALIDATED_R_OVER_T = (10.0, 20.0)
#: Default stepped-segment count for the circular profile (discretisation error < 0.5 % for r/t <= 20).
CURVED_DEFAULT_N_SEG = 16
CIRCULAR_DEFAULT_N_SEG = CURVED_DEFAULT_N_SEG


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _theta(params: dict[str, Any]) -> float:
    return math.radians(float(params.get("rest_angle_deg", 0.0)))


def _key_points(
    params: dict[str, Any],
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Return (n0, n1, n2, n3) in module-local coordinates."""
    La = float(params.get("lug_length_mm", 6.0))
    Ln = float(params.get("notch_length_mm", 3.0))
    th = _theta(params)
    cx, sx = math.cos(th), math.sin(th)
    n0 = (0.0, 0.0)
    n1 = (La, 0.0)
    n2 = (La + Ln * cx, Ln * sx)
    n3 = (n2[0] + La * cx, n2[1] + La * sx)
    return n0, n1, n2, n3


def _profile_name(params: dict[str, Any]) -> str:
    name = str(params.get("profile") or "rectangular")
    if name not in PROFILES:
        raise ValueError(f"notch_hinge profile {name!r} is not one of {PROFILES}")
    return name


def _circular_profile(params: dict[str, Any]) -> CircularNotchProfile:
    """Right-circular notch spanning the notch length: r = notch_length_mm / 2."""
    return CircularNotchProfile(
        radius=0.5 * float(params.get("notch_length_mm", 3.0)),
        min_thickness=float(params.get("notch_thickness_mm", 0.4)),
    )


def _cut_depth(params: dict[str, Any], key: str) -> float:
    depth = params.get(key)
    if (
        isinstance(depth, bool) or not isinstance(depth, (int, float))
        or not math.isfinite(depth) or depth <= 0
    ):
        raise ValueError(f"Notch profile requires finite positive {key}")
    return float(depth)


def _elliptical_profile(params: dict[str, Any]) -> EllipticalNotchProfile:
    return EllipticalNotchProfile(
        axial_radius=0.5 * float(params.get("notch_length_mm", 3.0)),
        radial_radius=_cut_depth(params, "ellipse_depth_mm"),
        min_thickness=float(params.get("notch_thickness_mm", 0.4)),
    )


def _parabolic_profile(params: dict[str, Any]) -> ParabolicNotchProfile:
    return ParabolicNotchProfile(
        half_length_mm=0.5 * float(params.get("notch_length_mm", 3.0)),
        cut_depth_mm=_cut_depth(params, "parabolic_depth_mm"),
        min_thickness=float(params.get("notch_thickness_mm", 0.4)),
    )


def _curved_profile(
    params: dict[str, Any],
) -> CircularNotchProfile | EllipticalNotchProfile | ParabolicNotchProfile:
    profile = _profile_name(params)
    if profile == "parabolic":
        return _parabolic_profile(params)
    if profile == "elliptical":
        return _elliptical_profile(params)
    return _circular_profile(params)


def _segment_count(params: dict[str, Any]) -> int:
    default = 8 if _profile_name(params) == "rectangular" else CURVED_DEFAULT_N_SEG
    return max(1, int(params.get("n_seg", default)))


def _curved_notch_ring(params: dict[str, Any], n1: tuple[float, float], th: float):
    """Closed curved notch outline in local coordinates."""
    half = _curved_profile(params).outline_half_widths(64)
    d = (math.cos(th), math.sin(th))
    nrm = (-math.sin(th), math.cos(th))

    def at(s: float, h: float) -> tuple[float, float]:
        return (n1[0] + s * d[0] + h * nrm[0], n1[1] + s * d[1] + h * nrm[1])

    ring = [at(s, -h) for s, h in half] + [at(s, h) for s, h in reversed(half)]
    return ring + [ring[0]]


# ---------------------------------------------------------------------------
# Port local-position models
# ---------------------------------------------------------------------------

def _port_a_pos(params: dict[str, Any]) -> tuple[float, float]:
    """Lug A end — local origin."""
    return _key_points(params)[0]


def _port_b_pos(params: dict[str, Any]) -> tuple[float, float]:
    """Lug B far tip — rotates relative to port_a."""
    return _key_points(params)[3]


# ---------------------------------------------------------------------------
# Geometry model (outline polygons for canvas rendering)
# ---------------------------------------------------------------------------

def _geometry(
    params: dict[str, Any],
    world_x_mm: float,
    world_y_mm: float,
    rotation_deg: float = 0.0,
) -> dict[str, list]:
    """Return rest-state outline polygons for the notch hinge.

    Three rectangles:
    1. Lug A: width W along +x from n0 to n1.
    2. Notch: thin compliant strip from n1 to n2, thickness t.
    3. Lug B: width W from n2 to n3 along direction d=(cosθ,sinθ).

    All rotated by rotation_deg around the local origin then translated to
    (world_x_mm, world_y_mm).
    """
    n0, n1, n2, n3 = _key_points(params)
    t = float(params.get("notch_thickness_mm", 0.4))
    W = max(3.0 * t, 2.0)
    th = _theta(params)

    # Half-width perpendicular vectors for each segment.
    # Lug A (along +x): perpendicular is +y.
    nA = (0.0, W / 2.0)
    # Notch (along direction d): perpendicular rotated 90° CCW from d.
    # d = (cos th, sin th)  →  perp = (-sin th, cos th)
    nNotch = (-math.sin(th) * (t / 2.0), math.cos(th) * (t / 2.0))
    # Lug B (same direction as notch): same perpendicular, W-wide.
    dperp = (-math.sin(th) * (W / 2.0), math.cos(th) * (W / 2.0))

    def rect(p: tuple[float, float], q: tuple[float, float],
             half: tuple[float, float]) -> list[tuple[float, float]]:
        return [
            (p[0] - half[0], p[1] - half[1]),
            (q[0] - half[0], q[1] - half[1]),
            (q[0] + half[0], q[1] + half[1]),
            (p[0] + half[0], p[1] + half[1]),
            (p[0] - half[0], p[1] - half[1]),
        ]

    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)

    def _to_world(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [
            (world_x_mm + c * x - s * y, world_y_mm + s * x + c * y)
            for (x, y) in pts
        ]

    if _profile_name(params) != "rectangular":
        notch_ring = _curved_notch_ring(params, n1, th)
    else:
        notch_ring = rect(n1, n2, nNotch)
    return {
        "outline": [
            _to_world(rect(n0, n1, nA)),       # lug A
            _to_world(notch_ring),             # compliant notch
            _to_world(rect(n2, n3, dperp)),    # lug B
        ],
        "holes": [],
    }


# ---------------------------------------------------------------------------
# Kinematic model (stub — PRBM preview)
# ---------------------------------------------------------------------------

def _kinematic(
    input_value_mm: float,
    params: dict[str, Any],
) -> dict[str, Any]:
    """PRBM preview: lug A is fixed; notch + lug B swing about the notch start (n1).

    The small flex angle is approximated as dphi = input_value / (La + Ln),
    where La = lug_length_mm and Ln = notch_length_mm.  This is a first-order
    pseudo-rigid-body estimate — sufficient for the canvas preview; the FE audit
    remains the source of truth for the real elastic shape.

    NOTE: the preview pivots at the notch START (n1), a first-order approximation.
    The FE co-rotational solve is the truth for the actual elastic shape.
    """
    rings = _geometry(params, 0.0, 0.0, 0.0)["outline"]   # [lugA, notch, lugB]
    n0, n1, n2, n3 = _key_points(params)
    La = float(params.get("lug_length_mm", 6.0))
    Ln = float(params.get("notch_length_mm", 3.0))
    dphi = float(input_value_mm) / max(La + Ln, 1e-6)     # small flex angle (rad)
    c, s = math.cos(dphi), math.sin(dphi)

    def rot_about_n1(ring):
        out = []
        for (x, y) in ring:
            dx, dy = x - n1[0], y - n1[1]
            out.append((n1[0] + c * dx - s * dy, n1[1] + s * dx + c * dy))
        return out

    deformed = [rings[0], rot_about_n1(rings[1]), rot_about_n1(rings[2])]  # lug A fixed
    return {
        "output_displacement_mm": float(input_value_mm),
        "parasitic_x_mm": 0.0,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": dphi,
        "deformed_outline_local": deformed,
    }


# ---------------------------------------------------------------------------
# Analysis model: two rigid lugs + compliant notch beam
# ---------------------------------------------------------------------------

#: Nominal in-plane width used for lug rigid-stub cross-section.
#: Matches the visual lug width W = max(3·t, 2.0) evaluated at default t=0.4
#: (i.e. 1.2 → falls to 2.0 minimum), so we pin this constant at 4.0 mm to
#: give a solid rigid reference without depending on a per-instance t value.
_LUG_WIDTH_MM = 4.0

#: Single source of truth for the attach binding (reviewer F1): region_id ->
#: (rigid_body_ref, FE reference-node suffix). BOTH the AttachableRegionSpec
#: declarations (their `rigid_body_ref`) AND the analysis attach handler (the node it
#: ties a snap point to) read this map, so the spec's `rigid_body_ref` invariant is
#: genuinely load-bearing — they cannot drift apart. node suffix "a" -> Lug A reference
#: node `<inst>::a` (port_a end); "b" -> Lug B reference node `<inst>::b` (port_b end).
_REGION_BINDING = {
    "input_lug": ("lug_a", "a"),
    "output_lug": ("lug_b", "b"),
}


def _analysis(
    params: dict[str, Any],
    world_x_mm: float = 0.0,
    world_y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    instance_id: str = "notch_hinge",
    extra_snap_points=(),
) -> NonlinearModelFragment:
    """Build solver-ready NonlinearModelFragment for the notch hinge.

    Two rigid lugs (rigid_stub elements) + n_seg compliant notch beams
    (blade elements) laid out in the rest-angle geometry.

    Rigid-stub section properties follow the same stiff-stub scheme as
    lever.py and rigid_link_straight.py:
        lug_A = _LUG_WIDTH_MM * oop * _RIGID_STIFFNESS_RATIO
        lug_I = (oop * _LUG_WIDTH_MM^3 / 12) * _RIGID_STIFFNESS_RATIO
    where oop = out_of_plane_thickness_mm.
    """
    E = material_E_mpa(params.get("material", "spring_steel"))
    n0, n1, n2, n3 = _key_points(params)
    profile = _profile_name(params)
    n_seg = _segment_count(params)
    t = float(params.get("notch_thickness_mm", 0.4))
    oop = float(params.get("out_of_plane_thickness_mm", 3.0))
    La = float(params.get("lug_length_mm", 6.0))

    # Compliant notch section
    notch_A = t * oop
    notch_I = oop * (t ** 3) / 12.0

    # Rigid lug section — ratio-tuned to the SOFT member (the notch waist),
    # not to the lug's own (already huge) section. The old scheme produced a
    # ~1e6:1 lug/waist inertia contrast and the CR line search diverged at the
    # FIRST load step on hand-built notch-hinge chains (Q-BLD-3) — the exact
    # failure mode of the M1.5 rigid-stub conditioning bug, with the same fix:
    # rigid means "1000x the compliant member it borders", which is rigid for
    # all physical purposes while keeping the system matrix solvable.
    lug_A = notch_A * _RIGID_STIFFNESS_RATIO
    lug_I = notch_I * _RIGID_STIFFNESS_RATIO

    theta_r = math.radians(rotation_deg)
    c, s = math.cos(theta_r), math.sin(theta_r)

    def tw(x: float, y: float) -> tuple[float, float]:
        return (world_x_mm + c * x - s * y, world_y_mm + s * x + c * y)

    nodes: list[NonlinearNode] = []
    elems: list[CorotationalBeamElement] = []

    # ------------------------------------------------------------------
    # Notch nodes (n_seg + 1 nodes from n1 to n2)
    # ------------------------------------------------------------------
    dx = (n2[0] - n1[0]) / n_seg
    dy = (n2[1] - n1[1]) / n_seg
    seg_len = math.hypot(dx, dy)
    notch_nodes: list[NonlinearNode] = []
    if profile != "rectangular":
        # Stepped variable-section neck (issue #23): each segment has the local thickness of the cut.
        # Same node / element names and roles as the uniform neck below.
        chain = stepped_chain(
            stepped_segments(_curved_profile(params), n_seg),
            tw(*n1), tw(*n2), E_mpa=E, depth_mm=oop, instance_id=instance_id)
        notch_nodes = list(chain.nodes)
        nodes.extend(chain.nodes)
        elems.extend(chain.elements)
    for i in range(n_seg + 1 if profile == "rectangular" else 0):
        wx, wy = tw(n1[0] + i * dx, n1[1] + i * dy)
        role = ("notch_start" if i == 0 else
                "notch_end" if i == n_seg else
                "notch_interior")
        nn = NonlinearNode(
            name=namespace(instance_id, f"k{i}"),
            x_mm=wx, y_mm=wy, role=role, fixed=False,
        )
        notch_nodes.append(nn)
        nodes.append(nn)

    # Notch beam elements (compliant blade)
    for i in range(n_seg if profile == "rectangular" else 0):
        elems.append(CorotationalBeamElement(
            name=namespace(instance_id, f"ke{i}"),
            node_a=notch_nodes[i].name,
            node_b=notch_nodes[i + 1].name,
            E_mpa=E,
            area_mm2=notch_A,
            inertia_mm4=notch_I,
            length_mm=seg_len,
            family="blade",
            blade_count=1,
        ))

    # ------------------------------------------------------------------
    # Lug A: rigid stub from port_a (n0) to notch_start (n1)
    # ------------------------------------------------------------------
    a_wx, a_wy = tw(*n0)
    a_node = NonlinearNode(
        name=namespace(instance_id, "a"),
        x_mm=a_wx, y_mm=a_wy, role="port_a", fixed=False,
    )
    nodes.append(a_node)
    elems.append(CorotationalBeamElement(
        name=namespace(instance_id, "lugA"),
        node_a=a_node.name,
        node_b=notch_nodes[0].name,
        E_mpa=E,
        area_mm2=lug_A,
        inertia_mm4=lug_I,
        length_mm=La,
        family="rigid_stub",
        blade_count=1,
    ))

    # ------------------------------------------------------------------
    # Lug B: rigid stub from notch_end (n2) to port_b (n3)
    # ------------------------------------------------------------------
    b_wx, b_wy = tw(*n3)
    b_node = NonlinearNode(
        name=namespace(instance_id, "b"),
        x_mm=b_wx, y_mm=b_wy, role="port_b", fixed=False,
    )
    nodes.append(b_node)
    elems.append(CorotationalBeamElement(
        name=namespace(instance_id, "lugB"),
        node_a=notch_nodes[-1].name,
        node_b=b_node.name,
        E_mpa=E,
        area_mm2=lug_A,
        inertia_mm4=lug_I,
        length_mm=La,
        family="rigid_stub",
        blade_count=1,
    ))

    # --- Region attach handler (primitive-owned). A user snap point with
    #     region_id=R becomes a real FE node tied to R's rigid lug via a rigid_stub
    #     (the _RIGID_STIFFNESS_RATIO scheme already used by the lugs; the labeled V1
    #     approximation). region_id maps to the lug's reference node here — the single
    #     place this primitive decides "which lug." Unknown/missing region_id is
    #     REJECTED (not silently dropped), per the trust contract. ---
    terminals_list = [
        PortTerminal("port_a", a_node.name, a_wx, a_wy),
        PortTerminal("port_b", b_node.name, b_wx, b_wy),
    ]
    for sp in extra_snap_points:
        rid = sp.get("region_id")
        if rid not in _REGION_BINDING:
            raise ValueError(
                f"notch_hinge snap point {sp.get('id')!r} has region_id={rid!r}; "
                f"expected one of {sorted(_REGION_BINDING)} — cannot lower to an FE attachment"
            )
        # The region's rigid_body_ref (via _REGION_BINDING) decides which lug node the
        # snap point ties to — the same map the AttachableRegionSpec reads, so UI region,
        # connectivity, and FE all bind to ONE pad.
        _rigid_body_ref, _node_suffix = _REGION_BINDING[rid]
        ref_name = namespace(instance_id, _node_suffix)
        ref_node = next(n for n in nodes if n.name == ref_name)
        sid = str(sp["id"])
        sx, sy = tw(float(sp["local_x_mm"]), float(sp["local_y_mm"]))
        if math.hypot(sx - ref_node.x_mm, sy - ref_node.y_mm) < 1e-6:
            terminals_list.append(PortTerminal(sid, ref_name, sx, sy))
            continue
        snode = NonlinearNode(name=namespace(instance_id, sid), x_mm=sx, y_mm=sy,
                              role="connector", fixed=False)
        nodes.append(snode)
        elems.append(CorotationalBeamElement(
            name=namespace(instance_id, f"spoke_{sid}"),
            node_a=ref_name, node_b=snode.name,
            E_mpa=E, area_mm2=lug_A, inertia_mm4=lug_I,
            length_mm=max(math.hypot(sx - ref_node.x_mm, sy - ref_node.y_mm), 0.01),
            family="rigid_stub", blade_count=1))
        terminals_list.append(PortTerminal(sid, snode.name, sx, sy))
    terminals = tuple(terminals_list)
    return NonlinearModelFragment(
        instance_id=instance_id,
        nodes=tuple(nodes),
        elements=tuple(elems),
        port_terminals=terminals,
        motion_transforms=(),
        notes=(),
    )


# ---------------------------------------------------------------------------
# Audit model: stub
# ---------------------------------------------------------------------------

def _audit(
    params: dict[str, Any],
    *,
    target_output_stroke_mm: float | None = None,
) -> dict[str, Any]:
    """Run a real finite-stroke audit for a single notch hinge in isolation.

    BCs:
    - port_a node: clamp all 3 DOFs.
    - Load: unit moment (Mz) at port_b node.
    - Input and output DOF: port_b rz (DOF index 2).

    Driving a MOMENT rather than a transverse force ensures the notch
    FLEXES regardless of rest_angle_deg.  A world-y force is AXIAL when
    the hinge is near ±90° and barely flexes the notch (false-pass "stress-mode
    leak" anti-pattern).  A moment always bends the notch; the achieved
    rotation and in-plane bending stress are consistent across all rest angles.

    target_output_stroke_mm: target rotation in **radians** (≈ 1.72° at the
    default 0.03 rad).  The field name "stroke_mm" is an established quirk of
    verify_finite_stroke's API — for rz DOFs the value is dimensionless (rad).

    Gate: converged AND bending_stress_proxy_in_plane_mpa < material yield.
    (No signed-ratio check — this is a rotary joint, not an amplifier.)
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    # Default target rotation: 0.03 rad ≈ 1.72°.
    # The "stroke_mm" field name is the established API quirk; for rz DOFs the
    # value is a rotation in radians, not a linear displacement.
    if target_output_stroke_mm is None:
        target_output_stroke_mm = 0.03

    try:
        frag = _analysis(params, world_x_mm=0.0, world_y_mm=0.0, instance_id="notch_hinge_audit")

        # Locate port nodes by port_id.
        term = {t.port_id: t.node_name for t in frag.port_terminals}
        a = term["port_a"]
        b = term["port_b"]

        model = NonlinearModel(
            nodes=frag.nodes,
            elements=frag.elements,
            input_port=b,
            output_port=b,
            motion_transforms=(),
            witness_motion_transforms=(),
            mode="parametric",
            model_warnings=(),
        )

        # Clamp port_a completely (all 3 DOFs: x, y, rotation).
        fixed_dofs = [(a, 0), (a, 1), (a, 2)]
        # Unit moment at port_b — drives real flexure at every rest angle.
        base_loads = {b: (0.0, 0.0, 1.0)}

        result = verify_finite_stroke(
            model,
            input_dof=(b, 2),
            output_dof=(b, 2),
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

    profile = _profile_name(params)
    profile_fields: dict[str, Any] = {"profile": profile}
    if profile == "circular":
        prof = _circular_profile(params)
        rt = prof.radius / prof.min_thickness
        lo, hi = CIRCULAR_VALIDATED_R_OVER_T
        profile_fields.update({
            "notch_radius_mm": prof.radius,
            "radius_to_thickness": rt,
            "profile_in_validated_range": lo <= rt <= hi,
            "profile_note": (
                f"Circular notch, stepped beam model: within 5 % of plate FEA for {lo:g} <= r/t <= {hi:g}; "
                "below that range the beam model is too stiff (about 19 % at r/t = 1). The stress proxy "
                "uses the neck thickness without a stress-concentration factor."),
        })
    elif profile == "parabolic":
        parabola = _parabolic_profile(params)
        profile_fields.update({
            "parabolic_depth_mm": parabola.cut_depth_mm,
            "depth_to_thickness": parabola.cut_depth_mm / parabola.min_thickness,
            "profile_in_validated_range": None,
            "profile_note": (
                "Experimental parabolic notch. No validated range exists for this beam "
                "model. The stress proxy omits stress concentration."
            ),
        })
    elif profile == "elliptical":
        ellipse = _elliptical_profile(params)
        profile_fields.update({
            "ellipse_depth_mm": ellipse.radial_radius,
            "axial_to_radial_ratio": ellipse.axial_radius / ellipse.radial_radius,
            "depth_to_thickness": ellipse.radial_radius / ellipse.min_thickness,
            "profile_in_validated_range": None,
            "profile_note": (
                "Experimental elliptical notch. Only four of ten simulated plate specimens "
                "met the 5% compliance criterion. No validated range exists for this rigid-lug "
                "model. The stress proxy omits stress concentration."
            ),
        })
    return {
        "available": True,
        "tier": "live FE (V1)",
        **strength_verdict(params, result, float(target_output_stroke_mm)),
        "converged": bool(result.converged),
        **profile_fields,
        "n_seg": _segment_count(params),
        "target_output_stroke_mm": float(target_output_stroke_mm),
        "actual_output_stroke_mm": float(result.final_output_stroke_mm),
        "max_abs_element_rotation_rad": float(result.max_abs_element_rotation_rad),
        "bending_stress_proxy_in_plane_mpa": float(result.bending_stress_proxy_in_plane_mpa),
        "stress_proxy_mpa": float(result.stress_proxy_mpa),
        "note": (
            "Hinge isolation audit: port_a clamped 3 DOFs, unit moment on port_b rz; "
            "gate = converged + bending_stress_proxy_in_plane_mpa < material yield. "
            "Moment drive measures real flexure identically across all rest_angle_deg values."
        ),
    }


# ---------------------------------------------------------------------------
# Register models
# ---------------------------------------------------------------------------

register_model("notch_hinge.port.port_a", _port_a_pos)
register_model("notch_hinge.port.port_b", _port_b_pos)
register_model("notch_hinge.geometry", _geometry)
register_model("notch_hinge.kinematic", _kinematic)
register_model("notch_hinge.analysis", _analysis)
register_model("notch_hinge.audit", _audit)


def _lug_region_poly(p0, p1):
    """Rectangle hull around the lug segment p0->p1 (local coords), widened by half
    the lug width. UI hover-highlight + hit-testing only."""
    hw = _LUG_WIDTH_MM / 2.0
    (x0, y0), (x1, y1) = p0, p1
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / L, dx / L
    return [
        (x0 + nx * hw, y0 + ny * hw), (x1 + nx * hw, y1 + ny * hw),
        (x1 - nx * hw, y1 - ny * hw), (x0 - nx * hw, y0 - ny * hw),
        (x0 + nx * hw, y0 + ny * hw),
    ]

def _region_input_lug(params):     # Lug A spans n0 (port_a) -> n1 (notch start)
    n0, n1, _n2, _n3 = _key_points(params)
    return _lug_region_poly(n0, n1)

def _region_output_lug(params):    # Lug B spans n2 (notch end) -> n3 (port_b)
    _n0, _n1, n2, n3 = _key_points(params)
    return _lug_region_poly(n2, n3)

register_model("notch_hinge.region.input_lug", _region_input_lug)
register_model("notch_hinge.region.output_lug", _region_output_lug)


# ---------------------------------------------------------------------------
# Catalog entry
# ---------------------------------------------------------------------------

_ENTRY = ModuleCatalogEntry(
    id="notch_hinge",
    display_name="Notch hinge (rotary flexure joint)",
    family="notch_hinge",
    validation_tier="refined",
    manufacturing_tier="clear",
    caveat_class="none",
    caveat_message="",
    evidence_summary=(
        "Rotary flexure joint: two rigid lugs joined by a thin compliant notch "
        "(co-rotational blade beam). Configurable rest angle = the zero-stress "
        "fabricated geometry. Audit clamps port_a and drives port_b via "
        "verify_finite_stroke; gate = convergence + bounded notch stress."
    ),
    schematic_svg_path=None,
    parameters=(
        ParameterSpec(
            name="notch_thickness_mm",
            label="Notch thickness",
            units="mm",
            default=0.4,
            min=0.1,
            max=2.0,
            validated_band=(0.2, 1.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="notch_length_mm",
            label="Notch length",
            units="mm",
            default=3.0,
            min=0.5,
            max=20.0,
            validated_band=(1.0, 10.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="lug_length_mm",
            label="Lug length",
            units="mm",
            default=6.0,
            min=1.0,
            max=60.0,
            validated_band=(2.0, 40.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="rest_angle_deg",
            label="Rest angle",
            units="deg",
            default=0.0,
            min=-90.0,
            max=90.0,
            validated_band=(-60.0, 60.0),
            seed_ticks=(0.0,),
        ),
        ParameterSpec(
            name="out_of_plane_thickness_mm",
            label="Plate thickness",
            units="mm",
            default=3.0,
            min=0.5,
            max=20.0,
            validated_band=(1.0, 10.0),
            seed_ticks=(),
        ),
        ParameterSpec(
            name="fillet_radius_mm",
            label="Notch fillet",
            units="mm",
            default=0.3,
            min=0.0,
            max=2.0,
            validated_band=(0.1, 1.0),
            seed_ticks=(),
        ),
    ),
    ports=(
        PortSpec(
            id="port_a",
            role="mount",
            dof_axis_local="fixed",
            allowed_connection_roles=("output", "mount"),
            local_position_model="notch_hinge.port.port_a",
            groundable=True,
            display_name="side A (lug A)",
        ),
        PortSpec(
            id="port_b",
            role="output",
            dof_axis_local="tx_ty",
            allowed_connection_roles=("input", "mount"),
            local_position_model="notch_hinge.port.port_b",
            sign_convention="+",
            display_name="side B (lug B, rotates)",
        ),
    ),
    geometry_model="notch_hinge.geometry",
    analysis_model="notch_hinge.analysis",
    kinematic_model="notch_hinge.kinematic",
    audit_model="notch_hinge.audit",
    attachable_regions=(
        AttachableRegionSpec(
            id="input_lug", display_name="Input lug",
            region_geometry_model="notch_hinge.region.input_lug",
            rigid_body_ref=_REGION_BINDING["input_lug"][0],   # load-bearing: same map the handler binds
            connects_to_ports=("port_a",), role_hint="generic",
        ),
        AttachableRegionSpec(
            id="output_lug", display_name="Output lug",
            region_geometry_model="notch_hinge.region.output_lug",
            rigid_body_ref=_REGION_BINDING["output_lug"][0],
            connects_to_ports=("port_b",), role_hint="generic",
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
