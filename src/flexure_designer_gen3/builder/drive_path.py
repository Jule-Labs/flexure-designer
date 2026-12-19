"""Force-aware drive path for the builder's input slider.

``compute_drive_path(comp)`` traces a single-input flexure from rest through its drive
range and returns an ordered list of samples — displacement, drive force, average and max
member bending stress, and deformed beam geometry at each step — that the UI's "force feel"
slider scrubs (warped by resisting work so the feel follows the physics).

It uses the same Crisfield arc-length continuation as the bistable verifier (which traces
both monotonic ramps AND snap-through past limit points), then computes per-step member
bending stress with :func:`sample_element_stresses`. For a toggle, the slider follows the
equilibrium path to the second zero-load crossing. It does not simulate dynamic
capture or test the stability of that crossing.

FIDELITY: BEAM / co-rotational arc-length only (the realised-FEA oracle is LINEAR and cannot
see snap-through). The bending stress is the beam proxy, restricted to flexure (``blade``)
members — rigid couplers/islands are excluded. Fail-closed: no input / multiple inputs /
non-convergence return ``samples=[]`` with a note, never raise.

Design spec: docs/superpowers/specs/2026-06-18-force-aware-drive-design.md.
"""
from __future__ import annotations

from typing import Any

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_bistable_stroke import verify_bistable_response
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

# Spring-steel yield (MPa) — matches the validation card's "<1500 yield" tint reference.
_YIELD_MPA = 1500.0
# Families that are NOT flexure members (rigid transmission) — excluded from the stress
# average so the "feel" reflects the bending blades, not the by-design rigid couplers.
_RIGID_FAMILY_PREFIXES = ("rigid",)


def _axis_vector(dof_idx: int, sign: float) -> tuple[float, float, float]:
    """Unit reference load on the input DOF (dof_idx 0=ux, 1=uy; moment 2 driven as uy)."""
    if dof_idx == 0:
        return (sign, 0.0, 0.0)
    return (0.0, sign, 0.0)


def _member_stress(model, arc_result, step_index: int, family_by_id: dict) -> tuple[float, float]:
    """(avg, max) member bending-stress proxy (MPa) over flexure members at a trajectory
    step. Rigid couplers/islands/stubs are excluded; returns (0, 0) if no flexure members."""
    samples = sample_element_stresses(model, arc_result, step_index)
    if not samples:
        return 0.0, 0.0
    bends = [
        s.max_bending_stress_proxy_mpa for s in samples
        if not any(family_by_id.get(s.element_id, "").startswith(p) for p in _RIGID_FAMILY_PREFIXES)
    ]
    if not bends:  # all members rigid? fall back to every sampled member
        bends = [s.max_bending_stress_proxy_mpa for s in samples]
    return sum(bends) / len(bends), max(bends)


def _trace(model, in_node, dof_idx, fixed_dofs, sign, *, arc_length_ds, max_arc_steps, max_iter):
    """Run the force-control arc-length solve driving the input DOF in `sign`*axis."""
    return verify_bistable_response(
        model,
        loads_ref={in_node: _axis_vector(dof_idx, sign)},
        fixed_dofs=fixed_dofs,
        output_dof=None,
        arc_length_ds=arc_length_ds,
        max_arc_steps=max_arc_steps,
        max_iter=max_iter,
    )


