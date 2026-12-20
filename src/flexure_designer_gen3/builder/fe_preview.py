"""FE-solve-driven preview: drive the canvas animation from the real linear FE solve.

Generic CHORD-BASED phase (spec 2026-06-02): each outline point rides with its
nearest OWNED element's rigid-body chord transform (endpoint translation + chord
rotation). Rigid bodies rotate; compliant beams bend piecewise. This is a
visualization of the solved field, NOT a nodal-rotation/stress/curvature field.
"""
from __future__ import annotations

import inspect
import math
from typing import Any

from flexure_designer_gen3.builder.connectivity import build_connectivity_graph, check_port_connectivity
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.materials import material_props
from flexure_designer_gen3.builder.registry import resolve_model, MODULE_REGISTRY
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# Stress reference values for spring steel (the default / primary material).
# Sourced from the materials registry so they stay in sync.
_SPRING_STEEL = material_props("spring_steel")
_STRESS_REF = {
    "yield_mpa": _SPRING_STEEL.yield_mpa,
    "fatigue_50pct_mpa": _SPRING_STEEL.fatigue_50pct_mpa,
}


def _stress_ref(comp) -> dict:
    """The preview's colour reference. With a user-supplied material (issue #45) it is the
    audit's stress limit, None when no strength was given, and no fatigue value."""
    from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa  # noqa: PLC0415
    from flexure_designer_gen3.builder.materials import uses_user_material  # noqa: PLC0415
    if not uses_user_material(comp):
        return _STRESS_REF
    return {"yield_mpa": _stress_ceiling_mpa(comp), "fatigue_50pct_mpa": None,
            "user_supplied": True}


# Modules whose meaningful output is a ROTATION (angle), not a translation. The
# frontend reads `output_is_rotary` to show OUTPUT as an angle + drop the
# meaningless translation "gain ×" (UX reality pass P0-B). Extend as rotary
# primitives are added.
ROTARY_MODULE_IDS = {"notch_hinge"}


def _placement_only_issues(comp):
    """The same blocking-connectivity issues that make audit_composition placement-only.

    audit_composition reaches "placement-only" only when:
      - comp.modules is non-empty (otherwise badge = "unchecked"), AND
      - the broad issues list (envelope, mount, input anchor, PRBM chain,
        out-of-band params) is EMPTY, AND
      - connectivity_issues (from check_port_connectivity) is NON-EMPTY.

    This helper returns only the connectivity_issues — it does NOT replicate the
    broader issues check.  The caller must gate on this AFTER confirming that
    no composition-level hard issues exist; those would result in badge="failed",
    not "placement-only".

    For the purpose of the FE-preview trust contract we use a conservative
    superset: treat any connectivity issue OR any hard composition issue
    (no mount anchor, no input anchor) as blocking.  This matches the audit's
    guarantee: if the audit cannot reach "preview-valid", fe_preview won't
    attempt a solve.
    """
    if not comp.modules:
        return ["No modules placed."]
    graph = build_connectivity_graph(comp)
    issues, _warnings = check_port_connectivity(comp, graph)
    return issues


def _design_caveat_issues(comp) -> list[str]:
    """Cheap design checks mirroring audit_composition's broad (non-FE) issues.

    These are the same checks that make audit_composition emit badge="failed"
    (out-of-band params, envelope overflow).  Replicated here so the FE-preview
    badge stays non-green whenever the full audit would not be "preview-valid".

    Deliberately EXCLUDES the coupled CR solve — the preview must stay fast.
    Mirrors audit.py: _check_envelope_containment + the per-module validated_band
    loop in _audit_module.
    """
    issues: list[str] = []

    # --- Envelope containment (mirrors audit._check_envelope_containment) ---
    for mi in comp.modules:
        if mi.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[mi.module_id]
        try:
            gfn = resolve_model(entry.geometry_model)
            _gkw: dict = {"rotation_deg": float(getattr(mi, "rotation_deg", 0.0) or 0.0)}
            if "mirror_x" in inspect.signature(gfn).parameters:
                _gkw["mirror_x"] = bool(getattr(mi, "mirror_x", False))
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm, **_gkw)
        except Exception:
            continue
        broken = False
        for ring in (polys.get("outline", []) + polys.get("holes", [])):
            for x, y in ring:
                if not (0 <= x <= comp.envelope.width_mm and 0 <= y <= comp.envelope.height_mm):
                    issues.append(
                        f"{mi.instance_id}: point ({x:.1f}, {y:.1f}) outside "
                        f"envelope {comp.envelope.width_mm:.0f}×{comp.envelope.height_mm:.0f}"
                    )
                    broken = True
                    break
            if broken:
                break

    # --- Per-parameter validated_band check (mirrors audit._audit_module) ---
    for mi in comp.modules:
        if mi.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[mi.module_id]
        for p in entry.parameters:
            val = mi.parameters.get(p.name, p.default) if mi.parameters else p.default
            lo, hi = p.validated_band
            if not (lo <= val <= hi):
                issues.append(
                    f"{mi.instance_id}: {p.name}={val} outside validated band [{lo}, {hi}]"
                )

    return issues


