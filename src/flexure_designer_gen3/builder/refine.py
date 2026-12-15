"""Geometry optimiser for hand-built compositions (Q-BLD-2 v1).

Given a user-drawn composition and an optional target ratio, moves the rigid
islands (and the snap points that serve as frozen attachment targets) to
minimise:

    objective = 2*|ratio - target|/target   (if target given)
              + 10 * parasitic
              + 1000 * tilt

where *parasitic* is the fractional off-axis output displacement and *tilt*
is the fractional output rotation.

The attachment topology (which connector end attaches to which rigid-island
port) is frozen at entry via :func:`~flexure_designer_gen3.builder.repair.build_attachment_map`
and preserved through every Nelder-Mead iteration by calling
:func:`~flexure_designer_gen3.builder.repair.repair` with that map.

**Fidelity note** — Q-BLD-2 v1: this is a *linear-fidelity* objective.
The caller is responsible for re-auditing the returned composition at
coupled (co-rotational) fidelity before presenting it as production-credible.

Module docstring: Q-BLD-2 v1; linear-fidelity objective; caller re-audits
at coupled fidelity.
"""
from __future__ import annotations

import copy
import math
from typing import Callable


# ---------------------------------------------------------------------------
# Tunables extraction / injection helpers
# ---------------------------------------------------------------------------

def _collect_tunables(d: dict, frozen_snap_refs: set[str], log: Callable) -> tuple[list, list[float]]:
    """Collect the tunable vector.

    Returns ``(descriptors, x0)`` where *descriptors* is a list of
    ``(kind, ref)`` dicts and *x0* is the corresponding float values.

    Groups (in this order):
      (a) x_mm, y_mm of every rigid_island module
      (b) local_x_mm, local_y_mm of snap points on rigid_islands that ARE
          in ``frozen_snap_refs`` (only those — free snap points untouched)
      (c) thickness_mm / notch_thickness_mm of blades/notches
          (dropped when total dims would exceed 24)
    """
    descs: list[dict] = []
    x0: list[float] = []

    # (a) island positions
    for m in d["modules"]:
        if m["module_id"] != "rigid_island":
            continue
        mid = m["instance_id"]
        descs.append({"kind": "island_x", "instance_id": mid})
        x0.append(float(m["x_mm"]))
        descs.append({"kind": "island_y", "instance_id": mid})
        x0.append(float(m["y_mm"]))

    # (b) frozen snap-point local coords
    for m in d["modules"]:
        if m["module_id"] != "rigid_island":
            continue
        mid = m["instance_id"]
        for sp in m.get("extra_snap_points", []):
            ref = f"{mid}.{sp['id']}"
            if ref in frozen_snap_refs:
                descs.append({"kind": "snap_lx", "instance_id": mid, "sp_id": sp["id"]})
                x0.append(float(sp["local_x_mm"]))
                descs.append({"kind": "snap_ly", "instance_id": mid, "sp_id": sp["id"]})
                x0.append(float(sp["local_y_mm"]))

    # (c) thickness dims (only if total ≤ 24)
    thick_descs: list[dict] = []
    thick_x0: list[float] = []
    for m in d["modules"]:
        kind = m["module_id"]
        mid = m["instance_id"]
        if kind == "fixed_guided_blade":
            thick_descs.append({"kind": "blade_t", "instance_id": mid})
            thick_x0.append(float(m["parameters"].get("thickness_mm", 0.5)))
        elif kind == "notch_hinge":
            thick_descs.append({"kind": "notch_t", "instance_id": mid})
            thick_x0.append(float(m["parameters"].get("notch_thickness_mm", 0.4)))

    dropped_thickness = False
    if len(descs) + len(thick_descs) <= 24:
        descs.extend(thick_descs)
        x0.extend(thick_x0)
    else:
        dropped_thickness = True
        log(f"  [refine] thickness dims dropped ({len(thick_descs)} dims would exceed 24 total "
            f"with {len(descs)} position dims)")

    return descs, x0, dropped_thickness