def compute_drive_path(
    comp: Composition,
    *,
    arc_length_ds: float = 0.12,
    max_arc_steps: int = 240,
    max_iter: int = 45,
) -> dict[str, Any]:
    """Trace a single-input flexure's drive path for the force-aware slider.

    Returns a JSON-safe dict::

        {"samples": [{"u_mm", "force_n", "avg_bend_mpa", "max_bend_mpa",
                      "geom": [[[x,y],[x,y]], ...]}, ...],
         "has_snap": bool,
         "second_state_u_mm": float | None,
         "yield_mpa": float | None,
         "drive_sign": -1 | +1,
         "note": str}

    Fail-closed: lowering failure / no input / multiple inputs / non-convergence return
    ``samples=[]`` with a descriptive note (never raises, never a fabricated path).
    """
    out: dict[str, Any] = {
        "samples": [], "has_snap": False, "second_state_u_mm": None,
        "yield_mpa": _YIELD_MPA, "drive_sign": -1, "note": "",
    }

    from flexure_designer_gen3.builder.materials import uses_user_material  # noqa: PLC0415
    if uses_user_material(comp):  # issue #45: the user's limit, or None if not given
        from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa  # noqa: PLC0415
        out["yield_mpa"] = _stress_ceiling_mpa(comp)

    n_inputs = sum(1 for a in comp.anchors if a.role == "input")
    if n_inputs != 1:
        out["note"] = (f"force-aware drive needs exactly one input anchor (found {n_inputs}); "
                       "multi-input designs use the per-input linear sliders")
        return out

    try:
        lowered = lower_composition_to_model(comp)
    except Exception as exc:  # noqa: BLE001 — fail-closed
        out["note"] = f"Lowering failed: {exc}"
        return out
    model = lowered.model
    if not lowered.input_dof or not lowered.input_dof[0]:
        out["note"] = "No input DOF resolved on the lowered model."
        return out
    in_node, dof_idx = lowered.input_dof
    nodes = {n.name: n for n in model.nodes}
    family_by_id = {e.name: e.family for e in model.elements}

    # --- choose the drive direction: prefer the one that SNAPS (over-center), else the
    #     nominal positive stroke. The over-center direction is opposite the nominal one,
    #     which is exactly the bug the linear slider had on bistables. ---
    try:
        v_neg = _trace(model, in_node, dof_idx, lowered.fixed_dofs, -1.0,
                       arc_length_ds=arc_length_ds, max_arc_steps=max_arc_steps, max_iter=max_iter)
    except Exception as exc:  # noqa: BLE001
        out["note"] = f"drive trace failed: {exc}"
        return out

    if v_neg.has_snap_through and v_neg.second_stable_u_mm is not None:
        v, sign = v_neg, -1.0
    else:
        try:
            v_pos = _trace(model, in_node, dof_idx, lowered.fixed_dofs, +1.0,
                           arc_length_ds=arc_length_ds, max_arc_steps=max_arc_steps, max_iter=max_iter)
        except Exception:  # noqa: BLE001 — fall back to the negative monotonic trace
            v_pos = None
        if v_pos is not None and v_pos.has_snap_through:
            v, sign = v_pos, +1.0
        else:
            # monotonic both ways → drive the nominal positive stroke
            v, sign = (v_pos if v_pos is not None else v_neg), (+1.0 if v_pos is not None else -1.0)

    out["drive_sign"] = int(sign)
    ar = v.arc_length_result
    if not ar.trajectory:
        out["note"] = "drive trace produced no trajectory"
        return out

    in_g = ar.dof_map[in_node][dof_idx]  # global index of the input DOF displacement

    # --- truncation: bistable → through the second equilibrium; monotonic → declared stroke
    in_anchor = next(a for a in comp.anchors if a.role == "input")
    declared = float(getattr(in_anchor, "max_stroke_mm", 0.0)) or 5.0
    out["has_snap"] = bool(v.has_snap_through)
    out["second_state_u_mm"] = (float(v.second_stable_u_mm)
                                if v.second_stable_u_mm is not None else None)

    n = len(ar.trajectory)
    if v.has_snap_through and v.second_stable_u_mm is not None:
        # include up to the second λ=0 crossing (same idiom as compute_bistable_states)
        lam = ar.lambda_trajectory
        cut = n
        for i in range(n - 1):
            l0, l1 = lam[i], lam[i + 1]
            if (l0 <= 0.0 < l1) or (l0 < 0.0 <= l1):
                uo = float(ar.trajectory[i][in_g])
                if abs(uo - v.second_stable_u_mm) < abs(v.second_stable_u_mm) * 0.5 + 1.0:
                    cut = min(n, i + 2)
                    break
        end = cut
    else:
        # monotonic: stop once |input displacement| first reaches the declared stroke
        end = n
        for i in range(n):
            if abs(float(ar.trajectory[i][in_g])) >= declared:
                end = i + 1
                break

    samples = []
    for i in range(end):
        u_vec = ar.trajectory[i]
        u_in = float(u_vec[in_g])
        force = float(ar.lambda_trajectory[i])  # ref load = 1 unit → λ is the drive force (N)
        avg_b, max_b = _member_stress(model, ar, i, family_by_id)

        def _def(nm: str) -> list[float]:
            ix, iy, _ = ar.dof_map[nm]
            return [nodes[nm].x_mm + float(u_vec[ix]), nodes[nm].y_mm + float(u_vec[iy])]

        geom = [[_def(e.node_a), _def(e.node_b)] for e in model.elements]
        samples.append({
            "u_mm": u_in, "force_n": force,
            "avg_bend_mpa": avg_b, "max_bend_mpa": max_b, "geom": geom,
        })

    out["samples"] = samples
    out["note"] = "ok" if samples else "no samples produced"
    return out
