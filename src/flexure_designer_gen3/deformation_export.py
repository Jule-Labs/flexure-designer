"""Per-step deformation + stress export for the interactive UI viewer.

Writes ``deformation.json`` next to the existing nonlinear artifacts in a
candidate directory. The schema is consumed by the browser-side viewer
(``static/index.html``) to scrub through the H3 co-rotational continuation
without re-solving.

Schema v1 contract — keep stable; bump :data:`SCHEMA_VERSION` on any
breaking change:

* ``schema_version`` (int)
* ``candidate_id`` (str)
* ``fidelity`` (dict): ``{n_steps, mode}``
* ``convergence`` (dict): ``{converged, converged_at_step}``
* ``view`` (dict): ``{x_min, x_max, y_min, y_max}`` — bounding box in mm,
  computed from undeformed node coords with a 10% margin
* ``yield_mpa`` (float | null): material yield used as colormap upper bound
* ``input_node`` (str | null), ``output_node`` (str | null),
  ``input_dof_index`` (int | null), ``output_dof_index`` (int | null)
* ``nodes``: list of ``{name, x0, y0, role, is_handle}``
* ``elements``: list of ``{name, from, to, family}``
* ``frames``: list of ``{step, scale, node_disp: [[ux, uy, theta], ...],
  element_stress_mpa: [...]}``

Per-element stress uses the in-plane bending proxy (the same formula as
:func:`nonlinear_finite_stroke._bending_stress_proxy_in_plane_mpa_at_final_step`),
evaluated per step instead of only at the final step.

**Stress-field note (Day 98 P2-3):** ``element_stress_mpa`` is the **bending-only**
in-plane proxy.  For axial-dominated layouts (e.g. parallel_guide templates where
collinear translation produces significant axial loads), the bending proxy
under-reports peak stress and can mask real failures — see Day 71-73 for
the historic parallel_guide audit.  Full axial + combined per-element export
is deferred to a follow-up arc (see Day 98 reviewer packet P2-3); the UI
viewer labels this field "Peak bending (MPa)" accordingly.  To get the
authoritative stress for a candidate, run the family-aware audit script
(``scripts/day71_parallel_guide_v0_audit.py`` or equivalent).
"""

from __future__ import annotations

from flexure_designer._json_strict import dumps_strict
import math
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

import numpy as np

from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import (
    CorotationalResult,
    _element_corotational_state,
    _element_local_constitutive,
    solve_corotational,
)
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# ArchitectureCandidate is only needed for type-checking + runtime isinstance
# checks; avoid circular imports at module init by guarding with TYPE_CHECKING.
if TYPE_CHECKING:
    from flexure_designer_gen3.architecture import ArchitectureCandidate


SCHEMA_VERSION = 1
DEFORMATION_FILENAME = "deformation.json"

# Floor below which the linear solve produces no meaningful output stroke
# and we fall back to scale_target=1.0. Mirrors the constant in
# nonlinear_finite_stroke.
_INPUT_STROKE_NOISE_FLOOR_MM = 1e-9


def _element_in_plane_stress_per_step(
    model: NonlinearModel,
    u_vec: np.ndarray,
    dof_map: Mapping[str, tuple[int, int, int]],
) -> list[float]:
    """Return per-element in-plane bending stress (MPa) at one CR step.

    Same formula as
    :func:`nonlinear_finite_stroke._bending_stress_proxy_in_plane_mpa_at_final_step`
    but operating on an arbitrary displacement vector ``u_vec`` (so the
    caller can walk every step in ``cr.trajectory``).
    """
    nodes_by_name = {n.name: n for n in model.nodes}
    out: list[float] = []
    for elem in model.elements:
        # M1.5 fix-recheck reviewer (2026-05-12): skip synthetic rigid_stub
        # elements introduced by the physical_blade_spacing=True compiler
        # path. They have A=I=blade×1000 (post-retune) so their bending
        # stress proxy is nonsensical noise; the UI viewer paints
        # element_stress_mpa[] onto element ribbons so leaking stubs here
        # would saturate the colormap. The elements_payload below applies
        # the SAME filter so array indices stay aligned with stress values.
        if elem.family == "rigid_stub":
            continue
        A = elem.area_mm2
        I_z = elem.inertia_mm4
        if A <= 0.0 or I_z <= 0.0:
            out.append(0.0)
            continue
        a = nodes_by_name[elem.node_a]
        b = nodes_by_name[elem.node_b]
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        u_elem = np.array(
            [u_vec[ia], u_vec[ja], u_vec[ka],
             u_vec[ib], u_vec[jb], u_vec[kb]]
        )
        state = _element_corotational_state(
            elem, a.x_mm, a.y_mm, b.x_mm, b.y_mm, u_elem
        )
        C_l, _ = _element_local_constitutive(elem, state.L_0)
        d_l = np.array([state.u_bar, state.theta_a_bar, state.theta_b_bar])
        f_l = C_l @ d_l
        M_max = float(max(abs(f_l[1]), abs(f_l[2])))
        c = float(math.sqrt(3.0 * I_z / A))
        out.append(float(M_max * c / I_z))
    return out


