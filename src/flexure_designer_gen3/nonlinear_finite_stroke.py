"""Phase H4 - finite-stroke continuation toward a target output stroke.

Note: H5's ``verify_top_n`` should COMPOSE this :class:`FiniteStrokeResult`
(e.g., as a field within a higher-level ``VerificationResult`` that also
includes verdict, diagnostics, and archive plumbing) rather than rename
or wrap it.

The H3 :func:`solve_corotational` driver runs load-step continuation, but
its calling convention ("apply this many Newtons through this many steps")
does not directly express the question H4 was built to answer:

    "If I demand a finite output stroke of `target_output_stroke_mm`, does
     the architecture - in its co-rotational, geometric-stiffness-aware
     incarnation - actually deliver it, AND with what trajectory shape,
     transform ratio, and bending-stress proxy?"

H4 wraps H3 with a thin two-pass continuation strategy:

1. **Pass 1 (linear estimate).** Run the H2 small-displacement frame
   solver on the model under the caller's ``base_loads`` direction. Read
   off the linear output displacement along the requested ``output_dof``;
   call its magnitude ``|u_lin_out|``. The load-magnitude that *would*
   produce ``target_output_stroke_mm`` if the system stayed linear is
   then ``scale_target = target_output_stroke_mm / |u_lin_out|``.

2. **Pass 2 (CR continuation).** Hand ``loads = scale_target * base_loads``
   to :func:`solve_corotational` once, with the requested ``n_steps``.
   The solver internally drives load from 0 to ``scale_target`` in
   ``n_steps`` increments, capturing the full intermediate-state
   trajectory in :attr:`CorotationalResult.trajectory`.

We do NOT iterate on ``scale_target`` to drive the *finite-stroke* output
exactly to ``target_output_stroke_mm``. The merged plan only requires
"approximately the target output stroke at step n_steps"; we report the
final output stroke we actually achieved and let the caller compare. For
a near-linear lever fixture the geometric-stiffening overshoot/undershoot
is small (<10%); for a strongly nonlinear path the linear estimate is
the wrong starting point anyway and the right answer is to gate on
``arc_error_to_stroke_ratio`` and ``stress_proxy_mpa``.

Why the load-continuation single-shot and not per-step re-solve
---------------------------------------------------------------
H3's :func:`solve_corotational` already records every converged load-step
state in :attr:`CorotationalResult.trajectory`. Re-driving the solver
``n_steps`` separate times to capture the same data would multiply the
Newton-iteration cost by ``n_steps`` without producing any new
information.

Metric definitions (merged plan H4 contract)
--------------------------------------------
- **arc_error_mm:** the maximum perpendicular deviation of the output
  trajectory from the straight chord connecting its initial and final
  positions. Maximum, not RMS, because reviewers pin a 5%
  ``arc_error_to_stroke_ratio`` straightness floor; reporting the worst
  excursion is the interpretation that matches a "pass / fail at 5%"
  gate. Chord error (initial-to-final distance vs path length) is a
  different metric and would understate trajectory curvature.
- **arc_error_to_stroke_ratio:** ``arc_error_mm / |final_output_stroke_mm|``.
  When the final output stroke is sub-threshold (input stroke below
  numerical noise floor, or solver diverged before finishing the
  trajectory), this is :data:`numpy.nan` rather than 0.0 - the merged
  plan calls out 0.0 as a placeholder anti-pattern.
- **finite_transform_ratio:** the *magnitude* ratio
  ``abs(final_input_stroke_mm / final_output_stroke_mm)``, with
  :data:`numpy.nan` when output stroke is below noise floor or the
  solver diverged. This matches the Gen 3 DSL field
  ``MotionTransform.ratio_input_to_output`` and the linear evaluator's
  ``transform_<in>_to_<out>_ratio`` convention. Reviewer P1
  (2026-05-08 packet) pinned this convention; pre-fix H4 returned
  ``output/input`` and the H5 verdict comparison was reciprocal-wrong.
- **finite_transform_signed_ratio:** the signed counterpart
  ``final_input_stroke_mm / final_output_stroke_mm``, NaN under the same
  conditions. Sign comparison against the model's ``motion_transforms``
  ``sign`` field happens via :attr:`finite_transform_sign_ok`.
- **finite_transform_sign_ok:** tri-state ``Optional[bool]``. ``True``
  iff the sign of the finite transform ratio matches the model's
  declared ``sign`` field on the matching ``motion_transform`` record
  (``"same"`` -> expect positive, ``"opposite"`` -> expect negative).
  ``False`` iff a record was found but signs disagree (with non-NaN
  ratio). ``None`` iff no matching record was found OR the ratio is
  NaN; H5 should treat ``None`` as "informational only / no
  expected-sign witness," NOT as a verdict failure.
- **stress_proxy_mpa:** maximum, over elements at the FINAL load step,
  of ``|M_max| * (h/2) / I_z`` where ``M_max`` is the larger of the
  absolute end-moments on the element from the converged CR state, ``h``
  is the plate thickness (``elem.plate_thickness_mm`` if present, else
  derived from area / blade_thickness), and ``I_z`` is the element's
  in-plane bending inertia. This is the classic outer-fiber bending
  stress; the field is named ``stress_proxy_mpa``, NOT
  ``max_stress_mpa``: that name is reserved for continuum von Mises
  values from a Q4 mesh and would invite the Day 21-style misread of
  meshing artifacts as physical failures (see project CLAUDE.md).
"""
from __future__ import annotations

import csv
from flexure_designer._json_strict import dumps_strict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np

