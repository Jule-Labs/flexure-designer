"""Phase H3 — co-rotational 2D frame solver with FD-validated tangent.

Reference: Crisfield, "Non-linear Finite Element Analysis of Solids and
Structures", Vol 1 Ch 7 (1991). Standard 2D co-rotational frame element.

Theory in one paragraph
-----------------------
Decompose total displacement into rigid-body motion (rotation + translation
of the element) plus pure deformation in a "co-rotated" frame that follows
the element. Local strains and forces are computed in that frame using the
small-displacement Euler-Bernoulli element law; nothing changes about the
material model. The geometric nonlinearity lives entirely in the kinematic
mapping between local-frame deformation and global-frame DOFs. As a result
the global tangent stiffness has TWO contributions: a "material" part
``K_m = B^T C_l B`` (small-displacement K transformed to the current frame)
and a "geometric" part ``K_g`` arising from the displacement-dependence of
the strain-displacement matrix ``B``. ``K_g`` is identically zero at
``u=0``; the FD test exists to catch sign / coefficient errors in ``K_g``
that small-load tests cannot see.

Local DOF convention
--------------------
The co-rotated frame has 3 DOFs (Crisfield's "natural" coordinates):

    d_l = (u_bar, theta_bar_a, theta_bar_b)

with ``u_bar = L_n - L_0`` (axial stretch), and ``theta_bar_a`` /
``theta_bar_b`` the local nodal rotations after subtracting the rigid-body
rotation ``alpha = beta_n - beta_0``. The corresponding constitutive matrix
is

    C_l = diag( EA/L_0,  4 EI/L_0  with off-diag 2 EI/L_0 in the 2x2 block )

Global DOFs are ``(ux, uy, theta)`` per node; element global DOF ordering
is ``(ux_a, uy_a, theta_a, ux_b, uy_b, theta_b)``.

Strain-displacement matrix
--------------------------
With ``c = cos(beta_n)``, ``s = sin(beta_n)``, ``L_n`` the current chord
length, define

    r = ( -c, -s, 0,  c,  s, 0 )    (unit chord direction in 6D)
    z = ( -s,  c, 0,  s, -c, 0 )    (unit chord-perpendicular in 6D)

Then ``B`` (3 x 6) is

    B[0] = r                       (axial: chord projection of relative disp)
    B[1] = z / L_n + e_3            (rotation a: chord rotation rate + local theta)
    B[2] = z / L_n + e_6            (rotation b)

with ``e_3`` and ``e_6`` the canonical basis vectors at the theta_a and
theta_b slots respectively. Constants drop out under ``d/d(d_g)``.

Geometric stiffness
-------------------
Differentiating ``f_g = B^T f_l`` with respect to global DOFs at fixed
``f_l`` yields, after substituting ``dr/d(d_g) = (1/L_n) z z^T`` and
``dz/d(d_g) = -(1/L_n) r z^T``:

    K_g = (N / L_n) z z^T - ((M_a + M_b) / L_n^2) (r z^T + z r^T)

This is the form whose sign / coefficient the FD test in
``test_nonlinear_h3.py::test_fd_validated_tangent_at_finite_displacement``
locks in.

Out of scope for H3
-------------------
- Element-interior loads (we treat loads as nodal-only).
- Distributed dead load (no body forces).
- Arc-length continuation; we use Newton-Raphson with simple load-step
  continuation and backtracking line search.
- Density-calibrated section property updates inside the solver loop;
  any such adjustment lives in the H1 compiler before solver entry.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

import numpy as np

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    SOLVER_CONSTANTS,
)
from flexure_designer_gen3.nonlinear_linear_solve import (
    LinearSolveError,
    _build_dof_map,
    _build_load_vector,
)


__all__ = [
    "CorotationalResult",
    "solve_corotational",
    "corotational_internal_force_and_tangent",
    "compute_max_element_rotation_diagnostic",
]


# Q35 rotation diagnostic threshold (Day 36 reviewer Finding 3). Soft
# warning flag fires when the worst per-element local rotation ``|alpha|``
# exceeds 1.0 rad. Diagnostic-only; not a hard reject criterion.
_ROTATION_WARN_THRESHOLD_RAD = 1.0


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CorotationalResult:
    """Co-rotational solve outcome.

    Attributes
    ----------
    displacements_mm
        Final converged ``(n_dof,)`` displacement vector in global DOFs
        (``(ux, uy, theta)`` per node, mm / mm / rad). If the solve aborts
        before completing, this is the last successfully-converged state.
    trajectory
        List of length ``n_steps + 1``. Index 0 is the all-zero initial
        state; index ``k`` is the converged displacement at the end of
        load step ``k`` (i.e. with ``k/n_steps`` of the total load
        applied). Index ``n_steps`` equals :attr:`displacements_mm` on
        success.
    converged
        True iff every load step's Newton iteration met the convergence
        criterion — the force-residual tolerance, or the noise-floor
        criterion (Newton correction below displacement resolution with a
        plateau-scale residual; see ``noise_floor_steps``). False if any
        step exhausted ``max_iter`` or hit a fully-backtracked line search
        without residual decrease away from the FP plateau.
    iterations_per_step
        Number of Newton iterations the k-th step took to converge (0 if
        the initial residual was already below tolerance — happens on the
        zero-load case). Length = n_steps.
    residual_norm_per_step
        Final residual norm at convergence for each step. Length = n_steps.
    converged_at_step
        Index of the last step that converged. ``n_steps - 1`` on full
        success; smaller on early divergence; ``None`` if step 0 failed.
    failure_reason
        Empty string on success; else a short diagnostic.
    dof_map
        ``{node_name: (ux_idx, uy_idx, theta_idx)}`` indexing into
        :attr:`displacements_mm` and trajectory entries.
    """

    displacements_mm: np.ndarray
    trajectory: list[np.ndarray]
    converged: bool
    iterations_per_step: list[int]
    residual_norm_per_step: list[float]
    converged_at_step: int | None
    failure_reason: str
    dof_map: Mapping[str, tuple[int, int, int]]
    # Q35 rotation diagnostic (Day 36 reviewer Finding 3). Diagnostic-only;
    # does not change solver behavior. Reports the worst per-element local
    # rotation ``|alpha|`` (output of :func:`_element_corotational_state`)
    # over all converged trajectory states, where it occurred (element_id,
    # step), and a soft warning flag when the maximum exceeds 1.0 rad.
    # The threshold is the soft "search-time surrogate would need wrap-pi
    # awareness here" bar, not a hard reject.
    max_abs_element_rotation_rad: float = 0.0
    max_abs_element_rotation_element_id: str = ""
    max_abs_element_rotation_step: int = 0
    max_abs_element_rotation_warn: bool = False
    # Day 37 Finding 2 (2026-05-08) added the "unwrapped" rotation fields
    # below as a wrap-pi aliasing canary. Q35-v0b fix (2026-05-15,
    # commit fc0de30): these fields now hold per-element cumulative
    # wrapped-delta trajectories — NOT the raw `beta_n - beta_0` or
    # `th_a - alpha_raw` differences that the original Day 37 framing
    # described. The cumulative form is robust to the atan2 branch cut
    # (a blade with initial chord on the ±π boundary no longer reports
    # ±2π for a tiny physical rotation). A genuinely accumulating
    # rotation across continuation steps will still trip the
    # `_Q35_UNWRAPPED_WARN_THRESHOLD_RAD = 1.0` threshold; see
    # `test_q35_positive_control_real_rotation_trips_warning` in
    # `tests/flexure_designer_gen3/test_q35_unwrap_chord_rotation.py`.
    # Diagnostic-only; the wrapped values used in force/tangent
    # assembly are unchanged. Reviewer pinned the field names; do not
    # rename.
    max_abs_unwrapped_chord_rotation_rad: float = 0.0
    max_abs_unwrapped_chord_rotation_element_id: str = ""
    max_abs_unwrapped_chord_rotation_step: int = 0
    max_abs_unwrapped_theta_bar_rad: float = 0.0
    max_abs_unwrapped_theta_bar_element_id: str = ""
    max_abs_unwrapped_theta_bar_step: int = 0
    # Noise-floor convergence provenance (2026-06-12, WLI 2-DOF arc Phase 1).
    # 0-indexed load steps that were accepted via the noise-floor criterion
    # (Newton correction below displacement resolution + residual a small
    # fraction of the internal-force scale) rather than the force-residual
    # tolerance. Informational: such steps ARE converged — the discrete
    # problem reached its floating-point fixed point; the force tolerance
    # was simply below the model's eps-cancellation plateau (stiff rigid
    # stubs, K-diag ratio ~1e6). Empty list on force-tolerance-only runs.
    noise_floor_steps: list[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Element kinematics (co-rotated frame)
# ---------------------------------------------------------------------------


def _element_endpoints(
    nodes_by_name: Mapping[str, "object"],
    elem: CorotationalBeamElement,
) -> tuple[float, float, float, float]:
    """Return ``(x_a, y_a, x_b, y_b)`` for the element's two endpoints.

    Callers pass a precomputed ``{node_name: NonlinearNode}`` map so the
    per-element lookup is O(1) without rebuilding the dict on every call.
    Performance matters once H4 finite-stroke continuation iterates the
    full assembly inside its outer load loop.
    """
    a = nodes_by_name[elem.node_a]
    b = nodes_by_name[elem.node_b]
    return a.x_mm, a.y_mm, b.x_mm, b.y_mm


def _wrap_pi(angle: float) -> float:
    """Wrap an angle to the half-open interval (-pi, pi]."""
    a = (angle + np.pi) % (2.0 * np.pi) - np.pi
    # Ensure the upper bound is +pi rather than -pi for an exact half-period.
    if a <= -np.pi:
        a += 2.0 * np.pi
    return a


@dataclass(frozen=True)
class _CorotationalElementState:
    """Per-element co-rotated kinematic state.

    Carrier object for the quantities that flow from
    :func:`_element_corotational_state` into the element-level internal
    force / tangent assembly. Frozen so the caller cannot quietly mutate
    one field after the rest were computed from it.

    Attributes
    ----------
    L_0
        Undeformed chord length (mm).
    L_n
        Current (deformed) chord length (mm).
    c, s
        Current chord direction cosines, ``c = cos(beta_n)``,
        ``s = sin(beta_n)``.
    beta_0
        Undeformed chord angle (rad).
    beta_n
        Current chord angle (rad).
    alpha
        Rigid-body rotation ``beta_n - beta_0`` wrapped to ``(-pi, pi]``.
    u_bar
        Local axial stretch ``L_n - L_0`` (mm).
    theta_a_bar, theta_b_bar
        Local nodal rotations after subtracting the rigid-body rotation
        ``alpha``, wrapped to ``(-pi, pi]``.
    r
        Unit chord direction expressed in element global DOFs (6,):
        ``(-c, -s, 0, c, s, 0)``.
    z
        Unit chord normal expressed in element global DOFs (6,):
        ``(-s, c, 0, s, -c, 0)``.
    """

    L_0: float
    L_n: float
    c: float
    s: float
    beta_0: float
    beta_n: float
    alpha: float
    u_bar: float
    theta_a_bar: float
    theta_b_bar: float
    r: np.ndarray
    z: np.ndarray
    # Unwrapped variants (Day 37 reviewer Finding 2, 2026-05-08): these
    # capture ``beta_n - beta_0`` and ``th_a/b - alpha_raw`` BEFORE the
    # ``_wrap_pi`` call, so the Q35 wrap-aliasing concern can be witnessed
    # by an outer diagnostic. The wrapped fields above remain the values
    # used for force / tangent assembly; the unwrapped fields are
    # diagnostic-only.
    alpha_unwrapped: float = 0.0
    theta_a_bar_unwrapped: float = 0.0
    theta_b_bar_unwrapped: float = 0.0


def _element_corotational_state(
    elem: CorotationalBeamElement,
    x_a: float, y_a: float, x_b: float, y_b: float,
    u_elem: np.ndarray,
) -> _CorotationalElementState:
    """Compute the per-element co-rotated kinematic state.

    Returns a :class:`_CorotationalElementState` carrying ``L_0``, ``L_n``,
    ``c``, ``s`` (current chord direction cosines), ``alpha`` (rigid-body
    rotation), local deformation ``d_l = (u_bar, theta_a_bar,
    theta_b_bar)``, and the 6-vectors ``r`` (chord direction in 6D) and
    ``z`` (chord normal in 6D) used to assemble B and K_g.
    """
    dx0 = x_b - x_a
    dy0 = y_b - y_a
    L_0 = float(np.hypot(dx0, dy0))
    if L_0 <= 0.0:
        raise LinearSolveError(
            f"element {elem.name!r} has zero geometric length"
        )
    beta_0 = float(np.arctan2(dy0, dx0))

    # Current positions: undeformed + nodal translations.
    ux_a, uy_a, th_a = u_elem[0], u_elem[1], u_elem[2]
    ux_b, uy_b, th_b = u_elem[3], u_elem[4], u_elem[5]
    dxn = (x_b + ux_b) - (x_a + ux_a)
    dyn = (y_b + uy_b) - (y_a + uy_a)
    L_n = float(np.hypot(dxn, dyn))
    if L_n <= 0.0:
        raise LinearSolveError(
            f"element {elem.name!r} collapsed to zero length under load"
        )
    beta_n = float(np.arctan2(dyn, dxn))
    c = dxn / L_n
    s = dyn / L_n

    # Rigid-body rotation. We compute the RAW (unwrapped) value first so
    # Day 37 Finding 2 unwrapped diagnostics can witness wrap-pi aliasing
    # before the wrap collapses it; the wrapped value is what enters the
    # force / tangent assembly so theta_bar values stay small even when
    # the absolute rotation passes pi.
    alpha_raw = beta_n - beta_0
    alpha = _wrap_pi(alpha_raw)

    u_bar = L_n - L_0
    theta_a_bar = _wrap_pi(th_a - alpha)
    theta_b_bar = _wrap_pi(th_b - alpha)
    # Unwrapped local-rotation surrogate against the raw chord rotation
    # (no _wrap_pi, no use of the wrapped alpha). Diagnostic-only.
    theta_a_bar_unwrapped = float(th_a) - alpha_raw
    theta_b_bar_unwrapped = float(th_b) - alpha_raw

    r = np.array([-c, -s, 0.0,  c,  s, 0.0])
    z = np.array([-s,  c, 0.0,  s, -c, 0.0])

    return _CorotationalElementState(
        L_0=L_0, L_n=L_n, c=c, s=s,
        beta_0=beta_0, beta_n=beta_n, alpha=alpha,
        u_bar=u_bar,
        theta_a_bar=theta_a_bar, theta_b_bar=theta_b_bar,
        r=r, z=z,
        alpha_unwrapped=float(alpha_raw),
        theta_a_bar_unwrapped=theta_a_bar_unwrapped,
        theta_b_bar_unwrapped=theta_b_bar_unwrapped,
    )


def _element_local_constitutive(elem: CorotationalBeamElement, L_0: float) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(C_l, B_const)``: the 3x3 local constitutive and the 3x6
    constant part of B (the e_3 / e_6 rotation slots; chord-projection
    rows are u-dependent and assembled separately).

    ``C_l[0,0] = EA/L_0``;
    ``C_l[1:,1:] = (EI/L_0) * [[4, 2], [2, 4]]``.
    """
    C = np.zeros((3, 3))
    EA_L = elem.E_mpa * elem.area_mm2 / L_0
    EI_L = elem.E_mpa * elem.inertia_mm4 / L_0
    C[0, 0] = EA_L
    C[1, 1] = 4.0 * EI_L
    C[1, 2] = 2.0 * EI_L
    C[2, 1] = 2.0 * EI_L
    C[2, 2] = 4.0 * EI_L
    # Constant part of B: the +1 entries on the local-rotation rows at the
    # theta_a and theta_b slots (indices 2 and 5 in the 6-vector).
    B_const = np.zeros((3, 6))
    B_const[1, 2] = 1.0
    B_const[2, 5] = 1.0
    return C, B_const