def _bounding_box(model: NonlinearModel, margin: float = 0.10) -> dict[str, float]:
    if not model.nodes:
        return {"x_min": -1.0, "x_max": 1.0, "y_min": -1.0, "y_max": 1.0}
    xs = [n.x_mm for n in model.nodes]
    ys = [n.y_mm for n in model.nodes]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    dx = max(x_max - x_min, 1e-6)
    dy = max(y_max - y_min, 1e-6)
    return {
        "x_min": x_min - dx * margin,
        "x_max": x_max + dx * margin,
        "y_min": y_min - dy * margin,
        "y_max": y_max + dy * margin,
    }


def _json_safe(v: Any) -> Any:
    """Replace NaN/Inf with None for JSON-compatible scalars."""
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
    return v


def _build_architecture_metadata(
    candidate: "ArchitectureCandidate",
    node_names: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract bodies and flexures metadata from an ArchitectureCandidate.

    Returns ``(bodies_payload, flexures_payload)``.  Bodies without a
    ``region_hint`` are included with ``region_hint: null``; the
    ``anchor_node`` is set to the body name if a NonlinearModel node of that
    name exists, else ``null``.
    """
    bodies_payload: list[dict[str, Any]] = []
    for body in candidate.bodies:
        rh = body.region_hint
        region_dict: Optional[dict[str, float]] = None
        if rh is not None:
            region_dict = {
                "x0": float(rh.x0),
                "y0": float(rh.y0),
                "x1": float(rh.x1),
                "y1": float(rh.y1),
            }
        anchor = body.name if body.name in node_names else None
        bodies_payload.append({
            "name": body.name,
            "role": body.role,
            "region_hint": region_dict,
            "anchor_node": anchor,
        })

    flexures_payload: list[dict[str, Any]] = []
    for flex in candidate.flexures:
        flexures_payload.append({
            "name": flex.name,
            "family": flex.family,
            "source": flex.source,
            "target": flex.target,
            "params": dict(flex.params),
        })

    return bodies_payload, flexures_payload


def build_deformation_payload(
    model: NonlinearModel,
    cr: CorotationalResult,
    *,
    candidate_id: str,
    scale_per_step: Sequence[float],
    input_dof: Optional[tuple[str, int]] = None,
    output_dof: Optional[tuple[str, int]] = None,
    yield_mpa: Optional[float] = None,
    candidate: Optional["ArchitectureCandidate"] = None,
) -> dict[str, Any]:
    """Build the deformation.json payload from a solved CR result.

    If ``candidate`` is passed (an :class:`ArchitectureCandidate`), the
    payload will include ``bodies`` and ``architecture_flexures`` keys
    suitable for the manufacturable view.  Both keys are absent on older runs
    that were written without a candidate — the frontend degrades gracefully.
    """
    input_node = input_dof[0] if input_dof else None
    output_node = output_dof[0] if output_dof else None

    nodes_payload: list[dict[str, Any]] = []
    for n in model.nodes:
        if n.name == input_node:
            handle = "actuator"
        elif n.name == output_node:
            handle = "output"
        else:
            handle = None
        nodes_payload.append({
            "name": n.name,
            "x0": float(n.x_mm),
            "y0": float(n.y_mm),
            "role": n.role,
            "is_handle": handle,
        })

    # M1.5 fix-recheck reviewer (2026-05-12): skip synthetic rigid_stub
    # elements so the UI viewer's element_stress_mpa[i] / elements[i] arrays
    # stay aligned. `_element_in_plane_stress_per_step` applies the same
    # filter.
    elements_payload = [
        {
            "name": e.name,
            "from": e.node_a,
            "to": e.node_b,
            "family": e.family,
        }
        for e in model.elements
        if e.family != "rigid_stub"
    ]

    frames: list[dict[str, Any]] = []
    dof_map = cr.dof_map
    for k, u_vec in enumerate(cr.trajectory):
        node_disp = []
        for n in model.nodes:
            i_ux, i_uy, i_th = dof_map[n.name]
            node_disp.append([
                float(u_vec[i_ux]),
                float(u_vec[i_uy]),
                float(u_vec[i_th]),
            ])
        stress = _element_in_plane_stress_per_step(model, u_vec, dof_map)
        scale = float(scale_per_step[k]) if k < len(scale_per_step) else float("nan")
        frames.append({
            "step": int(k),
            "scale": _json_safe(scale),
            "node_disp": node_disp,
            "element_stress_mpa": stress,
        })

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "candidate_id": candidate_id,
        "fidelity": {
            "n_steps": int(len(cr.trajectory) - 1),
            "mode": model.mode,
        },
        "convergence": {
            "converged": bool(cr.converged),
            "converged_at_step": (
                int(cr.converged_at_step)
                if cr.converged_at_step is not None
                else None
            ),
        },
        "view": _bounding_box(model),
        "yield_mpa": _json_safe(yield_mpa) if yield_mpa is not None else None,
        "input_node": input_node,
        "output_node": output_node,
        "input_dof_index": int(input_dof[1]) if input_dof else None,
        "output_dof_index": int(output_dof[1]) if output_dof else None,
        "nodes": nodes_payload,
        "elements": elements_payload,
        "frames": frames,
    }

    # Additive schema v1 extension: architecture metadata for the
    # manufacturable view.  Absent when no candidate is passed (old runs);
    # frontend must handle missing keys gracefully.
    if candidate is not None:
        node_names = {n.name for n in model.nodes}
        bodies_meta, flexures_meta = _build_architecture_metadata(candidate, node_names)
        payload["bodies"] = bodies_meta
        payload["architecture_flexures"] = flexures_meta

    return payload


def write_deformation_artifact(
    model: NonlinearModel,
    cr: CorotationalResult,
    cand_dir: Path | str,
    *,
    candidate_id: str,
    scale_per_step: Sequence[float],
    input_dof: Optional[tuple[str, int]] = None,
    output_dof: Optional[tuple[str, int]] = None,
    yield_mpa: Optional[float] = None,
    candidate: Optional["ArchitectureCandidate"] = None,
) -> Path:
    """Write deformation.json to ``cand_dir`` and return its Path."""
    cand_dir = Path(cand_dir)
    cand_dir.mkdir(parents=True, exist_ok=True)
    payload = build_deformation_payload(
        model, cr,
        candidate_id=candidate_id,
        scale_per_step=scale_per_step,
        input_dof=input_dof,
        output_dof=output_dof,
        yield_mpa=yield_mpa,
        candidate=candidate,
    )
    out_path = cand_dir / DEFORMATION_FILENAME
    out_path.write_text(dumps_strict(payload, indent=2))
    return out_path


def solve_and_write_deformation(
    model: NonlinearModel,
    cand_dir: Path | str,
    *,
    candidate_id: str,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
    base_loads: Mapping[str, tuple[float, float, float]],
    fixed_dofs: Sequence[tuple[str, int]],
    target_output_stroke_mm: float,
    n_steps: int,
    yield_mpa: Optional[float] = None,
    candidate: Optional["ArchitectureCandidate"] = None,
    **solver_kwargs: Any,
) -> Optional[Path]:
    """Re-solve the CR continuation and write deformation.json.

    Mirrors the two-pass procedure inside
    :func:`nonlinear_finite_stroke.verify_finite_stroke`: a linear pre-pass
    sets ``scale_target`` so the CR continuation reaches roughly
    ``target_output_stroke_mm`` at the final step, then we solve and emit.

    Returns the written path, or ``None`` on any solver failure (best-effort
    — the caller continues even if deformation export fails so verification
    artifacts are never blocked).
    """
    try:
        combined = list(fixed_dofs) + list(get_pivot_grounded_dofs(model))
        full_fixed: list[tuple[str, int]] = list(dict.fromkeys(combined))
        moment_springs = get_pivot_moment_springs(model)

        out_node, out_idx = output_dof

        # Pass 1: linear estimate of scale_target
        h2 = solve_linear_frame(
            model,
            loads=dict(base_loads),
            fixed_dofs=full_fixed,
            moment_springs=moment_springs,
        )
        out_global = h2.dof_map[out_node][out_idx]
        u_lin_out = float(h2.displacements_mm[out_global])
        if abs(u_lin_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
            scale_target = 1.0
        else:
            scale_target = float(target_output_stroke_mm) / abs(u_lin_out)

        # Pass 2: CR continuation
        scaled_loads = {
            node: tuple(scale_target * c for c in components)
            for node, components in base_loads.items()
        }
        cr = solve_corotational(
            model,
            loads=scaled_loads,
            fixed_dofs=full_fixed,
            moment_springs=moment_springs,
            n_steps=n_steps,
            **solver_kwargs,
        )

        scale_per_step = [
            float(k * scale_target / n_steps) for k in range(n_steps + 1)
        ]

        return write_deformation_artifact(
            model, cr, cand_dir,
            candidate_id=candidate_id,
            scale_per_step=scale_per_step,
            input_dof=input_dof,
            output_dof=output_dof,
            yield_mpa=yield_mpa,
            candidate=candidate,
        )
    except Exception:
        return None