def _dist_point_to_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _chord_transform(owned_elements, node_rest, node_disp):
    """Build the chord-based point transform for ONE module's owned elements.

    Returns ``transform_point(px, py) -> (deformed_x, deformed_y)`` mapping any
    world point by its nearest owned element's rigid-body chord transform
    (endpoint translation + chord rotation), or ``None`` when the module owns no
    FE element (a genuinely static / fully-fused stub — callers leave such points
    at rest).  Shared by the outline deformer AND the port-dot deformer so port
    markers ride the SAME field as the outline (reviewer P2).

    owned_elements: list of (elem_name, node_a, node_b) owned by THIS module
        (grouped by element.name prefix upstream).
    node_rest: {node_name: (x, y)} rest world coords.
    node_disp: {node_name: (ux, uy)} SCALED solved displacement.
    """
    elems = []
    for (_name, na, nb) in owned_elements:
        if na not in node_rest or nb not in node_rest:
            continue
        ax, ay = node_rest[na]
        bx, by = node_rest[nb]
        uax, uay = node_disp.get(na, (0.0, 0.0))
        ubx, uby = node_disp.get(nb, (0.0, 0.0))
        adx, ady = ax + uax, ay + uay
        bdx, bdy = bx + ubx, by + uby
        dtheta = math.atan2(bdy - ady, bdx - adx) - math.atan2(by - ay, bx - ax)
        elems.append((ax, ay, bx, by, adx, ady, math.cos(dtheta), math.sin(dtheta)))
    if not elems:
        return None

    def transform_point(px, py):
        ax, ay, _bx, _by, adx, ady, c, s = min(
            elems, key=lambda e: _dist_point_to_segment(px, py, e[0], e[1], e[2], e[3])
        )
        rx, ry = px - ax, py - ay
        # ABSOLUTE deformed world position (deformed_outline_world is absolute, not a delta).
        return (adx + c * rx - s * ry, ady + s * rx + c * ry)

    return transform_point


def deform_outline_chord_based(rings, owned_elements, node_rest, node_disp):
    """Deform `rings` (world coords) by the solved field, chord-based.

    rings: list of rings; each ring a list of (x, y) world points (rest).
    owned_elements: list of (elem_name, node_a, node_b) owned by THIS module.
    node_rest / node_disp: see ``_chord_transform``.
    Returns: deformed rings (same nesting).
    """
    tf = _chord_transform(owned_elements, node_rest, node_disp)
    if tf is None:
        # No owned elements: module has no FE representation (e.g. pure rigid / static stub);
        # return outline at rest — correct behaviour for a genuinely static module.
        return [list(r) for r in rings]
    return [[tf(x, y) for (x, y) in ring] for ring in rings]


def _prbm_fallback(comp, input_stroke_mm, reason):
    """Degrade to a PRBM kinematic preview, clearly labeled as a fallback.

    This is NEVER ``preview-valid``: reviewer P2 requires a non-green badge and
    an explicit failure_reason so the frontend can show a warning.  The PRBM
    result is a visual aid only.
    """
    from flexure_designer_gen3 import server as _server   # lazy: avoid import cycle
    try:
        prbm = _server.builder_prbm({
            "composition": _server._builder_comp_to_dict(comp),
            "input_stroke_mm": float(input_stroke_mm),
        })
    except Exception as e:                  # PRBM itself failed: degrade to empty, still labeled
        prbm = {"per_module": []}
        reason = f"{reason}; prbm also failed: {type(e).__name__}: {e}"
    prbm["preview_model"] = "prbm_fallback"
    prbm["audit_badge"] = "preview-fallback"     # reviewer P2: never preview-valid
    prbm["failure_reason"] = reason
    prbm.setdefault("elements", [])
    prbm["stress_ref"] = _stress_ref(comp)
    return prbm