def _element_internal_force_and_tangent(
    elem: CorotationalBeamElement,
    x_a: float, y_a: float, x_b: float, y_b: float,
    u_elem: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(f_g, K_t)`` for one element in global DOFs (6,) and (6, 6).

    ``f_g`` is the global internal force from the current state.
    ``K_t = K_m + K_g`` where K_m is the material tangent (the same
    Euler-Bernoulli element K transformed to the current chord frame) and
    K_g is the geometric stiffness (Crisfield Vol 1 Ch 7).
    """
    state = _element_corotational_state(elem, x_a, y_a, x_b, y_b, u_elem)
    L_n = state.L_n
    L_0 = state.L_0
    r = state.r
    z = state.z
    d_l = np.array([state.u_bar, state.theta_a_bar, state.theta_b_bar])

    C_l, B_const = _element_local_constitutive(elem, L_0)

    # Strain-displacement matrix B (3 x 6).
    B = np.zeros((3, 6))
    B[0, :] = r                       # axial: chord-projection
    B[1, :] = z / L_n + B_const[1, :]  # local rotation a
    B[2, :] = z / L_n + B_const[2, :]  # local rotation b

    # Local internal force vector (3,): standard small-displacement element law.
    f_l = C_l @ d_l
    N_axial = f_l[0]
    M_a = f_l[1]
    M_b = f_l[2]

    # Global internal force.
    f_g = B.T @ f_l

    # Material tangent: K_m = B^T C_l B.
    K_m = B.T @ C_l @ B

    # Geometric tangent. The two terms come from differentiating B w.r.t.
    # global DOFs:
    #   dr / d(d_g)   = (1/L_n) z z^T
    #   d(z/L_n)/d(d_g) = -(1/L_n^2) (r z^T + z r^T)
    # Multiplied by f_l[k] and summed:
    #   K_g = (N / L_n) z z^T   -- chord-perpendicular geometric stiffening
    #   K_g += -((M_a + M_b) / L_n^2) (r z^T + z r^T)  -- coupling between
    #         chord-direction and chord-perpendicular due to bending moments
    K_g = (N_axial / L_n) * np.outer(z, z)
    coupling = (M_a + M_b) / (L_n * L_n)
    K_g -= coupling * (np.outer(r, z) + np.outer(z, r))

    K_t = K_m + K_g
    return f_g, K_t


# ---------------------------------------------------------------------------
# Global assembly
# ---------------------------------------------------------------------------


def corotational_internal_force_and_tangent(
    model: NonlinearModel,
    u_global: np.ndarray,
    *,
    moment_springs: Sequence[Mapping] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Assemble the global internal force and tangent stiffness at ``u_global``.

    Pivot moment springs, when present, contribute a linear rotational
    stiffness on the diagonal of the matching theta DOF: the spring force
    is ``K_theta * theta_node``, and its tangent contribution is the
    constant ``K_theta`` on the theta-theta diagonal entry.

    Public-but-narrow surface: the FD-tangent test in
    ``test_nonlinear_h3.py::test_fd_validated_tangent_at_finite_displacement``
    pins the (force, tangent) pairing returned here against a central FD
    column-by-column check. That test cements the contract; renaming or
    re-shaping this function is therefore a public-API change.
    """
    n_dof = u_global.size
    f_int = np.zeros(n_dof)
    K = np.zeros((n_dof, n_dof))
    dof_map = _build_dof_map(model)
    # Cache the {name: NonlinearNode} map once per assembly call so
    # _element_endpoints does not rebuild it for every element.
    nodes_by_name = {n.name: n for n in model.nodes}

    for elem in model.elements:
        x_a, y_a, x_b, y_b = _element_endpoints(nodes_by_name, elem)
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        idx = np.array([ia, ja, ka, ib, jb, kb])
        u_elem = u_global[idx]
        f_g, K_t = _element_internal_force_and_tangent(
            elem, x_a, y_a, x_b, y_b, u_elem
        )
        f_int[idx] += f_g
        # Scatter the 6x6 element tangent into the global matrix.
        K[np.ix_(idx, idx)] += K_t

    if moment_springs:
        for spring in moment_springs:
            node_name = spring["node"]
            K_theta = float(spring["K_theta_N_mm_per_rad"])
            theta_dof = dof_map[node_name][2]
            # Spring is grounded to earth, so its restoring moment is
            # K_theta * theta_node (linear); the tangent contribution is
            # K_theta on the diagonal.
            f_int[theta_dof] += K_theta * u_global[theta_dof]
            K[theta_dof, theta_dof] += K_theta

    return f_int, K


# ---------------------------------------------------------------------------
# Boundary conditions
# ---------------------------------------------------------------------------


def _resolve_fixed_indices(
    fixed_dofs: Iterable[tuple[str, int]],
    dof_map: Mapping[str, tuple[int, int, int]],
) -> list[int]:
    out: list[int] = []
    for node_name, dof_idx in fixed_dofs:
        if node_name not in dof_map:
            raise LinearSolveError(f"fixed_dofs node {node_name!r} not in model")
        if dof_idx not in (0, 1, 2):
            raise LinearSolveError(
                f"dof_index for {node_name!r} must be in {{0,1,2}}, got {dof_idx}"
            )
        out.append(dof_map[node_name][dof_idx])
    return out


def _apply_dirichlet(
    K: np.ndarray, R: np.ndarray, fixed_indices: Iterable[int]
) -> tuple[np.ndarray, np.ndarray]:
    """Zero rows/cols at fixed indices, set diagonal to 1, zero RHS row."""
    K_bc = K.copy()
    R_bc = R.copy()
    for gi in fixed_indices:
        K_bc[gi, :] = 0.0
        K_bc[:, gi] = 0.0
        K_bc[gi, gi] = 1.0
        R_bc[gi] = 0.0
    return K_bc, R_bc


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def _format_failure(step: int, iteration: int, *, kind: str, **fields: object) -> str:
    """Format a divergence diagnostic for :attr:`CorotationalResult.failure_reason`.

    Single source of truth for the three divergence-reporting paths inside
    :func:`solve_corotational` (singular tangent, line-search exhaustion,
    max_iter exhaustion). Keeps the leading ``step k: ...`` framing
    consistent so the H3 divergence-reporting tests can pin a stable
    surface without committing to an exact wording per kind.

    ``kind`` selects the body wording; ``fields`` carries kind-specific
    numeric context (e.g. ``R_norm``, ``tol``, ``backtracks``).
    """
    body_by_kind = {
        "singular_tangent": (
            "singular tangent at iteration {iteration} ({exc})"
        ),
        "line_search_exhausted": (
            "line search exhausted ({backtracks} backtracks) without residual "
            "decrease at iteration {iteration}; R_norm={R_norm:.4e}"
        ),
        "max_iter_exhausted": (
            "max_iter={max_iter} exhausted; R_norm={R_norm:.4e}, tol={tol:.4e}"
        ),
    }
    template = body_by_kind[kind]
    body = template.format(iteration=iteration, **fields)
    return f"step {step}: {body}"


def compute_max_element_rotation_diagnostic(
    model: NonlinearModel,
    trajectory: Sequence[np.ndarray],
    dof_map: Mapping[str, tuple[int, int, int]],
    *,
    max_step_inclusive: int | None = None,
) -> tuple[float, str, int, bool, float, str, int, float, str, int]:
    """Return the Q35 rotation diagnostic over the trajectory.

    Walks the trajectory's converged states (indices 0 through
    ``max_step_inclusive`` inclusive) and, per element per step, computes
    ``|alpha|`` (the value used by the force/tangent assembly) at each
    step, and per-element CUMULATIVE wrapped-delta trajectories for
    chord rotation and theta-bar (Q35-v0b fix 2026-05-15, commit
    fc0de30). The cumulative chord trajectory is
    ``sum_k _wrap_pi(beta_n_k - beta_n_{k-1})`` with
    ``beta_n_0 = beta_0``; the theta-bar trajectories track
    ``sum_k _wrap_pi(theta_a_bar_k - theta_a_bar_{k-1})`` and the
    theta-b analogue. The cumulative form is robust to the atan2 branch
    cut (a blade with initial chord on the ±π boundary no longer reports
    ±2π for an infinitesimal physical rotation). A genuinely
    accumulating rotation will still trip the warning threshold.

    Returns a 10-tuple

        (
            max_rad, max_elem_id, max_step, warn,
            max_unwrapped_chord_rad, max_unwrapped_chord_elem_id,
            max_unwrapped_chord_step,
            max_unwrapped_theta_bar_rad, max_unwrapped_theta_bar_elem_id,
            max_unwrapped_theta_bar_step,
        )

    where ``warn`` is True iff the wrapped maximum exceeds
    ``_ROTATION_WARN_THRESHOLD_RAD``. On an empty trajectory or a model
    with no elements, returns ten default values
    (``(0.0, "", 0, False, 0.0, "", 0, 0.0, "", 0)``).

    Diagnostic-only -- does not affect solver behavior. The wrapped
    metric is the original Q35 (Day 36 reviewer Finding 3); the
    unwrapped metrics were added by Day 37 reviewer Finding 2
    (2026-05-08) so the wrap-pi aliasing concern can be witnessed.
    The Q35-v0b fix (2026-05-15) reframed these from raw
    ``beta_n - beta_0`` differences to cumulative wrapped-delta
    trajectories.
    """
    if not trajectory or not model.elements:
        return 0.0, "", 0, False, 0.0, "", 0, 0.0, "", 0
    if max_step_inclusive is None:
        max_step_inclusive = len(trajectory) - 1
    max_step_inclusive = max(0, min(max_step_inclusive, len(trajectory) - 1))

    nodes_by_name = {n.name: n for n in model.nodes}
    max_rad = 0.0
    max_elem_id = ""
    max_step = 0
    max_unw_chord = 0.0
    max_unw_chord_elem_id = ""
    max_unw_chord_step = 0
    max_unw_tb = 0.0
    max_unw_tb_elem_id = ""
    max_unw_tb_step = 0
    # Q35-v0b fix (2026-05-15, docs/experiments/2026-05-15-q35-v0b-...):
    # the per-element `state.alpha_unwrapped = beta_n - beta_0` is unsafe
    # when `beta_0` sits on the atan2 branch cut (e.g. a blade initially
    # pointing in the -x direction has beta_0 = +pi exactly; a tiny load
    # flips dyn signed-zero so beta_n -> -pi, producing alpha_raw = -2*pi
    # despite zero physical rotation). Track a per-element CUMULATIVE
    # rotation built by wrapping the *delta* between adjacent
    # continuation steps, which is robust to the branch cut. This is a
    # diagnostic-only field; the wrapped `alpha` used in force/tangent
    # assembly is unchanged.
    # The same cumulative-delta-wrap pattern is extended to
    # theta_a_bar_unwrapped / theta_b_bar_unwrapped (same atan2 /
    # wrap-pi branch-cut aliasing class; see theta_bar extension in the
    # same experiment log).
    cumulative_unw_chord: dict[str, float] = {}
    prev_beta_by_elem: dict[str, float] = {}
    cumulative_unw_theta_a_bar: dict[str, float] = {}
    cumulative_unw_theta_b_bar: dict[str, float] = {}
    prev_theta_a_bar_by_elem: dict[str, float] = {}
    prev_theta_b_bar_by_elem: dict[str, float] = {}
    for step in range(max_step_inclusive + 1):
        u = trajectory[step]
        for elem in model.elements:
            x_a, y_a, x_b, y_b = _element_endpoints(nodes_by_name, elem)
            ia, ja, ka = dof_map[elem.node_a]
            ib, jb, kb = dof_map[elem.node_b]
            u_elem = np.array([u[ia], u[ja], u[ka], u[ib], u[jb], u[kb]])
            try:
                state = _element_corotational_state(
                    elem, x_a, y_a, x_b, y_b, u_elem
                )
            except LinearSolveError:
                # Element collapsed to zero length -- skip; the solver
                # would have already failed, but if we reached here from
                # a partial trajectory pad we don't want to crash.
                continue
            mag = abs(float(state.alpha))
            if mag > max_rad:
                max_rad = mag
                max_elem_id = elem.name
                max_step = step
            # Cumulative-delta-wrap reconstruction of the unwrapped chord
            # rotation across continuation steps (Q35-v0b fix). At step 0
            # the cumulative is exactly 0 by definition; each subsequent
            # step adds `_wrap_pi(beta_n_k - beta_n_{k-1})` to the running
            # total. This survives the atan2 branch cut at +-pi.
            beta_n_k = float(state.beta_n)
            prev_beta = prev_beta_by_elem.get(elem.name)
            if prev_beta is None:
                cum = 0.0
            else:
                delta = _wrap_pi(beta_n_k - prev_beta)
                cum = cumulative_unw_chord.get(elem.name, 0.0) + delta
            cumulative_unw_chord[elem.name] = cum
            prev_beta_by_elem[elem.name] = beta_n_k

            unw_chord = abs(cum)
            if unw_chord > max_unw_chord:
                max_unw_chord = unw_chord
                max_unw_chord_elem_id = elem.name
                max_unw_chord_step = step
            # Cumulative-delta-wrap reconstruction of theta_a_bar and
            # theta_b_bar (same pattern as chord rotation above). Use the
            # WRAPPED `state.theta_a_bar` / `state.theta_b_bar` (already
            # computed as `_wrap_pi(th - alpha)` in
            # `_element_corotational_state`) as the per-step wrapped value,
            # then take `_wrap_pi(wrapped_k - wrapped_{k-1})` deltas so
            # the accumulator survives the atan2 branch cut.
            wrapped_ta_k = float(state.theta_a_bar)
            prev_ta = prev_theta_a_bar_by_elem.get(elem.name)
            if prev_ta is None:
                cum_ta = 0.0
            else:
                cum_ta = cumulative_unw_theta_a_bar.get(elem.name, 0.0) + _wrap_pi(wrapped_ta_k - prev_ta)
            cumulative_unw_theta_a_bar[elem.name] = cum_ta
            prev_theta_a_bar_by_elem[elem.name] = wrapped_ta_k

            wrapped_tb_k = float(state.theta_b_bar)
            prev_tb = prev_theta_b_bar_by_elem.get(elem.name)
            if prev_tb is None:
                cum_tb = 0.0
            else:
                cum_tb = cumulative_unw_theta_b_bar.get(elem.name, 0.0) + _wrap_pi(wrapped_tb_k - prev_tb)
            cumulative_unw_theta_b_bar[elem.name] = cum_tb
            prev_theta_b_bar_by_elem[elem.name] = wrapped_tb_k

            unw_tb = max(abs(cum_ta), abs(cum_tb))
            if unw_tb > max_unw_tb:
                max_unw_tb = unw_tb
                max_unw_tb_elem_id = elem.name
                max_unw_tb_step = step
    warn = bool(max_rad > _ROTATION_WARN_THRESHOLD_RAD)
    return (
        max_rad, max_elem_id, max_step, warn,
        max_unw_chord, max_unw_chord_elem_id, max_unw_chord_step,
        max_unw_tb, max_unw_tb_elem_id, max_unw_tb_step,
    )


def solve_corotational(
    model: NonlinearModel,
    *,
    loads: Mapping[str, tuple[float, float, float]] | None = None,
    fixed_dofs: Iterable[tuple[str, int]] = (),
    moment_springs: Sequence[Mapping] | None = None,
    n_steps: int | None = None,
    tol_rel: float | None = None,
    tol_abs: float | None = None,
    max_iter: int | None = None,
    line_search_max_backtrack: int | None = None,
) -> CorotationalResult:
    """Solve the co-rotational 2D frame system by load-step continuation.

    At each load step ``k`` (1..n_steps), apply ``f_ext_k = (k/n_steps) *
    f_total`` and Newton-iterate ``u`` from the previous converged state
    until ``‖R‖ < max(tol_abs, tol_rel * ‖f_ext_k‖)``. ``R`` is the
    residual ``f_int(u) - f_ext_k`` projected to the free DOFs.

    The first Newton attempt of each load step accepts a finite full step to allow
    the expected co-rotational transient overshoot. If that trial is non-finite,
    or on all later Newton iterations, the line search requires strict residual
    descent and reports non-convergence when the backtrack budget is exhausted.
    When non-convergence is reported, the solver returns ``converged=False``
    with the trajectory captured up to the last successful step.
    """
    if not model.nodes:
        raise LinearSolveError("empty model: zero nodes")

    if n_steps is None:
        n_steps = int(SOLVER_CONSTANTS["n_steps"])
    if tol_rel is None:
        tol_rel = float(SOLVER_CONSTANTS["tol_rel"])
    if tol_abs is None:
        tol_abs = float(SOLVER_CONSTANTS["tol_abs"])
    if max_iter is None:
        max_iter = int(SOLVER_CONSTANTS["max_iter"])
    if line_search_max_backtrack is None:
        line_search_max_backtrack = int(SOLVER_CONSTANTS["line_search_max_backtrack"])

    if n_steps < 1:
        raise LinearSolveError(f"n_steps must be >= 1; got {n_steps}")

    dof_map = _build_dof_map(model)
    n_dof = 3 * len(model.nodes)
    fixed_indices = _resolve_fixed_indices(fixed_dofs, dof_map)
    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_indices] = False

    f_total = _build_load_vector(loads, dof_map, n_dof)

    u = np.zeros(n_dof)
    trajectory: list[np.ndarray] = [u.copy()]
    iters_per_step: list[int] = []
    residual_per_step: list[float] = []
    converged_at_step: int | None = None
    failure_reason = ""
    noise_floor_steps: list[int] = []
    noise_floor_du_mm = float(SOLVER_CONSTANTS["noise_floor_du_mm"])
    noise_floor_du_rel = float(SOLVER_CONSTANTS["noise_floor_du_rel"])
    noise_floor_rel_fint = float(SOLVER_CONSTANTS["noise_floor_rel_fint"])
    noise_floor_max_stall = int(SOLVER_CONSTANTS["noise_floor_max_stall_iters"])

    def _residual_norm(R: np.ndarray) -> float:
        return float(np.linalg.norm(R[free_mask]))

    overall_converged = True
    for step in range(1, n_steps + 1):
        f_ext = (step / n_steps) * f_total
        f_ext_norm = float(np.linalg.norm(f_ext[free_mask]))
        tol = max(tol_abs, tol_rel * f_ext_norm)

        # Initial residual at this step.
        f_int, K = corotational_internal_force_and_tangent(
            model, u, moment_springs=moment_springs
        )
        R = f_int - f_ext
        R_norm = _residual_norm(R)

        step_iters = 0
        step_converged = R_norm <= tol
        prev_R_norm = R_norm
        stall_iters = 0  # noise-floor stall budget consumed this step

        while not step_converged and step_iters < max_iter:
            K_bc, R_bc = _apply_dirichlet(K, R, fixed_indices)
            try:
                delta = np.linalg.solve(K_bc, -R_bc)
            except np.linalg.LinAlgError as exc:
                failure_reason = _format_failure(
                    step, step_iters, kind="singular_tangent", exc=exc
                )
                overall_converged = False
                break

            # Noise-floor convergence (2026-06-12, WLI 2-DOF arc Phase 1).
            # With stiff rigid stubs (K-diag ratio ~1e6) the f_int evaluation
            # has an eps-cancellation plateau (~1e-6 N measured); under small
            # applied loads ``tol_rel * ||f_ext||`` lands below that plateau
            # and the strict-descent line search exhausts at machine
            # precision. Accept the step as converged when the Newton
            # correction is below displacement resolution (1 pm — no claim
            # in this project resolves finer) AND the residual is a small
            # fraction of the internal-force scale. Genuine near-mechanisms
            # keep a physically large delta and still fail honestly.
            delta_inf = float(np.max(np.abs(delta)))
            u_inf = float(np.max(np.abs(u)))
            f_int_norm_free = float(np.linalg.norm(f_int[free_mask]))
            du_floor = max(noise_floor_du_mm, noise_floor_du_rel * u_inf)
            if (
                delta_inf <= du_floor
                and R_norm
                <= noise_floor_rel_fint * max(f_int_norm_free, f_ext_norm)
            ):
                step_converged = True
                noise_floor_steps.append(step - 1)
                break

            # Backtracking line search. Iteration-aware policy (P1 #1 from
            # the 2026-05-07 spec-compliance review):
            #
            #   - ``step_iters == 0`` (the FIRST Newton iteration of this
            #     step, taken from the previously converged state at the
            #     previous load step): co-rotational Newton routinely
            #     overshoots on the first iterate because the tangent is
            #     evaluated at zero element stress; the residual at the
            #     trial point can be O(10-100x) larger than at the start
            #     before quadratic convergence kicks in on the next
            #     iteration. The reviewer-specified policy is to accept
            #     the iter-0 full step unconditionally on finite residual.
            #     We keep that for the FIRST attempt (scale=1) ONLY:
            #     that's the "genuine CR transient". If the full step
            #     produces a non-finite residual we DO backtrack, and the
            #     backtracked attempts at iter 0 require strict descent
            #     (otherwise we'd loop, halving an already-finite delta).
            #
            #   - ``step_iters >= 1``: require STRICT residual descent
            #     ``R_trial_norm < prev_R_norm`` before accepting on EVERY
            #     attempt (including the full step). If the trial step
            #     does not strictly decrease the residual at the start of
            #     this iteration, halve the step length and retry up to
            #     ``line_search_max_backtrack`` times. After exhausting
            #     the backtrack budget, declare divergence: set
            #     ``converged=False``, populate ``failure_reason``, and
            #     break out of the load step loop.
            #
            # Without strict descent on iterations >= 1, the solver can
            # settle into an obviously wrong "converged" state at large
            # overload because the loose relative tolerance lets a
            # stalled residual under ``tol_rel * f_ext_norm`` be accepted
            # even when the solution is far from the physical answer
            # (cf. reviewer's F=1e6 N empirical demonstration).
            scale = 1.0
            accepted = False
            is_first_iter = (step_iters == 0)
            best_trial = None  # (R_trial_norm, u_trial, f_int, K, R) of best finite trial
            for attempt in range(line_search_max_backtrack + 1):
                u_trial = u + scale * delta
                f_int_trial, K_trial = corotational_internal_force_and_tangent(
                    model, u_trial, moment_springs=moment_springs
                )
                R_trial = f_int_trial - f_ext
                if not np.all(np.isfinite(R_trial)):
                    # Step blew up to NaN/Inf — back off (applies to both
                    # iteration 0 and >= 1).
                    scale *= 0.5
                    continue
                R_trial_norm = _residual_norm(R_trial)
                if best_trial is None or R_trial_norm < best_trial[0]:
                    best_trial = (R_trial_norm, u_trial, f_int_trial, K_trial, R_trial)
                # Acceptance test:
                #   * iter 0, attempt 0: accept on finite residual (the
                #     genuine CR transient overshoot from a converged
                #     starting state).
                #   * everything else: strict descent against the residual
                #     norm at the START of this iteration (``prev_R_norm``).
                accept = (
                    (is_first_iter and attempt == 0) or R_trial_norm < prev_R_norm
                )
                if accept:
                    u = u_trial
                    f_int = f_int_trial
                    K = K_trial
                    R = R_trial
                    R_norm = R_trial_norm
                    prev_R_norm = R_norm
                    accepted = True
                    break
                scale *= 0.5

            if not accepted:
                # Noise-floor stall tolerance (2026-06-12, WLI 2-DOF arc
                # Phase 1): a residual already wandering at the FP plateau
                # cannot strictly descend, so the line search exhausts even
                # though the state is converged in displacement terms. When
                # the residual is plateau-like (small relative to the force
                # scale) accept the best finite trial and let the next
                # Newton iteration expose the sub-pm delta that proves
                # convergence via the noise-floor criterion above. Genuine
                # divergence (large relative residual, e.g. near-mechanisms)
                # fails immediately exactly as before.
                plateau_like = (
                    best_trial is not None
                    and prev_R_norm
                    <= noise_floor_rel_fint * max(f_int_norm_free, f_ext_norm)
                )
                if plateau_like and stall_iters < noise_floor_max_stall:
                    stall_iters += 1
                    R_norm, u, f_int, K, R = (
                        best_trial[0], best_trial[1], best_trial[2],
                        best_trial[3], best_trial[4],
                    )
                    prev_R_norm = R_norm
                else:
                    failure_reason = _format_failure(
                        step, step_iters,
                        kind="line_search_exhausted",
                        backtracks=line_search_max_backtrack,
                        R_norm=prev_R_norm,
                    )
                    overall_converged = False
                    break

            step_iters += 1
            if R_norm <= tol:
                step_converged = True

        iters_per_step.append(step_iters)
        residual_per_step.append(R_norm)

        if not step_converged:
            if not failure_reason:
                failure_reason = _format_failure(
                    step, step_iters,
                    kind="max_iter_exhausted",
                    max_iter=max_iter,
                    R_norm=R_norm,
                    tol=tol,
                )
            overall_converged = False
            # Record best-effort state and stop. Trajectory at this index
            # gets the last accepted ``u`` (might be partially advanced).
            trajectory.append(u.copy())
            break

        trajectory.append(u.copy())
        converged_at_step = step - 1  # 0-indexed step that just completed

    # If we broke early, pad trajectory with the last state so the contract
    # ``len(trajectory) == n_steps + 1`` holds (callers can inspect
    # ``converged_at_step`` to know which entries are real).
    while len(trajectory) < n_steps + 1:
        trajectory.append(trajectory[-1].copy())

    # Q35 rotation diagnostic (Day 36 reviewer Finding 3). Walk the
    # converged trajectory states and record the worst per-element
    # |alpha|, where it occurred, and a soft warn flag at 1.0 rad.
    # Diagnostic-only; does NOT affect the solver outcome above.
    if converged_at_step is not None:
        # Trajectory is padded to length n_steps + 1, but only indices
        # 0..converged_at_step+1 are real converged states.
        max_step_inclusive = converged_at_step + 1
    elif overall_converged:
        max_step_inclusive = len(trajectory) - 1
    else:
        # Step 0 itself failed. The first trajectory entry (index 0) is
        # the all-zero state, which is still safe to inspect.
        max_step_inclusive = 0
    (
        max_rot_rad,
        max_rot_elem_id,
        max_rot_step,
        max_rot_warn,
        max_unw_chord_rad,
        max_unw_chord_elem_id,
        max_unw_chord_step,
        max_unw_tb_rad,
        max_unw_tb_elem_id,
        max_unw_tb_step,
    ) = compute_max_element_rotation_diagnostic(
        model,
        trajectory,
        dof_map,
        max_step_inclusive=max_step_inclusive,
    )

    return CorotationalResult(
        displacements_mm=u,
        trajectory=trajectory,
        converged=overall_converged,
        iterations_per_step=iters_per_step,
        residual_norm_per_step=residual_per_step,
        converged_at_step=converged_at_step,
        failure_reason=failure_reason,
        dof_map=dict(dof_map),
        max_abs_element_rotation_rad=float(max_rot_rad),
        max_abs_element_rotation_element_id=max_rot_elem_id,
        max_abs_element_rotation_step=int(max_rot_step),
        max_abs_element_rotation_warn=bool(max_rot_warn),
        max_abs_unwrapped_chord_rotation_rad=float(max_unw_chord_rad),
        max_abs_unwrapped_chord_rotation_element_id=max_unw_chord_elem_id,
        max_abs_unwrapped_chord_rotation_step=int(max_unw_chord_step),
        max_abs_unwrapped_theta_bar_rad=float(max_unw_tb_rad),
        max_abs_unwrapped_theta_bar_element_id=max_unw_tb_elem_id,
        max_abs_unwrapped_theta_bar_step=int(max_unw_tb_step),
        noise_floor_steps=noise_floor_steps,
    )