from flexure_designer_gen3.nonlinear import (
    ARTIFACT_FILENAMES,
    NonlinearModel,
    SOLVER_CONSTANTS,
)
from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import (
    CorotationalResult,
    solve_corotational,
)
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


__all__ = [
    "FiniteStrokeResult",
    "WitnessTransformResult",
    "expected_sign_for",
    "verify_finite_stroke",
    "write_finite_stroke_artifacts",
]


# Minimum continuation steps. The merged Phase H plan made `n_steps >= 5`
# mandatory because arc error needs interior samples to be meaningful;
# with only endpoints the perpendicular-deviation maximum is 0.0 on any
# curved trajectory whose endpoints share a chord. Reviewer P3 (2026-05-08)
# pinned this guard at the public-API entry.
_MIN_N_STEPS = 5


# Numerical noise floor for "is the input stroke big enough to define a
# transform ratio?" checks. Below this we report NaN rather than fabricate
# a ratio from machine-epsilon noise.
_INPUT_STROKE_NOISE_FLOOR_MM = 1e-12


# Trajectory CSV columns. Frozen here; mirrors the "trajectory is the
# primary artifact" decision in the merged plan H4 section.
_TRAJECTORY_COLUMNS: tuple[str, ...] = (
    "step",
    "scale",
    "input_x",
    "input_y",
    "output_x",
    "output_y",
    "residual_norm",
    "iter_count",
)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WitnessTransformResult:
    """Per-witness finite-stroke metric snapshot.

    Mirrors the linear evaluator's per-transform contract
    (``transform_<in>_to_<out>_ratio`` / ``_signed_ratio`` / ``_sign_ok``)
    for the finite-stroke continuation. One entry per
    ``model.witness_motion_transforms`` record whose endpoints resolve to
    real model nodes; lookup failures are skipped silently.

    All ratio fields use the DSL convention
    (``ratio = abs(input_disp / output_disp)`` and
    ``signed_ratio = input_disp / output_disp``). Reviewer P2
    (2026-05-08 packet) pinned the linear-stack key shape so downstream
    diagnostics for composite candidates (lever_then_compound etc.) can
    inspect each stage's finite-stroke ratio.
    """

    input_port: str
    output_port: str
    ratio: float
    signed_ratio: float
    sign_ok: Optional[bool]
    final_input_stroke_mm: float
    final_output_stroke_mm: float