def _project_to_rect_edge(lx: float, ly: float, half_w: float, half_h: float
                          ) -> tuple[float, float]:
    """Project a local point onto the PERIMETER of the island rectangle.

    Snap points are physical attachment features — they live on the island's
    edge, not floating inside its body (user-reported: refined design had an
    attachment a quarter of the way INTO the island). Points outside the rect
    are clamped onto it (which lands them on the edge); points strictly
    inside are pushed out along the smallest margin.
    """
    lx = max(-half_w, min(half_w, lx))
    ly = max(-half_h, min(half_h, ly))
    dx = half_w - abs(lx)   # margin to the nearer vertical edge
    dy = half_h - abs(ly)   # margin to the nearer horizontal edge
    if dx > 0.0 and dy > 0.0:           # strictly inside — push to nearest edge
        if dx <= dy:
            lx = half_w if lx >= 0.0 else -half_w
        else:
            ly = half_h if ly >= 0.0 else -half_h
    return lx, ly


def _apply_vector(d: dict, descs: list[dict], x: list[float],
                  t_lo: float = 0.2, t_hi: float = 2.0) -> dict:
    """Apply the tunable vector *x* to a DEEP COPY of *d* and return it.

    Thickness values are clipped to [t_lo, t_hi] inside this function so the
    Nelder-Mead simplex never escapes physical bounds. Tuned snap points are
    projected onto the island perimeter afterwards (x and y arrive as
    separate dims, so the projection must run after both are applied).
    """
    d2 = copy.deepcopy(d)

    # Build fast lookup: instance_id -> module dict
    by_id: dict[str, dict] = {m["instance_id"]: m for m in d2["modules"]}
    touched_snaps: set[tuple[str, str]] = set()  # (instance_id, sp_id)

    for desc, val in zip(descs, x):
        kind = desc["kind"]
        mid = desc["instance_id"]
        m = by_id.get(mid)
        if m is None:
            continue

        if kind == "island_x":
            m["x_mm"] = val
        elif kind == "island_y":
            m["y_mm"] = val
        elif kind == "snap_lx":
            # Snap points must stay ON the island body: an unbounded local
            # coordinate lets the optimizer slide an attachment point into
            # thin air — the FE still rigidly ties it to the island via the
            # analysis-only spoke, so the solver rewards a physically
            # unbuildable mechanism (user-reported: "lever hanging in the
            # air"). Clamp to the island rectangle (origin at centre).
            sp_id = desc["sp_id"]
            half_w = float(m.get("parameters", {}).get("width_mm", 30.0)) / 2.0
            for sp in m.get("extra_snap_points", []):
                if sp["id"] == sp_id:
                    sp["local_x_mm"] = float(max(-half_w, min(half_w, val)))
                    touched_snaps.add((mid, sp_id))
                    break
        elif kind == "snap_ly":
            sp_id = desc["sp_id"]
            half_h = float(m.get("parameters", {}).get("height_mm", 20.0)) / 2.0
            for sp in m.get("extra_snap_points", []):
                if sp["id"] == sp_id:
                    sp["local_y_mm"] = float(max(-half_h, min(half_h, val)))
                    touched_snaps.add((mid, sp_id))
                    break
        elif kind == "blade_t":
            m["parameters"]["thickness_mm"] = float(
                max(t_lo, min(t_hi, val))
            )
        elif kind == "notch_t":
            m["parameters"]["notch_thickness_mm"] = float(
                max(t_lo, min(t_hi, val))
            )

    # Project tuned snap points onto the island perimeter (must run after
    # both the x and y dims of a point have been applied).
    for mid, sp_id in touched_snaps:
        m = by_id.get(mid)
        if m is None:
            continue
        half_w = float(m.get("parameters", {}).get("width_mm", 30.0)) / 2.0
        half_h = float(m.get("parameters", {}).get("height_mm", 20.0)) / 2.0
        for sp in m.get("extra_snap_points", []):
            if sp["id"] == sp_id:
                lx, ly = _project_to_rect_edge(
                    float(sp["local_x_mm"]), float(sp["local_y_mm"]),
                    half_w, half_h,
                )
                sp["local_x_mm"] = lx
                sp["local_y_mm"] = ly
                break

    return d2


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def refine_composition(
    d: dict,
    *,
    target_ratio: float | None = None,
    budget_evals: int = 200,
    log: Callable = print,
) -> tuple[dict, dict]:
    """Optimise a hand-built composition's geometry against *target_ratio*.

    Parameters
    ----------
    d:
        Serialised Composition dict (read-only; the returned composition is
        a new dict — the input is never mutated).
    target_ratio:
        Desired |u_in / u_out|.  Pass ``None`` to minimise parasitic + tilt
        only (useful for purifying a mechanism without changing its ratio).
    budget_evals:
        Maximum objective function evaluations for Nelder-Mead.
    log:
        Logging callable; receives human-readable progress strings.

    Returns
    -------
    ``(composition, report)`` where *composition* is the best dict found
    (input unchanged if no improvement) and *report* is::

        {
          "improved": bool,
          "evals": int,
          "initial": {"ratio": float, "parasitic": float, "tilt": float},
          "final":   {"ratio": float, "parasitic": float, "tilt": float},
          "objective_initial": float,
          "objective_final": float,
          "dropped_thickness_dims": bool,
        }
    """
    import numpy as np
    from scipy.optimize import minimize

    from flexure_designer_gen3.server import _builder_comp_from_dict
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
    from flexure_designer_gen3.builder.repair import build_attachment_map, repair

    # ------------------------------------------------------------------
    # 1. Freeze attachments from the INPUT geometry.
    # ------------------------------------------------------------------
    frozen = build_attachment_map(d, capture=2.5)
    log(f"  [refine] frozen {len(frozen)} attachment entries")

    # Identify which snap-point refs are frozen targets (to tune only those).
    frozen_snap_refs: set[str] = set(v for k, v in frozen.items()
                                     if isinstance(v, str) and "." in v)

    # ------------------------------------------------------------------
    # 2. Build tunable vector from the input dict.
    # ------------------------------------------------------------------
    descs, x0, dropped_thickness = _collect_tunables(d, frozen_snap_refs, log)
    log(f"  [refine] {len(descs)} tunable dims")

    if not descs:
        log("  [refine] no tunables found — returning unchanged")
        report = {
            "improved": False,
            "evals": 0,
            "initial": {"ratio": float("nan"), "parasitic": float("nan"), "tilt": float("nan")},
            "final": {"ratio": float("nan"), "parasitic": float("nan"), "tilt": float("nan")},
            "objective_initial": float("inf"),
            "objective_final": float("inf"),
            "dropped_thickness_dims": dropped_thickness,
        }
        return d, report

    # ------------------------------------------------------------------
    # 3. Objective function (evaluated via linear FE on deepcopy).
    # ------------------------------------------------------------------
    eval_count = [0]

    def _metrics(d_local: dict) -> tuple[float, float, float]:
        """Return (ratio, parasitic, tilt) from a linear FE solve.

        Raises RuntimeError on any failure (fail-closed → +inf in objective).
        """
        comp = _builder_comp_from_dict(d_local)
        # Geometric honesty: a candidate whose members overlap is not a
        # design, whatever its ratio. Same gate as the generative screen.
        from flexure_designer_gen3.builder.tree_screen import _interference_issues
        issues = _interference_issues(comp)
        if issues:
            raise RuntimeError(f"interference: {issues[0]}")
        lowered = lower_composition_to_model(comp, allow_output_fallback=False)
        res = solve_linear_frame(
            lowered.model,
            loads=lowered.base_loads,
            fixed_dofs=lowered.fixed_dofs,
        )
        dof_map = res.dof_map
        disp = res.displacements_mm

        in_node, in_idx = lowered.input_dof
        out_node, out_idx = lowered.output_dof

        u_in = float(disp[dof_map[in_node][in_idx]])
        if abs(u_in) < 1e-14:
            raise RuntimeError("u_in ≈ 0 — degenerate")

        u_out = float(disp[dof_map[out_node][out_idx]])
        if abs(u_out) < 1e-14:
            raise RuntimeError("u_out ≈ 0 — degenerate output")

        ratio = abs(u_in / u_out)

        # Off-axis output (the two non-output-axis translation DOFs).
        out_dofs = dof_map[out_node]  # (ux_idx, uy_idx, theta_idx)
        u_out_all = [float(disp[out_dofs[i]]) for i in range(3)]
        # Primary output is out_idx (0=x, 1=y).
        u_out_primary = u_out_all[out_idx]
        u_out_offaxis = sum(
            u_out_all[i] ** 2
            for i in range(2)      # only translational (0, 1)
            if i != out_idx
        ) ** 0.5
        tilt = abs(u_out_all[2]) / max(abs(u_out_primary), 1e-14)  # rad/mm
        parasitic = u_out_offaxis / max(abs(u_out_primary), 1e-14)

        return ratio, parasitic, tilt

    def _orientation_map(d_local: dict) -> dict[str, float]:
        """instance_id -> rotation_deg for every module (post-repair)."""
        return {m["instance_id"]: float(m.get("rotation_deg", 0.0) or 0.0)
                for m in d_local.get("modules", [])}

    def _angle_drift_term(d_local: dict) -> float:
        """Orientation-preservation penalty (user-reported: refined designs
        came back with 'all the blades at weird angles'). The optimizer may
        only skew members away from their hand-built orientation when the
        performance gain genuinely pays for it: 5.0 × Σ Δθ_rad² across all
        modules vs the initial repaired geometry (≈0.04 per blade at 5°)."""
        total = 0.0
        for mid, rot in _orientation_map(d_local).items():
            rot0 = init_rotations.get(mid)
            if rot0 is None:
                continue
            delta = (rot - rot0 + 180.0) % 360.0 - 180.0
            total += math.radians(delta) ** 2
        return 5.0 * total

    def _objective(x: list[float]) -> float:
        eval_count[0] += 1
        try:
            d2 = _apply_vector(d, descs, x)
            repaired = repair(d2, capture=2.5, log=lambda s: None,
                              attachments=frozen)
            ratio, parasitic, tilt = _metrics(repaired)
            # Ratio weight 50 (was 2.0): the target is a USER REQUIREMENT,
            # not a soft preference — at 2.0 a 1.3% ratio error scored less
            # than a 1.1% parasitic and the optimizer rationally ignored the
            # target (user-reported). At 50, a 1% ratio error (0.5) dominates
            # a 1% parasitic (0.1) until the ratio is nearly met.
            ratio_term = (
                50.0 * abs(ratio - target_ratio) / max(target_ratio, 1e-9)
                if target_ratio is not None
                else 0.0
            )
            return (ratio_term + 10.0 * parasitic + 1000.0 * tilt
                    + _angle_drift_term(repaired))
        except Exception:
            return float("inf")

    # ------------------------------------------------------------------
    # 4. Evaluate initial objective.
    # ------------------------------------------------------------------
    try:
        repaired_init = repair(copy.deepcopy(d), capture=2.5,
                               log=lambda s: None, attachments=frozen)
        init_metrics = _metrics(repaired_init)
        init_ratio, init_parasitic, init_tilt = init_metrics
        init_rotations = _orientation_map(repaired_init)
    except Exception as e:
        log(f"  [refine] initial eval failed: {e} — returning unchanged")
        report = {
            "improved": False,
            "evals": 0,
            "initial": {"ratio": float("nan"), "parasitic": float("nan"), "tilt": float("nan")},
            "final": {"ratio": float("nan"), "parasitic": float("nan"), "tilt": float("nan")},
            "objective_initial": float("inf"),
            "objective_final": float("inf"),
            "dropped_thickness_dims": dropped_thickness,
        }
        return d, report

    ratio_term_init = (
        50.0 * abs(init_ratio - target_ratio) / max(target_ratio, 1e-9)
        if target_ratio is not None
        else 0.0
    )
    # Angle-drift term is zero at the initial geometry by definition.
    obj_init = ratio_term_init + 10.0 * init_parasitic + 1000.0 * init_tilt
    log(f"  [refine] initial: ratio={init_ratio:.4f} parasitic={init_parasitic:.4f} "
        f"tilt={init_tilt:.6f} obj={obj_init:.4f}")

    # ------------------------------------------------------------------
    # 5. Build initial simplex: perturb each dim once.
    # ------------------------------------------------------------------
    x0_arr = np.array(x0, dtype=float)
    n = len(x0_arr)

    def _build_simplex(center):
        # One row per vertex: identity + diagonal perturbations.
        s = np.tile(center, (n + 1, 1))
        for i, desc in enumerate(descs):
            kind = desc["kind"]
            if kind in ("island_x", "island_y", "snap_lx", "snap_ly"):
                s[i + 1, i] += 2.0   # mm perturbation
            else:
                s[i + 1, i] *= 1.20  # 20% perturbation for thicknesses
        return s

    simplex = _build_simplex(x0_arr)

    # ------------------------------------------------------------------
    # 6. Run Nelder-Mead.
    # ------------------------------------------------------------------
    # Multi-restart NM: a single simplex stagnates well before the budget in
    # this 20-40 dim space; restarting from the best point with a fresh
    # simplex keeps climbing (measured on the user's replica: 7.3 -> 7.9
    # single-pass vs 15.0 with restarts at the same total budget x5).
    result = None
    x_best = x0_arr
    PASS_EVALS = max(80, budget_evals // 4)
    while eval_count[0] < budget_evals:
        simplex_i = _build_simplex(x_best) if result is not None else simplex
        r_i = minimize(
            _objective,
            x_best,
            method="Nelder-Mead",
            options={
                "maxfev": min(PASS_EVALS, budget_evals - eval_count[0]),
                "adaptive": True,
                "xatol": 1e-3,
                "fatol": 1e-4,
                "initial_simplex": simplex_i,
            },
        )
        if result is not None and r_i.fun >= result.fun - 1e-6:
            if r_i.fun < result.fun:
                result = r_i
            break  # restart found nothing new — stop early
        result = r_i if result is None or r_i.fun < result.fun else result
        x_best = result.x
        log(f"  [refine] restart pass: fun={result.fun:.4f} after {eval_count[0]} evals")

    total_evals = eval_count[0]
    log(f"  [refine] Nelder-Mead finished: {total_evals} evals, "
        f"fun={result.fun:.4f}, success={result.success}")

    # ------------------------------------------------------------------
    # 7. Accept only strict improvement; build final composition.
    # ------------------------------------------------------------------
    obj_final = result.fun

    if not math.isfinite(obj_final) or obj_final >= obj_init:
        log(f"  [refine] no improvement (obj_final={obj_final:.4f} >= obj_init={obj_init:.4f})")
        report = {
            "improved": False,
            "evals": total_evals,
            "initial": {"ratio": init_ratio, "parasitic": init_parasitic, "tilt": init_tilt},
            "final": {"ratio": init_ratio, "parasitic": init_parasitic, "tilt": init_tilt},
            "objective_initial": obj_init,
            "objective_final": obj_init,
            "dropped_thickness_dims": dropped_thickness,
        }
        return d, report

    # Build the final dict from the best vector.
    d_best_raw = _apply_vector(d, descs, result.x.tolist())
    d_best = repair(d_best_raw, capture=2.5, log=lambda s: None, attachments=frozen)

    try:
        final_ratio, final_parasitic, final_tilt = _metrics(d_best)
    except Exception:
        final_ratio, final_parasitic, final_tilt = init_ratio, init_parasitic, init_tilt
        obj_final = obj_init

    log(f"  [refine] final:   ratio={final_ratio:.4f} parasitic={final_parasitic:.4f} "
        f"tilt={final_tilt:.6f} obj={obj_final:.4f}")

    report = {
        "improved": True,
        "evals": total_evals,
        "initial": {"ratio": init_ratio, "parasitic": init_parasitic, "tilt": init_tilt},
        "final": {"ratio": final_ratio, "parasitic": final_parasitic, "tilt": final_tilt},
        "objective_initial": obj_init,
        "objective_final": float(obj_final),
        "dropped_thickness_dims": dropped_thickness,
    }
    return d_best, report


__all__ = ["refine_composition"]