def _port_positions_for_module(m) -> list[dict]:
    """Compute REST world-frame port positions for a module instance.

    Mirrors builder_prbm's port_positions construction in server.py:
    resolve each catalog port's local_position_model at the instance params,
    rotate by rotation_deg, translate by (x_mm, y_mm).  REST positions suffice
    for connection coincidence detection; no FE displacement applied here.

    Threads ``mirror_x`` to the local_position_model when the function declares
    the parameter (only asymmetric modules like the lever need it; symmetric
    modules' port fns do not declare it and are unaffected).
    """
    if m.module_id not in MODULE_REGISTRY:
        return []
    entry = MODULE_REGISTRY[m.module_id]
    m_x = float(m.x_mm)
    m_y = float(m.y_mm)
    rot = float(getattr(m, "rotation_deg", 0.0) or 0.0)
    c = math.cos(math.radians(rot))
    s = math.sin(math.radians(rot))
    _mirror_x = bool(getattr(m, "mirror_x", False))
    positions: list[dict] = []
    for _port in entry.ports:
        try:
            _lpfn = resolve_model(_port.local_position_model)
            _lkw: dict = {}
            if "mirror_x" in inspect.signature(_lpfn).parameters:
                _lkw["mirror_x"] = _mirror_x
            _lx, _ly = _lpfn(m.parameters or {}, **_lkw)
            _wx = m_x + c * _lx - s * _ly
            _wy = m_y + s * _lx + c * _ly
            _role = _port.role.value if hasattr(_port.role, "value") else _port.role
            positions.append({
                "port_id": _port.id,
                "role": _role,
                "world_x_mm": _wx,
                "world_y_mm": _wy,
                "is_extra": False,
            })
        except Exception:
            pass
    # Extra user-defined snap points (mirrors server.py).
    for _sp in getattr(m, "extra_snap_points", ()):
        try:
            _lx2 = float(_sp["local_x_mm"])
            _ly2 = float(_sp["local_y_mm"])
            _wx2 = m_x + c * _lx2 - s * _ly2
            _wy2 = m_y + s * _lx2 + c * _ly2
            positions.append({
                "port_id": _sp["id"],
                "role": "output",
                "world_x_mm": _wx2,
                "world_y_mm": _wy2,
                "is_extra": True,
            })
        except Exception:
            pass
    return positions