@dataclass(frozen=True)
class FiniteStrokeResult:
    """Outcome of an H4 finite-stroke continuation run.

    The trajectory arrays are length ``n_steps + 1``, with index 0 the
    zero initial state and index ``n_steps`` the final converged (or
    last-attempted, on divergence) state. They store the input and output
    nodes' (x, y) positions (translation only - rotational DOFs do not
    contribute to a 2D position trajectory).

    Scalar fields whose definition requires a non-degenerate stroke
    (``finite_transform_ratio``, ``finite_transform_signed_ratio``,
    ``arc_error_to_stroke_ratio``) are :data:`numpy.nan` when the
    relevant denominator is below ``_INPUT_STROKE_NOISE_FLOOR_MM`` or the
    solver diverged before finishing. The transform ratios use the DSL
    convention (``input/output``); the noise-floor check is on
    ``|final_output_stroke_mm|`` (the denominator).

    ``finite_transform_sign_ok`` is tri-state (``Optional[bool]``):

    - ``True`` if a matching ``motion_transforms`` record was found AND
      the sign of ``finite_transform_ratio`` matches the expected sign.
    - ``False`` if a matching record was found AND the signs disagree
      (with non-NaN ratio).
    - ``None`` if the model has no matching ``motion_transforms`` record
      (no expected-sign witness available) OR the ratio is NaN. H5
      should treat ``None`` as informational only / no expected-sign
      witness, NOT as a verdict failure.

    Note: H5's ``verify_top_n`` should COMPOSE this result (e.g., as a
    field within a higher-level ``VerificationResult`` that also includes
    verdict, diagnostics, and archive plumbing) rather than rename or
    wrap it.
    """

    output_trajectory_mm: np.ndarray
    input_trajectory_mm: np.ndarray
    final_input_stroke_mm: float
    final_output_stroke_mm: float
    finite_transform_ratio: float
    finite_transform_signed_ratio: float
    finite_transform_sign_ok: Optional[bool]
    arc_error_mm: float
    arc_error_to_stroke_ratio: float
    # DEPRECATED 2026-05-09 (Q42 option B): uses the OUT-OF-PLANE plate-thickness
    # fiber `h_plate/2`, which is wrong for in-plane bending. Use
    # `bending_stress_proxy_in_plane_mpa` for any new code; this field is preserved
    # for research-trail provenance with Day 38-41 archives only.
    stress_proxy_mpa: float
    converged: bool
    failure_reason: str | None
    n_steps: int
    iterations_per_step: list[int]
    residual_norm_per_step: list[float]
    solver_constants: dict
    # Internals retained for artifact writers; not part of the merged-
    # plan public contract but useful for diagnostics.
    scale_target: float = 0.0
    # Q42 (2026-05-09, option B): correct in-plane bending stress proxy using
    # fiber c = sqrt(3*I_z/A) = t/2 (in-plane blade half-thickness) instead of
    # the legacy h_plate/2 (out-of-plane). Default 0.0 for backward-compat
    # with existing JSON archives that load via FiniteStrokeResult(**payload).
    bending_stress_proxy_in_plane_mpa: float = 0.0
    scale_per_step: list[float] = field(default_factory=list)
    input_dof: tuple[str, int] = ("", 0)
    output_dof: tuple[str, int] = ("", 0)
    # Per-witness finite-stroke metrics (one entry per
    # ``model.witness_motion_transforms`` record whose endpoints resolve
    # to real model nodes). Empty tuple for primitive (single-stage)
    # candidates. See :class:`WitnessTransformResult`.
    witness_transforms: tuple[WitnessTransformResult, ...] = ()
    # Q35 rotation diagnostic (Day 36 reviewer Finding 3). Pass-through
    # from the underlying :class:`CorotationalResult`; no recomputation.
    # Diagnostic-only -- does not change verifier behavior. See
    # :func:`flexure_designer_gen3.nonlinear_corotational.compute_max_element_rotation_diagnostic`
    # for the definition.
    max_abs_element_rotation_rad: float = 0.0
    max_abs_element_rotation_element_id: str = ""
    max_abs_element_rotation_step: int = 0
    max_abs_element_rotation_warn: bool = False
    # Unwrapped Q35 diagnostics (Day 37 reviewer Finding 2, 2026-05-08).
    # Pass-through from CorotationalResult, no recomputation. The wrapped
    # diagnostic above cannot witness wrap-pi aliasing on local nodal
    # rotations; these fields can. Diagnostic-only.
    max_abs_unwrapped_chord_rotation_rad: float = 0.0
    max_abs_unwrapped_chord_rotation_element_id: str = ""
    max_abs_unwrapped_chord_rotation_step: int = 0
    max_abs_unwrapped_theta_bar_rad: float = 0.0
    max_abs_unwrapped_theta_bar_element_id: str = ""
    max_abs_unwrapped_theta_bar_step: int = 0
    max_sum_stress_mpa: float | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def expected_sign_for(
    model: NonlinearModel,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
) -> int | None:
    """Return +1 / -1 / None for the expected sign of the finite transform ratio.

    This is the **single source of truth** for the sign/ratio convention used
    throughout the nonlinear finite-stroke pipeline.  Convention: the finite
    transform ratio is ``input_displacement / output_displacement``
    (DSL-pinned, ``MotionTransform.ratio_input_to_output``).  A
    ``sign="same"`` record means input and output move in the same direction
    → expected sign +1; ``sign="opposite"`` → expected sign -1.

    Looks up ``model.motion_transforms`` for a record whose
    ``input_port``/``output_port`` and DOF letter (mapped from dof_index
    via ``{0: 'x', 1: 'y', 2: 'theta'}``) match the requested DOFs. If no
    record is found, returns ``None`` (caller treats sign_ok as
    informational only — NOT a verdict failure).

    This function is public so that downstream scorers (e.g.
    ``finite_stroke_stress_scorer``) can import it rather than replicate
    the lookup logic and risk sign-convention drift.
    """
    dof_letter = {0: "x", 1: "y", 2: "theta"}
    in_node, in_idx = input_dof
    out_node, out_idx = output_dof
    in_letter = dof_letter[in_idx]
    out_letter = dof_letter[out_idx]
    for mt in model.motion_transforms:
        if (
            mt.get("input_port") == in_node
            and mt.get("output_port") == out_node
            and mt.get("input_dof") == in_letter
            and mt.get("output_dof") == out_letter
        ):
            sign_label = mt.get("sign", "same")
            return -1 if sign_label == "opposite" else 1
    return None


