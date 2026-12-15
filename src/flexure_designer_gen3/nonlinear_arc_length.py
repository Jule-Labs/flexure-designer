"""Arc-length continuation for the co-rotational 2D frame solver.

Implements Crisfield's CYLINDRICAL arc-length method (Crisfield,
"Non-linear Finite Element Analysis of Solids and Structures", Vol 1,
Ch 9, 1991).  This augments the load-controlled Newton-Raphson (NR) solver
with an arc-length constraint so the path tracer can traverse limit points
(snap-through / snap-back) where the load-controlled tangent stiffness
becomes singular.

Method overview
---------------
State vector: (u, λ) where u ∈ ℝⁿ is the displacement vector and λ is
a dimensionless load factor that scales a fixed reference load vector
f_ref.  At each step we seek (u + Δu, λ + Δλ) satisfying:

    g(u, λ) = f_int(u) − λ f_ref = 0           (equilibrium)
    c(Δu, Δλ) = ||Δu||² + Δλ² β² − ds² = 0    (arc constraint)

where ds is the prescribed arc-length and β is a scaling factor that
normalises the load-DOF (here β = 0, i.e., the cylindrical formulation
that uses only the displacement increment in the arc constraint — the
simplest branch-following variant and the one Crisfield recommends for
mechanical problems with well-defined reference forces).

Predictor: tangent-direction step scaled to arc-length ds.
Corrector: solve the augmented (n+1) × (n+1) system iteratively via
the Crisfield partitioned scheme (avoids building the full augmented
matrix; two K_bc solves per corrector iteration instead of one).

Branch-following sign heuristic: the sign of Δλ in the predictor is
chosen so that the dot product of the new tangent direction with the
previous tangent direction is positive (standard sign rule, Crisfield
Vol 1 §9.4).  This keeps the solver on the same branch through the limit
point rather than doubling back.

Limitations (BEAM / co-rotational fidelity ONLY)
-------------------------------------------------
- No realized-continuum (realized-FEA) fidelity.  These are beam-model
  numbers.
- No Riks spherical arc-length (spherical adds a quadratic root
  selection complication; cylindrical is sufficient for the snap-through
  use case and more numerically robust for small ds).
- No adaptive ds rescaling between steps (fixed ds supplied by caller).
- Only zero-displacement Dirichlet BCs are supported (consistent with
  the rest of the nonlinear solver stack).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

import numpy as np

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
)
from flexure_designer_gen3.nonlinear_corotational import (
    corotational_internal_force_and_tangent,
    _apply_dirichlet,
    _resolve_fixed_indices,
)
from flexure_designer_gen3.nonlinear_linear_solve import (
    LinearSolveError,
    _build_dof_map,
    _build_load_vector,
)


__all__ = [
    "ArcLengthResult",
    "solve_arc_length",
]


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class ArcLengthResult:
    """Result of an arc-length continuation solve.

    Attributes
    ----------
    trajectory
        List of displacement vectors (np.ndarray of shape (n_dof,))
        at each arc step.  trajectory[0] is always the zero-displacement
        initial state.
    lambda_trajectory
        List of load factor values λ at each arc step, same length as
        trajectory.  λ=0 at step 0, λ=1 at full reference load.
    converged
        True iff all steps converged (no corrector exhausted max_iter
        without meeting residual tolerance).
    failure_reason
        Empty string on success; diagnostic string on the first failure.
    dof_map
        {node_name: (ux_idx, uy_idx, theta_idx)} for indexing trajectory
        entries.

    Derived figures of merit (computed by solve_arc_length from the
    force-displacement curve reconstructed from trajectory/lambda):

    snap_through_force_n
        The peak absolute force (N) projected onto the reference load
        direction before the first limit point (load drops after this).
        None if no limit point detected.
    second_stable_u_mm
        Output-DOF displacement at a genuine STABLE second equilibrium — a
        force-zero crossing AFTER the limit point where the force returns
        POSITIVE (re-stiffening into the second well), interpolated.  None if
        the trace does not reach a re-stiffened second well (e.g. a single-load
        benchmark traced only past the unstable mid-branch).  NOT the final
        traced point.
    energy_barrier_n_mm
        Snap-through energy barrier ∫ F du from the start to the FIRST
        force-zero crossing after the limit point (the peak of cumulative
        work), interpolated at the crossing.  None if the force never returns
        to zero in the traced range.
    negative_stiffness_range
        List of arc-step indices where the incremental stiffness
        dF/du is negative (the negative-stiffness region on the F-D curve).
        Empty if no negative-stiffness region detected.
    """

    trajectory: list[np.ndarray]
    lambda_trajectory: list[float]
    converged: bool
    failure_reason: str
    dof_map: dict[str, tuple[int, int, int]]
    snap_through_force_n: float | None = None
    second_stable_u_mm: float | None = None
    energy_barrier_n_mm: float | None = None
    negative_stiffness_range: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialise to a JSON-compatible dict.

        np.ndarray trajectory entries are stored as lists of floats.
        """
        def _arr(a: np.ndarray) -> list[float]:
            return [float(x) for x in a]

        return {
            "converged": self.converged,
            "failure_reason": self.failure_reason,
            "n_steps_traced": len(self.trajectory) - 1,
            "lambda_trajectory": [float(l) for l in self.lambda_trajectory],
            "trajectory": [_arr(u) for u in self.trajectory],
            "snap_through_force_n": (
                float(self.snap_through_force_n)
                if self.snap_through_force_n is not None
                else None
            ),
            "second_stable_u_mm": (
                float(self.second_stable_u_mm)
                if self.second_stable_u_mm is not None
                else None
            ),
            "energy_barrier_n_mm": (
                float(self.energy_barrier_n_mm)
                if self.energy_barrier_n_mm is not None
                else None
            ),
            "negative_stiffness_range": list(self.negative_stiffness_range),
            "dof_map": {k: list(v) for k, v in self.dof_map.items()},
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _solve_free(
    K_bc: np.ndarray,
    rhs: np.ndarray,
) -> np.ndarray:
    """Solve K_bc x = rhs; raise LinearSolveError on singular K_bc."""
    try:
        return np.linalg.solve(K_bc, rhs)
    except np.linalg.LinAlgError as exc:
        raise LinearSolveError(f"singular tangent: {exc}") from exc


def _derive_fom(
    trajectory: list[np.ndarray],
    lambda_trajectory: list[float],
    f_ref: np.ndarray,
    output_dof: int | None,
) -> tuple[float | None, float | None, float | None, list[int]]:
    """Derive bistable figures of merit from the traced λ–displacement path.

    The TRUE snap-through / limit-point signature is a REVERSAL in the load
    factor λ along the arc: at a limit point, λ reaches a peak and then
    decreases (the equilibrium path "turns back" in load space) as we advance
    the arc parameter.  Negative-stiffness in the λ-space sense is:
    dλ/d(arc_length) < 0 (λ decreasing while displacement advances).

    Do NOT use the sign of dF/du projected on an individual DOF to detect
    snap-through: compression-direction DOFs give dF/du < 0 by sign convention
    even on a stiffening response, producing false-positive negative-stiffness
    detection.

    Parameters
    ----------
    trajectory
        Displacement vectors at each step.
    lambda_trajectory
        Load factors at each step.
    f_ref
        Reference load vector (n_dof,).
    output_dof
        Global DOF index of the output displacement to use for u in F-D.
        If None, uses the DOF of the maximum component of f_ref.

    Returns
    -------
    snap_through_force_n, second_stable_u_mm, energy_barrier_n_mm,
    negative_stiffness_range
    """
    if len(trajectory) < 2:
        return None, None, None, []

    # Reference load magnitude for scaling λ back to force.
    f_ref_mag = float(np.linalg.norm(f_ref))
    if f_ref_mag == 0.0:
        return None, None, None, []

    # Choose output DOF: largest component of f_ref if not specified.
    if output_dof is None:
        output_dof = int(np.argmax(np.abs(f_ref)))

    n = len(trajectory)
    disps = [float(u[output_dof]) for u in trajectory]

    # Negative-stiffness detection: steps where λ DECREASES (dλ < 0) while
    # arc-length advances (displacement changes).  This is the correct
    # limit-point / snap-through signature in arc-length coordinates:
    # the load factor reverses at the limit point and continues to decrease
    # on the post-limit-point branch.
    neg_stiff: list[int] = []
    for i in range(1, n - 1):
        dlam = lambda_trajectory[i + 1] - lambda_trajectory[i]
        if dlam < 0.0:
            neg_stiff.append(i)

    # Snap-through force = λ at the FIRST local maximum in the λ trajectory
    # (the limit-point force, NOT the global maximum which may occur after
    # the arch has snapped and re-stiffened on the inverted configuration).
    # Only report snap_force if a λ-reversal was detected.
    snap_force: float | None = None
    peak_lam_idx: int | None = None
    if neg_stiff:
        # The first negative-stiffness step is the step AFTER the limit point.
        first_neg_step = neg_stiff[0]
        peak_lam_idx = max(
            range(0, first_neg_step + 1),
            key=lambda i: lambda_trajectory[i],
        )
        snap_force = abs(lambda_trajectory[peak_lam_idx]) * f_ref_mag

    # Force–displacement curve along the output DOF.  F = λ × |f_ref|.
    forces = [float(lam) * f_ref_mag for lam in lambda_trajectory]

    def _interp_zero(i: int) -> float:
        """Interpolated output displacement where force crosses zero between
        samples i-1 and i."""
        f0, f1 = forces[i - 1], forces[i]
        d0, d1 = disps[i - 1], disps[i]
        denom = f0 - f1
        frac = (f0 / denom) if denom != 0.0 else 0.0
        return d0 + frac * (d1 - d0)

    # Codex F1 (2026-06-17): the old code returned disps[-1] (the FINAL traced
    # point, where the force was still large — NOT an equilibrium) as
    # "second_stable", and integrated energy to a non-interpolated index.  Both
    # are fixed here around the INTERPOLATED force-zero crossings:
    #   energy_barrier = ∫F du from the start to the FIRST force-zero crossing
    #     after the limit point (the peak of cumulative work = the snap-through
    #     barrier).  None if the force never returns to zero in the traced range.
    #   second_stable  = a LATER force-zero crossing where the force returns
    #     POSITIVE (re-stiffening into the second well = a genuine STABLE second
    #     equilibrium).  None if the trace does not reach a re-stiffened well
    #     (e.g. a single-load benchmark that only traces past the unstable mid-
    #     branch) — reported as None rather than fabricated from the last point.
    barrier: float | None = None
    second_u: float | None = None
    if peak_lam_idx is not None:
        first_cross: int | None = None
        for i in range(peak_lam_idx + 1, len(forces)):
            if forces[i - 1] > 0.0 >= forces[i]:
                first_cross = i
                break
        if first_cross is not None:
            u_cross = _interp_zero(first_cross)
            total = 0.0
            for i in range(1, first_cross):
                total += (forces[i - 1] + forces[i]) * 0.5 * (disps[i] - disps[i - 1])
            total += (forces[first_cross - 1] + 0.0) * 0.5 * (u_cross - disps[first_cross - 1])
            barrier = float(total)
            for j in range(first_cross + 1, len(forces)):
                if forces[j - 1] < 0.0 <= forces[j]:
                    second_u = float(_interp_zero(j))
                    break

    return snap_force, second_u, barrier, neg_stiff


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def solve_arc_length(
    model: NonlinearModel,
    *,
    loads_ref: Mapping[str, tuple[float, float, float]],
    fixed_dofs: Iterable[tuple[str, int]] = (),
    moment_springs: Sequence[Mapping] | None = None,
    arc_length_ds: float = 0.5,
    max_arc_steps: int = 80,
    tol_rel: float = 1e-4,
    tol_abs: float = 1e-9,
    max_iter: int = 25,
    output_dof_for_fom: int | None = None,
) -> ArcLengthResult:
    """Trace the force-displacement path through limit points.

    Uses Crisfield's CYLINDRICAL arc-length method to follow the
    equilibrium path past snap-through limit points where the
    load-controlled Newton-Raphson solver diverges.

    Parameters
    ----------
    model
        Assembled :class:`NonlinearModel`.  Must not be empty.
    loads_ref
        Reference nodal loads {node_name: (Fx, Fy, M)}.  These define
        the direction of loading; the magnitude is scaled by the load
        factor λ which the solver tracks as an additional unknown.
    fixed_dofs
        Iterable of (node_name, dof_index) Dirichlet constraints.
    moment_springs
        Optional rotational springs (same format as solve_corotational).
    arc_length_ds
        Arc-length step size ds (mm displacement units, since β=0 in
        the cylindrical formulation and Δλ carries no dimension-free
        weight).  Smaller ds = more steps through the limit point but
        slower.  Typical range: 0.1–2.0 mm.
    max_arc_steps
        Maximum number of arc-length steps.  The solver stops when
        converged steps reach this limit OR when the equilibrium path
        is fully traced (λ returns near zero after a snap).
    tol_rel, tol_abs
        Convergence tolerances on the equilibrium residual, same
        semantics as solve_corotational.
    max_iter
        Maximum corrector Newton iterations per step.
    output_dof_for_fom
        Global DOF index to use as the "output displacement" when
        computing figures of merit (snap force, energy barrier).
        If None, uses the DOF with the largest reference load component.

    Returns
    -------
    ArcLengthResult
        Contains the full trajectory and derived bistable figures of merit.

    Raises
    ------
    LinearSolveError
        If the model is empty or the reference load is zero.
    """
    if not model.nodes:
        raise LinearSolveError("empty model: zero nodes")

    dof_map = _build_dof_map(model)
    n_dof = 3 * len(model.nodes)
    fixed_indices = _resolve_fixed_indices(fixed_dofs, dof_map)

    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_indices] = False

    f_ref = _build_load_vector(loads_ref, dof_map, n_dof)
    f_ref_mag = float(np.linalg.norm(f_ref))
    if f_ref_mag == 0.0:
        raise LinearSolveError("loads_ref is zero — arc-length has no reference direction")

    # State
    u = np.zeros(n_dof)
    lam = 0.0

    trajectory: list[np.ndarray] = [u.copy()]
    lambda_traj: list[float] = [lam]

    converged = True
    failure_reason = ""

    # Previous tangent direction (n_dof+1) for sign heuristic.
    # Initialised to the linear tangent direction at the start.
    prev_tangent: np.ndarray | None = None

    def _residual_norm(R: np.ndarray) -> float:
        return float(np.linalg.norm(R[free_mask]))

    for step in range(max_arc_steps):
        # ---- Predictor -------------------------------------------------------
        # Compute tangent stiffness at current (u, λ).
        f_int, K = corotational_internal_force_and_tangent(
            model, u, moment_springs=moment_springs
        )
        K_bc, _ = _apply_dirichlet(K, np.zeros(n_dof), fixed_indices)

        # Tangent direction: solve K_bc δu_t = f_ref (with f_ref zeroed at
        # fixed DOFs, which _apply_dirichlet would zero anyway).
        f_ref_bc = f_ref.copy()
        for gi in fixed_indices:
            f_ref_bc[gi] = 0.0

        try:
            du_t = _solve_free(K_bc, f_ref_bc)
        except LinearSolveError as exc:
            failure_reason = f"step {step}: predictor singular: {exc}"
            converged = False
            break

        # Cylindrical arc-length predictor: ||du||² = ds²  →  dlam = 0
        # (since β=0, the arc constraint is purely on displacement).
        # Scale du_t so |du_t| = ds.
        du_t_free_norm = float(np.linalg.norm(du_t[free_mask]))
        if du_t_free_norm < 1e-15:
            failure_reason = f"step {step}: predictor direction is zero"
            converged = False
            break

        scale = arc_length_ds / du_t_free_norm

        # Build tentative (n_dof+1) tangent for sign check.
        tangent_candidate_pos = np.append(du_t * scale, scale)  # dlam = scale × 1
        tangent_candidate_neg = np.append(-du_t * scale, -scale)

        if prev_tangent is None:
            # First step: load should increase (dlam > 0).
            chosen_tangent = tangent_candidate_pos
        else:
            dot_pos = float(np.dot(tangent_candidate_pos, prev_tangent))
            dot_neg = float(np.dot(tangent_candidate_neg, prev_tangent))
            chosen_tangent = (
                tangent_candidate_pos if dot_pos >= dot_neg
                else tangent_candidate_neg
            )

        du_pred = chosen_tangent[:n_dof]
        dlam_pred = float(chosen_tangent[n_dof])

        u_pred = u + du_pred
        lam_pred = lam + dlam_pred

        # ---- Corrector -------------------------------------------------------
        # Newton iterations on the augmented system.
        # At each iteration we solve (Crisfield partitioned scheme):
        #
        #   K_bc δu_I = −R + Δλ f_ref         (δu_I : displacement increment)
        #   K_bc δu_II = f_ref                 (δu_II : load-scaling complement)
        #
        # Then the arc constraint gives Δλ_correction, and Δu += δu_I + Δλ δu_II.
        #
        # We track the TOTAL increments Δu = u_corr − u, Δλ = lam_corr − lam
        # so the arc constraint is evaluated w.r.t. the ORIGINAL state (u, λ)
        # at the START of this arc step, consistent with the cylindrical formula.

        u_corr = u_pred.copy()
        lam_corr = lam_pred

        step_converged = False
        step_failure = ""

        for it in range(max_iter):
            f_int_c, K_c = corotational_internal_force_and_tangent(
                model, u_corr, moment_springs=moment_springs
            )
            R = f_int_c - lam_corr * f_ref

            # Apply Dirichlet to K, leaving R open (fixed DOFs are forced to 0
            # by the _apply_dirichlet call on K; the corresponding R entries are
            # zeroed in the residual-norm projection via free_mask).
            K_bc_c, R_bc_c = _apply_dirichlet(K_c, R, fixed_indices)

            R_norm = _residual_norm(R)
            f_ext_norm = abs(lam_corr) * float(np.linalg.norm(f_ref[free_mask]))
            tol = max(tol_abs, tol_rel * max(f_ext_norm, 1.0))

            if R_norm <= tol:
                step_converged = True
                break

            # Partitioned solve — two right-hand-sides:
            #   du_I  solves K δu = −R  (residual correction)
            #   du_II solves K δu = f_ref (load-direction complement)
            try:
                du_I = _solve_free(K_bc_c, -R_bc_c)
                f_ref_bc_c = f_ref.copy()
                for gi in fixed_indices:
                    f_ref_bc_c[gi] = 0.0
                du_II = _solve_free(K_bc_c, f_ref_bc_c)
            except LinearSolveError as exc:
                step_failure = f"step {step} iter {it}: singular corrector: {exc}"
                break

            # Arc-length constraint derivative for Δλ.
            # Cylindrical: c = ||Δu||² - ds²  where Δu = u_corr − u.
            # Consistent linearisation (Crisfield Vol 1, Eq. 9.30):
            #   Δλ = −(c/2 + Δu·du_I) / (Δu·du_II)
            # The c/2 term keeps the corrector ON the prescribed arc, so accepted
            # steps satisfy ||Δu|| ≈ ds (omitting it lets the iterate drift off
            # the arc and over-shoot ds — Codex F2 2026-06-17).
            delta_u_total = u_corr - u  # total displacement increment so far
            c_arc = (
                float(np.dot(delta_u_total[free_mask], delta_u_total[free_mask]))
                - arc_length_ds * arc_length_ds
            )

            denom = float(np.dot(delta_u_total[free_mask], du_II[free_mask]))
            if abs(denom) < 1e-20:
                # du_II is orthogonal to Δu — cylindrical arc can't resolve Δλ.
                # Fall back to constant-λ corrector (pure NR without load update).
                dlam_correction = 0.0
            else:
                numerator = (
                    0.5 * c_arc
                    + float(np.dot(delta_u_total[free_mask], du_I[free_mask]))
                )
                dlam_correction = -numerator / denom

            # Update state.
            u_corr = u_corr + du_I + dlam_correction * du_II
            lam_corr = lam_corr + dlam_correction

        if step_failure:
            failure_reason = step_failure
            converged = False
            break

        if not step_converged:
            failure_reason = (
                f"step {step}: corrector exhausted max_iter={max_iter}; "
                f"R_norm={_residual_norm(f_int_c - lam_corr * f_ref):.4e}"
            )
            converged = False
            break

        # Accept step.
        u = u_corr
        lam = lam_corr
        trajectory.append(u.copy())
        lambda_traj.append(lam)

        # Update previous tangent for the next step's sign heuristic.
        du_step = trajectory[-1] - trajectory[-2]
        dlam_step = lambda_traj[-1] - lambda_traj[-2]
        prev_tangent = np.append(du_step, dlam_step)
        prev_norm = float(np.linalg.norm(prev_tangent))
        if prev_norm > 0.0:
            prev_tangent = prev_tangent / prev_norm

    # Derive bistable figures of merit.
    snap_force, second_u, barrier, neg_stiff = _derive_fom(
        trajectory, lambda_traj, f_ref, output_dof_for_fom
    )

    return ArcLengthResult(
        trajectory=trajectory,
        lambda_trajectory=lambda_traj,
        converged=converged,
        failure_reason=failure_reason,
        dof_map=dict(dof_map),
        snap_through_force_n=snap_force,
        second_stable_u_mm=second_u,
        energy_barrier_n_mm=barrier,
        negative_stiffness_range=neg_stiff,
    )