def fe_preview(comp, input_stroke_mm: float) -> dict:
    """Drive the canvas preview from the real linear FE solve.

    Returns the same ``per_module[].deformed_outline_world`` shape as
    ``/api/builder/prbm`` so the frontend is a drop-in replacement.

    Trust-contract preflight: if the composition has connectivity issues that
    would make audit_composition report "placement-only", bail immediately to a
    placement-only response — never attempt a solve on an unresolved composition.
    The connectivity preflight is wrapped in a try/except so a malformed-but-
    parseable composition cannot 500 the slider endpoint; unexpected errors
    are returned as placement-only with the exception as failure_reason.

    If the FE solve itself raises (e.g. singular matrix, missing DOF), degrades
    to a PRBM kinematic fallback labeled ``preview_model="prbm_fallback"`` with
    ``audit_badge="preview-fallback"`` — never silently presenting a failed solve
    as a valid FE preview (reviewer P2).

    Badge trust contract (C1):
      - ``audit_badge="preview-valid"``  iff the solve succeeded AND no broad
        design issues (envelope overflow / out-of-band params) exist.
      - ``audit_badge="preview-caveat"`` when the solve succeeded but broad
        design issues exist — the linear FE animation IS valid and useful, but
        the design is out-of-band so we must not show green.
    """
    input_stroke_mm = float(input_stroke_mm)

    # --- Connectivity preflight (N4: wrapped so malformed comp can't 500) ---
    try:
        issues = _placement_only_issues(comp)
    except Exception as e:
        return {
            "preview_model": "placement-only",
            "audit_badge": "placement-only",
            "input_stroke_mm": input_stroke_mm,
            "per_module": [], "warnings": [],
            "failure_reason": f"connectivity preflight error: {type(e).__name__}: {e}",
            "scale_factor": 0.0, "achieved_input_stroke_mm": 0.0,
            "output_displacement_mm": 0.0, "input_node": None, "output_node": None,
            "elements": [], "stress_ref": _STRESS_REF,
        }
    if issues:
        return {
            "preview_model": "placement-only",
            "audit_badge": "placement-only",
            "input_stroke_mm": input_stroke_mm,
            "per_module": [], "warnings": list(issues),
            "failure_reason": issues[0],
            "scale_factor": 0.0, "achieved_input_stroke_mm": 0.0,
            "output_displacement_mm": 0.0, "input_node": None, "output_node": None,
            "elements": [], "stress_ref": _STRESS_REF,
        }

    try:
        lowered = lower_composition_to_model(comp)
        model = lowered.model
        in_node, in_idx = lowered.input_dof
        out_node, out_idx = lowered.output_dof

        res = solve_linear_frame(model, loads=lowered.base_loads, fixed_dofs=lowered.fixed_dofs)
        disp, dof_map = res.displacements_mm, res.dof_map

        u_in = float(disp[dof_map[in_node][in_idx]])

        warnings: list[str] = []

        # --- I3: u_in ≈ 0 → caveat, not silent green zero-motion ---
        if abs(u_in) <= 1e-12:
            scale = 0.0
            warnings.append(
                "input DOF did not respond to the unit load — preview is frozen"
            )
        else:
            scale = input_stroke_mm / u_in

        node_rest = {n.name: (float(n.x_mm), float(n.y_mm)) for n in model.nodes}
        node_disp = {
            name: (float(disp[idx[0]]) * scale, float(disp[idx[1]]) * scale)
            for name, idx in dof_map.items()
        }
        # Scaled rotation DOF for each node (radians, scaled by same factor as translations).
        node_rot_scaled = {
            name: float(disp[idx[2]]) * scale
            for name, idx in dof_map.items()
        }

        # --- Per-element stress + geometry payload (rigid stubs excluded) ---
        elements_payload: list[dict] = []
        for e in model.elements:
            # Exclude rigid stubs — their synthetic A/I are 1000× blade, so
            # stress values are meaningless (same criterion as deformation_export.py).
            if e.family == "rigid_stub":
                continue
            A = e.area_mm2
            I = e.inertia_mm4
            if A <= 0.0:
                continue
            # In-plane thickness: t = sqrt(12 * I / A)
            t_mm_val = math.sqrt(12.0 * I / A)
            if t_mm_val <= 0.0:
                continue
            # Rest world coords
            ax, ay = node_rest.get(e.node_a, (0.0, 0.0))
            bx, by = node_rest.get(e.node_b, (0.0, 0.0))
            # Geometric rest length (use element's stored length_mm as authoritative;
            # guard against zero-length degenerate elements).
            L = float(e.length_mm)
            if L <= 0.0:
                # Fallback to geometric distance in case length_mm is unset/zero.
                L = math.hypot(bx - ax, by - ay)
            if L <= 0.0:
                continue
            # Displacements at the requested stroke
            dax, day = node_disp.get(e.node_a, (0.0, 0.0))
            dbx, dby = node_disp.get(e.node_b, (0.0, 0.0))
            # Rotation DOFs at the requested stroke
            theta_a = node_rot_scaled.get(e.node_a, 0.0)
            theta_b = node_rot_scaled.get(e.node_b, 0.0)
            # Rest element axis unit vector
            ex_ax = (bx - ax) / L
            ey_ax = (by - ay) / L
            # Axial elongation = (db - da) projected onto rest axis
            rel_dx = dbx - dax
            rel_dy = dby - day
            axial_elong = rel_dx * ex_ax + rel_dy * ey_ax
            # Bending: E * (t/2) * |theta_b - theta_a| / L
            bending_mpa = e.E_mpa * (t_mm_val / 2.0) * abs(theta_b - theta_a) / L
            # Axial: E * |elongation| / L
            axial_mpa = e.E_mpa * abs(axial_elong) / L
            stress_val = bending_mpa + axial_mpa
            # Guard against non-finite values (e.g. degenerate geometry).
            if not math.isfinite(stress_val) or stress_val < 0.0:
                continue
            instance_id = e.name.split("::")[0]
            elements_payload.append({
                "instance_id": instance_id,
                "a": [ax, ay],
                "b": [bx, by],
                "da": [dax, day],
                "db": [dbx, dby],
                "t_mm": t_mm_val,
                "stress_mpa": stress_val,
            })

        per_module = []
        for m in comp.modules:
            if m.module_id not in MODULE_REGISTRY:
                continue
            owned = [(e.name, e.node_a, e.node_b) for e in model.elements
                     if e.name.startswith(f"{m.instance_id}::")]
            entry = MODULE_REGISTRY[m.module_id]
            _gfn = resolve_model(entry.geometry_model)
            _gkw2: dict = {
                "rotation_deg": float(getattr(m, "rotation_deg", 0.0) or 0.0),
            }
            if "mirror_x" in inspect.signature(_gfn).parameters:
                _gkw2["mirror_x"] = bool(getattr(m, "mirror_x", False))
            rings = _gfn(m.parameters or {}, float(m.x_mm), float(m.y_mm), **_gkw2)["outline"]
            tf = _chord_transform(owned, node_rest, node_disp)
            deformed = ([[tf(x, y) for (x, y) in ring] for ring in rings]
                        if tf is not None else [list(r) for r in rings])
            # I2: rest port_positions (world_x/y_mm) drive renderConnections() weld
            # detection — welds are coincident AT REST, so deforming them would let the
            # piecewise field drift welded ports apart and blank the panel.
            # P2: ALSO ride each port dot on the SAME chord field as the outline via
            # deformed_x/y_mm so canvas markers track the deformation instead of staying
            # pinned at the undeformed position.
            ports = _port_positions_for_module(m)
            if tf is not None:
                for p in ports:
                    p["deformed_x_mm"], p["deformed_y_mm"] = tf(p["world_x_mm"], p["world_y_mm"])
            material = None
            if m.module_id == "cross_spring_pivot":
                from .pivot_preview import pivot_preview

                material = pivot_preview(m, owned, node_rest, node_disp, node_rot_scaled)
            per_module.append({
                **({"material_preview": material} if material else {}),
                "instance_id": m.instance_id, "module_id": m.module_id,
                "deformed_outline_world": deformed,
                "port_positions": ports,
                "world_offset_x_mm": 0.0,
                "world_offset_y_mm": 0.0,
            })

        out_disp = float(disp[dof_map[out_node][out_idx]]) * scale
        gain = (out_disp / input_stroke_mm) if abs(input_stroke_mm) > 1e-12 else None

        # P1: parasitic = the output node's OFF-axis SOLVED translation (scaled),
        # not a hard-coded zero.  out_idx 0=x-primary, 1=y-primary, 2=rotational.
        o_ux = float(disp[dof_map[out_node][0]]) * scale
        o_uy = float(disp[dof_map[out_node][1]]) * scale
        o_th = float(disp[dof_map[out_node][2]]) * scale
        if out_idx == 0:        # x is the intended axis → y is the parasitic component
            parasitic_x_mm, parasitic_y_mm = 0.0, o_uy
        elif out_idx == 1:      # y is the intended axis → x is the parasitic component
            parasitic_x_mm, parasitic_y_mm = o_ux, 0.0
        else:                   # rotational output → both translations are parasitic tip motion
            parasitic_x_mm, parasitic_y_mm = o_ux, o_uy

        # P0-B: is the output a rotary joint? (its meaningful output is an angle,
        # not the tip translation the lowering happens to pick as output_dof). Keyed
        # off the module that owns the output node, e.g. "hinge::b" → instance "hinge".
        out_inst_id = out_node.split("::")[0] if out_node else None
        out_module_id = next(
            (m.module_id for m in comp.modules if m.instance_id == out_inst_id), None
        )
        output_is_rotary = out_module_id in ROTARY_MODULE_IDS

        # --- C1: badge is non-green when broad design issues exist ---
        caveat_issues = _design_caveat_issues(comp)
        if caveat_issues or abs(u_in) <= 1e-12:
            audit_badge = "preview-caveat"
            warnings.extend(caveat_issues)
        else:
            audit_badge = "preview-valid"

        return {
            "preview_model": "linear_fe",
            "audit_badge": audit_badge,
            "input_stroke_mm": input_stroke_mm,
            "input_node": in_node, "output_node": out_node,
            "scale_factor": scale,
            "achieved_input_stroke_mm": float(disp[dof_map[in_node][in_idx]]) * scale,
            "output_displacement_mm": out_disp,
            # Drop-in parity with /api/builder/prbm so the frontend #stats strip
            # works unchanged when pointed at /api/builder/fe_preview.
            "gain_output_over_input": gain,
            "parasitic_x_mm": parasitic_x_mm,
            "parasitic_y_mm": parasitic_y_mm,
            "output_rotation_rad": o_th,
            "output_is_rotary": output_is_rotary,
            "per_module": per_module,
            "warnings": warnings, "failure_reason": None,
            "elements": elements_payload,
            "stress_ref": _stress_ref(comp),
        }
    except Exception as e:
        return _prbm_fallback(comp, input_stroke_mm, f"{type(e).__name__}: {e}")