def _compute_witness_transform_results(
    model: NonlinearModel,
    cr: CorotationalResult,
) -> tuple[WitnessTransformResult, ...]:
    """Build per-witness :class:`WitnessTransformResult` from the CR state.

    Mirrors the linear evaluator's ``_add_transform_ratios`` per-record
    contract for the finite-stroke continuation. For each entry in
    ``model.witness_motion_transforms`` whose ``input_port`` and
    ``output_port`` resolve to declared model nodes, computes the
    final-step DSL-convention ratio (``abs(input/output)``), the signed
    counterpart, and a tri-state ``sign_ok`` against the witness's
    declared ``sign`` field.

    Lookup failures (port not in dof_map, unknown DOF letter) are
    skipped silently rather than raised: a witness whose ports don't
    resolve is informational-only and shouldn't block H5.
    """
    if not cr.converged:
        return ()
    dof_letter_to_idx = {"x": 0, "y": 1, "theta": 2}
    final_state = cr.trajectory[-1] if cr.trajectory else cr.displacements_mm
    results: list[WitnessTransformResult] = []
    for mt in model.witness_motion_transforms:
        in_port = mt.get("input_port")
        out_port = mt.get("output_port")
        in_letter = mt.get("input_dof", "y")
        out_letter = mt.get("output_dof", "y")
        if in_port not in cr.dof_map or out_port not in cr.dof_map:
            continue
        if in_letter not in dof_letter_to_idx or out_letter not in dof_letter_to_idx:
            continue
        in_dof_idx = dof_letter_to_idx[in_letter]
        out_dof_idx = dof_letter_to_idx[out_letter]
        in_global = cr.dof_map[in_port][in_dof_idx]
        out_global = cr.dof_map[out_port][out_dof_idx]
        final_in = float(final_state[in_global])
        final_out = float(final_state[out_global])
        if abs(final_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
            ratio = float("nan")
            signed_ratio = float("nan")
            sign_ok: Optional[bool] = None
        else:
            signed_ratio = final_in / final_out
            ratio = abs(signed_ratio)
            sign_label = mt.get("sign", "same")
            expected_sign = -1 if sign_label == "opposite" else 1
            sign_ok = bool(signed_ratio * expected_sign > 0.0)
        results.append(
            WitnessTransformResult(
                input_port=str(in_port),
                output_port=str(out_port),
                ratio=ratio,
                signed_ratio=signed_ratio,
                sign_ok=sign_ok,
                final_input_stroke_mm=final_in,
                final_output_stroke_mm=final_out,
            )
        )
    return tuple(results)


def _arc_error_max_perpendicular(traj: np.ndarray) -> float:
    """Return the max perpendicular deviation of a 2D trajectory from the
    chord connecting its endpoints.

    ``traj`` has shape (N, 2). If the chord length is zero (initial == final)
    we return the max distance from the start point instead, which is the
    natural limit and avoids a divide-by-zero in the perpendicular-unit
    construction. Values are in mm.
    """
    if traj.shape[0] < 2:
        return 0.0
    p0 = traj[0]
    pN = traj[-1]
    chord = pN - p0
    chord_len = float(np.linalg.norm(chord))
    if chord_len < _INPUT_STROKE_NOISE_FLOOR_MM:
        # Degenerate: every point of the trajectory is its own
        # max-deviation measurement against the start.
        return float(np.linalg.norm(traj - p0, axis=1).max())
    chord_unit = chord / chord_len
    # 90 deg CCW rotation -> perpendicular unit
    perp_unit = np.array([-chord_unit[1], chord_unit[0]])
    perp_dists = np.abs((traj - p0) @ perp_unit)
    return float(perp_dists.max())


def _stress_proxy_mpa_at_final_step(
    model: NonlinearModel,
    cr: CorotationalResult,
) -> float:
    """Compute ``max_e |M_max_e| * (h/2) / I_z`` at the final CR step.

    Strategy: evaluate each element's local-frame end moments from the
    converged CR displacement state by reusing H3's element-internal-
    force machinery. The local internal force vector ``f_l`` from H3
    carries ``(N, M_a, M_b)`` in its three components; the max bending
    moment magnitude on the element is ``max(|M_a|, |M_b|)``.

    ``h`` (plate thickness, the out-of-plane dimension) is recovered
    from the standard section-property relation ``A = n_blades * t * h``,
    ``I_z = n_blades * h * t**3 / 12``. Solving:

        h = sqrt( A**3 / (12 * n_blades**2 * I_z) )

    This avoids introducing a new ``plate_thickness_mm`` field on
    :class:`CorotationalBeamElement`; the H1 compiler does not currently
    persist plate_thickness on the element directly. If
    ``blade_count`` is zero we fall back to a conservative
    ``h = sqrt(A * 12 * I_z) / A``-style formula that just gives a
    finite stress without claiming physical accuracy; an element with
    zero blades is anyway a fixture-only edge case.
    """
    # Local imports to avoid circular: nonlinear_corotational already
    # imports nonlinear; we reach back for the per-element kinematics.
    from flexure_designer_gen3.nonlinear_corotational import (
        _element_corotational_state,
        _element_local_constitutive,
    )

    u = cr.displacements_mm
    dof_map = cr.dof_map
    nodes_by_name = {n.name: n for n in model.nodes}

    max_proxy = 0.0
    for elem in model.elements:
        # M1.5 (2026-05-12): skip synthetic rigid stubs emitted by the
        # physical_blade_spacing compiler path. Their A=I=1e6 values would
        # produce astronomically large h and artificially dominate the
        # max-stress result. Same filter as nonlinear_stress_sampling.py.
        if elem.family == "rigid_stub":
            continue
        a = nodes_by_name[elem.node_a]
        b = nodes_by_name[elem.node_b]
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        u_elem = np.array([u[ia], u[ja], u[ka], u[ib], u[jb], u[kb]])
        state = _element_corotational_state(
            elem, a.x_mm, a.y_mm, b.x_mm, b.y_mm, u_elem
        )
        C_l, _ = _element_local_constitutive(elem, state.L_0)
        d_l = np.array(
            [state.u_bar, state.theta_a_bar, state.theta_b_bar]
        )
        f_l = C_l @ d_l  # (N_axial, M_a, M_b)
        M_max = float(max(abs(f_l[1]), abs(f_l[2])))

        A = elem.area_mm2
        I_z = elem.inertia_mm4
        n_blades = max(int(elem.blade_count), 1)
        # Solve A = n*t*h, I_z = n*h*t^3/12 for h:
        #   h = sqrt( A^3 / (12 * n^2 * I_z) )
        if A > 0.0 and I_z > 0.0:
            h = float(np.sqrt(A**3 / (12.0 * n_blades**2 * I_z)))
        else:
            h = 0.0
        if h <= 0.0 or I_z <= 0.0:
            continue
        proxy = M_max * (h / 2.0) / I_z
        if proxy > max_proxy:
            max_proxy = proxy
    return float(max_proxy)


def _bending_stress_proxy_in_plane_mpa_at_final_step(
    model: NonlinearModel,
    cr: CorotationalResult,
) -> float:
    """Return bending alone for callers of the original scalar helper."""
    return _in_plane_stresses_at_final_step(model, cr)[0]


def _in_plane_stresses_at_final_step(
    model: NonlinearModel,
    cr: CorotationalResult,
) -> tuple[float, float | None]:
    """Return peak bending and peak per-element bending plus absolute axial stress.

    Strategy: same iteration loop and element-internal-force machinery as
    :func:`_stress_proxy_mpa_at_final_step`, but uses the in-plane fiber
    half-distance ``c = sqrt(3 * I_z / A) = t / 2`` (where ``t`` is the
    in-plane blade thickness) instead of the out-of-plane plate half-thickness
    ``h / 2``.

    For a rectangular blade of in-plane thickness ``t`` and out-of-plane
    height ``h`` (with ``n`` blades), ``A = n * t * h`` and
    ``I_z = n * h * t**3 / 12``. Solving for ``t / 2``:

        t = sqrt(12 * I_z / (n * h))
        but more directly: c = sqrt(3 * I_z / A) = t / 2

    This is the correct fiber distance for in-plane bending (bending about
    the strong axis in the XY plane). The legacy :func:`_stress_proxy_mpa_at_final_step`
    uses ``h / 2`` instead, which is the out-of-plane dimension and is typically
    2.8–7.4x larger than ``c`` for typical WLI blade aspect ratios.

    Q42 (option B, 2026-05-09): this is the NEW field; the legacy field is
    preserved byte-for-byte.
    """
    from flexure_designer_gen3.nonlinear_corotational import (
        _element_corotational_state,
        _element_local_constitutive,
    )

    u = cr.displacements_mm
    dof_map = cr.dof_map
    nodes_by_name = {n.name: n for n in model.nodes}

    max_proxy = 0.0
    max_sum = None
    for elem in model.elements:
        # M1.5 (2026-05-12): skip synthetic rigid stubs. Their A=I=1e6 makes
        # c = sqrt(3*I/A) = sqrt(3) ≈ 1.73 mm, so M_stub * 1.73 / 1e6 is tiny
        # — but stubs also carry large constraint forces, so the product could
        # be non-negligible. Exclude explicitly to keep consistent with the
        # sample_element_stresses filter and avoid any stub contribution.
        if elem.family == "rigid_stub":
            continue
        A = elem.area_mm2
        I_z = elem.inertia_mm4
        if A <= 0.0 or I_z <= 0.0:
            continue
        a = nodes_by_name[elem.node_a]
        b = nodes_by_name[elem.node_b]
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        u_elem = np.array([u[ia], u[ja], u[ka], u[ib], u[jb], u[kb]])
        state = _element_corotational_state(
            elem, a.x_mm, a.y_mm, b.x_mm, b.y_mm, u_elem
        )
        C_l, _ = _element_local_constitutive(elem, state.L_0)
        d_l = np.array(
            [state.u_bar, state.theta_a_bar, state.theta_b_bar]
        )
        f_l = C_l @ d_l  # (N_axial, M_a, M_b)
        M_max = float(max(abs(f_l[1]), abs(f_l[2])))

        # In-plane fiber half-distance: c = sqrt(3 * I_z / A) = t / 2
        # where t is the in-plane blade thickness. This is the correct fiber
        # for in-plane bending; the legacy proxy uses h_plate/2 instead.
        c = float(np.sqrt(3.0 * I_z / A))
        if c <= 0.0:
            continue
        proxy = M_max * c / I_z
        if proxy > max_proxy:
            max_proxy = proxy
        total = proxy + abs(float(f_l[0])) / A
        max_sum = total if max_sum is None else max(max_sum, total)
    return float(max_proxy), max_sum


def _build_position_trajectories(
    cr: CorotationalResult,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
) -> tuple[np.ndarray, np.ndarray]:
    """Extract input and output (x, y) trajectories from the CR result.

    Each trajectory is shape ``(n_steps + 1, 2)``. Translation only:
    the rotational DOF is not part of a 2D position trajectory.
    """
    in_node, _ = input_dof
    out_node, _ = output_dof
    in_ux, in_uy, _ = cr.dof_map[in_node]
    out_ux, out_uy, _ = cr.dof_map[out_node]
    in_traj = np.array(
        [(t[in_ux], t[in_uy]) for t in cr.trajectory],
        dtype=float,
    )
    out_traj = np.array(
        [(t[out_ux], t[out_uy]) for t in cr.trajectory],
        dtype=float,
    )
    return in_traj, out_traj


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def verify_finite_stroke(
    model: NonlinearModel,
    *,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
    target_output_stroke_mm: float,
    base_loads: Mapping[str, tuple[float, float, float]],
    fixed_dofs: Sequence[tuple[str, int]],
    n_steps: int | None = None,
    scale_multiplier: float = 1.0,
    **solver_kwargs: Any,
) -> FiniteStrokeResult:
    """Run an H4 finite-stroke continuation on ``model``.

    Parameters
    ----------
    model
        A connected :class:`NonlinearModel`. Pivot moment springs and
        grounded DOFs are pulled from the model via the H1 accessor
        functions; callers do not pass them separately.
    input_dof, output_dof
        ``(node_name, dof_index)`` tuples (``0=ux``, ``1=uy``,
        ``2=theta``) identifying the kinematic input and output the
        finite-stroke metrics are computed against. Must reference
        declared model nodes.
    target_output_stroke_mm
        Desired output stroke at the final step (signed quantity is
        derived from ``base_loads``; the absolute target_value drives
        the scale-target computation).
    base_loads
        Dict ``{node_name: (Fx, Fy, M)}`` representing the *direction*
        of loading. The H4 driver scales this by a single
        ``scale_target`` selected to produce approximately the target
        output stroke at the final continuation step.
    fixed_dofs
        Iterable of ``(node_name, dof_index)`` Dirichlet pins. Pivot
        translational grounding from the H1 accessor is automatically
        appended; callers should not duplicate it here.
    n_steps
        Number of CR continuation steps. Defaults to ``SOLVER_CONSTANTS["n_steps"]``.
    scale_multiplier
        Factor on the linear-estimate load scale; 1.0 (default) is the
        historical behaviour, bit-identical. Used by stroke-matching callers.
    solver_kwargs
        Additional kwargs forwarded to :func:`solve_corotational`
        (``tol_rel``, ``tol_abs``, ``max_iter``, ``line_search_max_backtrack``).

    Returns
    -------
    FiniteStrokeResult

    Notes
    -----
    On divergence, the trajectory arrays are still length ``n_steps + 1``
    (the H3 solver pads with the last accepted state); the post-divergence
    metric fields that require a meaningful final stroke
    (``arc_error_to_stroke_ratio``, ``finite_transform_ratio``,
    ``finite_transform_signed_ratio``) are :data:`numpy.nan`.
    Stress proxy is still computed against the last-attempted state; it
    is informational rather than a pass/fail signal in the diverged case.
    """
    # ---- Resolve solver constants for record-keeping --------------------
    n_steps_used = (
        int(SOLVER_CONSTANTS["n_steps"]) if n_steps is None else int(n_steps)
    )
    if n_steps_used < _MIN_N_STEPS:
        # Reviewer P3 (2026-05-08 packet): with fewer than 5 interior
        # samples the arc-error metric collapses to endpoint chord
        # geometry and silently reports 0.0 on curved trajectories.
        # Refuse at API entry rather than emit a meaningless metric.
        raise ValueError(
            f"verify_finite_stroke requires n_steps >= {_MIN_N_STEPS} for "
            f"meaningful arc error; got n_steps={n_steps_used}"
        )
    constants_record = {
        "tol_rel": float(
            solver_kwargs.get("tol_rel", SOLVER_CONSTANTS["tol_rel"])
        ),
        "tol_abs": float(
            solver_kwargs.get("tol_abs", SOLVER_CONSTANTS["tol_abs"])
        ),
        "max_iter": int(
            solver_kwargs.get("max_iter", SOLVER_CONSTANTS["max_iter"])
        ),
        "n_steps": n_steps_used,
        "line_search_max_backtrack": int(
            solver_kwargs.get(
                "line_search_max_backtrack",
                SOLVER_CONSTANTS["line_search_max_backtrack"],
            )
        ),
    }

    # Auto-append pivot constraints from the model's H1 records.
    # Dedup is intentional: if a caller explicitly passes a DOF that the
    # pivot already grounds, we want a single entry, not a duplicate that
    # the downstream Dirichlet routine has to tolerate.
    combined = list(fixed_dofs) + list(get_pivot_grounded_dofs(model))
    full_fixed: list[tuple[str, int]] = list(dict.fromkeys(combined))
    moment_springs = get_pivot_moment_springs(model)

    out_node, out_idx = output_dof
    in_node, in_idx = input_dof

    # ---- Pass 1: linear estimate of scale_target ------------------------
    h2 = solve_linear_frame(
        model,
        loads=dict(base_loads),
        fixed_dofs=full_fixed,
        moment_springs=moment_springs,
    )
    out_dof_idx_global = h2.dof_map[out_node][out_idx]
    u_lin_out = float(h2.displacements_mm[out_dof_idx_global])
    if abs(u_lin_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
        # base_loads produces no measurable output under linear analysis;
        # we fall back to scale=1 so downstream still sees a real CR run
        # and the failure surfaces as "trivial output" rather than crash.
        scale_target = 1.0
    else:
        scale_target = float(target_output_stroke_mm) / abs(u_lin_out)
    scale_target = scale_target * float(scale_multiplier)

    # ---- Pass 2: CR continuation ---------------------------------------
    scaled_loads = {
        node: tuple(scale_target * c for c in components)
        for node, components in base_loads.items()
    }
    cr = solve_corotational(
        model,
        loads=scaled_loads,
        fixed_dofs=full_fixed,
        moment_springs=moment_springs,
        n_steps=n_steps_used,
        **solver_kwargs,
    )

    # ---- Trajectory extraction -----------------------------------------
    in_traj, out_traj = _build_position_trajectories(
        cr, input_dof, output_dof
    )

    # final_*_stroke is signed: project the final-minus-initial position
    # onto the requested DOF (x or y axis). For dof_idx 0 (ux) we use
    # x-coord, for 1 (uy) we use y-coord; rotational DOFs do not
    # contribute to a 2D position trajectory.
    def _signed_final(traj: np.ndarray, dof_idx: int) -> float:
        if dof_idx == 0:
            return float(traj[-1, 0] - traj[0, 0])
        if dof_idx == 1:
            return float(traj[-1, 1] - traj[0, 1])
        # theta DOF case: pull from CR displacement directly.
        return float("nan")

    final_in = _signed_final(in_traj, in_idx)
    final_out = _signed_final(out_traj, out_idx)
    if in_idx == 2:
        final_in = float(cr.displacements_mm[cr.dof_map[in_node][2]])
    if out_idx == 2:
        final_out = float(cr.displacements_mm[cr.dof_map[out_node][2]])

    # ---- Transform ratio (DSL convention: input/output) ----------------
    # Reviewer P1 (2026-05-08 packet) pinned this convention. Magnitude
    # metric is abs(in/out); signed metric carries the sign for sign_ok.
    # Noise-floor guard is on |final_out| (the denominator), not |final_in|.
    if (
        not cr.converged
        or abs(final_out) < _INPUT_STROKE_NOISE_FLOOR_MM
    ):
        finite_ratio = float("nan")
        finite_signed_ratio = float("nan")
    else:
        finite_signed_ratio = final_in / final_out
        finite_ratio = abs(finite_signed_ratio)

    expected_sign = expected_sign_for(model, input_dof, output_dof)
    sign_ok: Optional[bool]
    if expected_sign is None or np.isnan(finite_signed_ratio):
        # Tri-state: no expected-sign witness, or no usable ratio. H5
        # treats this as informational only, NOT as a verdict failure.
        sign_ok = None
    else:
        sign_ok = bool(finite_signed_ratio * expected_sign > 0.0)

    # ---- Arc error -----------------------------------------------------
    if cr.converged and abs(final_out) >= _INPUT_STROKE_NOISE_FLOOR_MM:
        arc_err_mm = _arc_error_max_perpendicular(out_traj)
        arc_err_ratio = arc_err_mm / abs(final_out)
    else:
        arc_err_mm = float("nan")
        arc_err_ratio = float("nan")

    # ---- Stress proxy (always computed against last-attempted state) ---
    stress_proxy = _stress_proxy_mpa_at_final_step(model, cr)
    bending_stress_proxy_in_plane, max_sum = _in_plane_stresses_at_final_step(model, cr)

    # ---- Per-step scale record (for trajectory CSV) --------------------
    scale_per_step = [
        float(k * scale_target / n_steps_used) for k in range(n_steps_used + 1)
    ]

    # ---- Witness transform metrics (P2 from 2026-05-08 reviewer) -------
    witness_results = _compute_witness_transform_results(model, cr)

    return FiniteStrokeResult(
        output_trajectory_mm=out_traj,
        input_trajectory_mm=in_traj,
        final_input_stroke_mm=final_in,
        final_output_stroke_mm=final_out,
        finite_transform_ratio=finite_ratio,
        finite_transform_signed_ratio=finite_signed_ratio,
        finite_transform_sign_ok=sign_ok,
        arc_error_mm=arc_err_mm,
        arc_error_to_stroke_ratio=arc_err_ratio,
        stress_proxy_mpa=stress_proxy,
        bending_stress_proxy_in_plane_mpa=bending_stress_proxy_in_plane,
        max_sum_stress_mpa=max_sum,
        converged=cr.converged,
        failure_reason=cr.failure_reason if cr.failure_reason else None,
        n_steps=n_steps_used,
        iterations_per_step=list(cr.iterations_per_step),
        residual_norm_per_step=list(cr.residual_norm_per_step),
        solver_constants=constants_record,
        scale_target=float(scale_target),
        scale_per_step=scale_per_step,
        input_dof=tuple(input_dof),
        output_dof=tuple(output_dof),
        witness_transforms=witness_results,
        # Q35 rotation diagnostic pass-through (Day 36 reviewer Finding 3).
        max_abs_element_rotation_rad=float(cr.max_abs_element_rotation_rad),
        max_abs_element_rotation_element_id=str(
            cr.max_abs_element_rotation_element_id
        ),
        max_abs_element_rotation_step=int(cr.max_abs_element_rotation_step),
        max_abs_element_rotation_warn=bool(cr.max_abs_element_rotation_warn),
        # Unwrapped Q35 diagnostics (Day 37 reviewer Finding 2,
        # 2026-05-08). Pass-through, no recomputation.
        max_abs_unwrapped_chord_rotation_rad=float(
            cr.max_abs_unwrapped_chord_rotation_rad
        ),
        max_abs_unwrapped_chord_rotation_element_id=str(
            cr.max_abs_unwrapped_chord_rotation_element_id
        ),
        max_abs_unwrapped_chord_rotation_step=int(
            cr.max_abs_unwrapped_chord_rotation_step
        ),
        max_abs_unwrapped_theta_bar_rad=float(
            cr.max_abs_unwrapped_theta_bar_rad
        ),
        max_abs_unwrapped_theta_bar_element_id=str(
            cr.max_abs_unwrapped_theta_bar_element_id
        ),
        max_abs_unwrapped_theta_bar_step=int(
            cr.max_abs_unwrapped_theta_bar_step
        ),
    )


# ---------------------------------------------------------------------------
# Artifact writers
# ---------------------------------------------------------------------------


def _ensure_dir(path: Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_finite_stroke_artifacts(
    result: FiniteStrokeResult,
    run_dir: Path | str,
) -> dict[str, Path]:
    """Write the H4 artifacts under ``run_dir`` using the H0 filename
    constants.

    Produces:

    * ``nonlinear_trajectory.csv`` - per-step record with columns
      ``step, scale, input_x, input_y, output_x, output_y, residual_norm,
      iter_count``. ``residual_norm`` and ``iter_count`` for step 0
      (the zero initial state) are reported as ``0.0`` and ``0``
      respectively because no Newton iteration was taken.
    * ``nonlinear_load_steps.json`` - run metadata: ``n_steps``,
      ``scale_target``, ``solver_constants`` block.
    * ``nonlinear_metrics.json`` - the scalar fields of
      :class:`FiniteStrokeResult`.

    Returns a dict of ``{logical_name: written_path}``.
    """
    out_dir = _ensure_dir(Path(run_dir))
    paths: dict[str, Path] = {}

    # --- trajectory CSV ----
    traj_path = out_dir / ARTIFACT_FILENAMES["trajectory"]
    n_pts = result.output_trajectory_mm.shape[0]
    iters = list(result.iterations_per_step)
    residuals = list(result.residual_norm_per_step)
    with traj_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(_TRAJECTORY_COLUMNS)
        for k in range(n_pts):
            in_xy = result.input_trajectory_mm[k]
            out_xy = result.output_trajectory_mm[k]
            scale = (
                result.scale_per_step[k]
                if k < len(result.scale_per_step)
                else float("nan")
            )
            if k == 0:
                resid = 0.0
                iter_count = 0
            else:
                # CR records iters/residuals[0..n_steps-1] for steps 1..n_steps
                idx = k - 1
                resid = float(residuals[idx]) if idx < len(residuals) else float("nan")
                iter_count = int(iters[idx]) if idx < len(iters) else 0
            writer.writerow(
                [
                    k,
                    f"{scale:.10e}",
                    f"{in_xy[0]:.10e}",
                    f"{in_xy[1]:.10e}",
                    f"{out_xy[0]:.10e}",
                    f"{out_xy[1]:.10e}",
                    f"{resid:.10e}",
                    iter_count,
                ]
            )
    paths["trajectory"] = traj_path

    # --- load steps JSON ----
    load_steps_path = out_dir / ARTIFACT_FILENAMES["load_steps"]
    load_steps_payload = {
        "n_steps": result.n_steps,
        "scale_target": result.scale_target,
        "scale_per_step": list(result.scale_per_step),
        "solver_constants": dict(result.solver_constants),
        "iterations_per_step": list(result.iterations_per_step),
        "residual_norm_per_step": list(result.residual_norm_per_step),
    }
    load_steps_path.write_text(
        dumps_strict(load_steps_payload, indent=2, sort_keys=True)
    )
    paths["load_steps"] = load_steps_path

    # --- metrics JSON ----
    metrics_path = out_dir / ARTIFACT_FILENAMES["metrics"]

    def _json_safe(v: float) -> Any:
        if isinstance(v, float):
            if np.isnan(v):
                return None
            if np.isinf(v):
                return None
        return v

    metrics_payload = {
        "converged": bool(result.converged),
        "failure_reason": result.failure_reason,
        "n_steps": result.n_steps,
        "final_input_stroke_mm": _json_safe(result.final_input_stroke_mm),
        "final_output_stroke_mm": _json_safe(result.final_output_stroke_mm),
        "finite_transform_ratio": _json_safe(result.finite_transform_ratio),
        "finite_transform_signed_ratio": _json_safe(
            result.finite_transform_signed_ratio
        ),
        # Tri-state Optional[bool]: serialize None as JSON null so H5
        # consumers can distinguish "no expected-sign witness" from a
        # genuine sign mismatch.
        "finite_transform_sign_ok": (
            None
            if result.finite_transform_sign_ok is None
            else bool(result.finite_transform_sign_ok)
        ),
        "arc_error_mm": _json_safe(result.arc_error_mm),
        "arc_error_to_stroke_ratio": _json_safe(
            result.arc_error_to_stroke_ratio
        ),
        "stress_proxy_mpa": _json_safe(result.stress_proxy_mpa),
        # Q42 (2026-05-09): in-plane bending stress proxy (correct fiber c=t/2).
        "bending_stress_proxy_in_plane_mpa": _json_safe(
            result.bending_stress_proxy_in_plane_mpa
        ),
        # Q35 rotation diagnostic (Day 36 reviewer Finding 3). Persisted
        # so post-hoc archive audits can answer "did any element rotate
        # past 1.0 rad on this candidate" without re-running the solver.
        "max_abs_element_rotation_rad": _json_safe(
            result.max_abs_element_rotation_rad
        ),
        "max_abs_element_rotation_element_id": (
            result.max_abs_element_rotation_element_id
        ),
        "max_abs_element_rotation_step": int(
            result.max_abs_element_rotation_step
        ),
        "max_abs_element_rotation_warn": bool(
            result.max_abs_element_rotation_warn
        ),
        # Unwrapped Q35 diagnostics (Day 37 reviewer Finding 2, 2026-05-08).
        # Persisted so post-hoc archive audits can answer "did the
        # unwrapped local rotation enter wrap-alias territory" without
        # re-running the solver.
        "max_abs_unwrapped_chord_rotation_rad": _json_safe(
            result.max_abs_unwrapped_chord_rotation_rad
        ),
        "max_abs_unwrapped_chord_rotation_element_id": (
            result.max_abs_unwrapped_chord_rotation_element_id
        ),
        "max_abs_unwrapped_chord_rotation_step": int(
            result.max_abs_unwrapped_chord_rotation_step
        ),
        "max_abs_unwrapped_theta_bar_rad": _json_safe(
            result.max_abs_unwrapped_theta_bar_rad
        ),
        "max_abs_unwrapped_theta_bar_element_id": (
            result.max_abs_unwrapped_theta_bar_element_id
        ),
        "max_abs_unwrapped_theta_bar_step": int(
            result.max_abs_unwrapped_theta_bar_step
        ),
        "input_dof": list(result.input_dof),
        "output_dof": list(result.output_dof),
        "scale_target": _json_safe(result.scale_target),
        "solver_constants": dict(result.solver_constants),
        # Per-witness finite-stroke metrics (P2 from 2026-05-08 reviewer
        # packet). Empty list for primitive single-stage candidates.
        "witness_transforms": [
            {
                "input_port": w.input_port,
                "output_port": w.output_port,
                "ratio": _json_safe(w.ratio),
                "signed_ratio": _json_safe(w.signed_ratio),
                "sign_ok": (None if w.sign_ok is None else bool(w.sign_ok)),
                "final_input_stroke_mm": _json_safe(w.final_input_stroke_mm),
                "final_output_stroke_mm": _json_safe(w.final_output_stroke_mm),
            }
            for w in result.witness_transforms
        ],
    }
    metrics_path.write_text(
        dumps_strict(metrics_payload, indent=2, sort_keys=True)
    )
    paths["metrics"] = metrics_path

    return paths
