"""Linearized buckling load factor for 2D co-rotational frame models.

Computes the classic linearized (bifurcation) buckling load factor λ such
that the structure buckles at λ × reference_load.

Theory
------
Given a reference load set, first solve the LINEAR problem to find the
reference-load internal forces (in particular, the per-element axial force
N).  Then evaluate the global tangent stiffness:

    K_t(λ) = K_m  +  λ · K_g(N_ref)

Buckling is defined as the smallest positive λ for which K_t is singular,
i.e. det(K_t) = 0, which is equivalent to the generalized eigenproblem:

    K_m · φ = −λ · K_g · φ

restricted to the free DOFs.  The eigenvalue λ is the load factor.

Implementation notes
--------------------
*   K_m is assembled at the undeformed geometry using the SAME co-rotational
    element formulas as nonlinear_corotational.py (because at u=0 the
    co-rotational K_m is identical to the standard linear stiffness).
    Specifically, we call
    ``_element_internal_force_and_tangent(elem, ..., u_elem=zeros(6))``
    which, at zero displacement, yields K_t = K_m (K_g = 0 because N = 0
    and M_a = M_b = 0 at zero load), so we can also derive K_m cheaply.
    We actually reassemble using the co-rotational assembly function at u=0
    (which equals K_m exactly).

*   K_g is assembled per-element from the reference-load axial forces
    recovered via ``solve_linear_frame`` (which already returns
    ``element_axial_forces``).  The geometric stiffness formula used is:

        K_g_elem = (N / L_n) · z·z^T
                   − ((M_a + M_b) / L_n²) · (r·z^T + z·r^T)

    At the linear solution state M_a, M_b are the end moments from the
    linear solve; this mirrors exactly the element-level K_g in
    nonlinear_corotational.py lines 419–421.

*   Both matrices are reduced to the free DOFs before calling
    ``scipy.linalg.eig`` (dense, fine for the ≤ a few hundred DOF models
    in this workbench).

*   The smallest POSITIVE REAL eigenvalue is returned.  If no positive real
    eigenvalue exists (e.g. tension-dominated problem where K_g is positive
    semi-definite), ``load_factor=None`` is returned with an explanatory
    note.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

import numpy as np
import scipy.linalg

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
)
from flexure_designer_gen3.nonlinear_linear_solve import (
    LinearSolveError,
    _build_dof_map,
    _local_stiffness_frame,
    _global_transform,
    solve_linear_frame,
)


__all__ = [
    "BucklingResult",
    "compute_buckling_load_factor",
]


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BucklingResult:
    """Result of a linearized buckling analysis.

    Attributes
    ----------
    load_factor
        Smallest positive real eigenvalue λ.  The structure buckles when
        the applied load reaches ``λ × reference_load``.  ``None`` when no
        positive eigenvalue is found. Check status for the reason.
    mode_shape
        Eigenvector (full DOF vector, zero on fixed DOFs) corresponding to
        ``load_factor``.  ``None`` when ``load_factor`` is ``None``.
    n_modes_checked
        Number of real eigenvalues inspected during the positive-root
        search.
    notes
        Human-readable diagnostic string summarizing the analysis outcome,
        the eigenvalue filter criteria, and any caveats.
    """
    load_factor: float | None
    mode_shape: np.ndarray | None
    n_modes_checked: int
    notes: str
    status: str = "not_evaluated"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


# Eigenvalue filter tolerances (documented).
#
# _IMAG_TOL_REL:
#   An eigenvalue is treated as "real" when |Im(λ)| / max(1, |λ|) < this.
#   Spurious imaginary parts of O(1e-10) appear from double-precision
#   arithmetic in scipy.linalg.eig; 1e-6 safely rejects them while
#   accepting all physical roots.
#
# No lower cutoff. Scaling the reference load can make a genuine root arbitrarily small.
#
# _MAX_POSITIVE:
#   Cap on "reasonable" load factors (1e12).  Values above this indicate
#   the structure is far from buckling and the eigenvalue is dominated by
#   conditioning noise.  Returned in n_modes_checked but excluded from the
#   positive-root pool.
_IMAG_TOL_REL: float = 1e-6
_MIN_POSITIVE: float = 0.0
_MAX_POSITIVE: float = 1e12


def _assemble_Km_and_Kg(
    model: NonlinearModel,
    dof_map: Mapping[str, tuple[int, int, int]],
    element_axial_forces: np.ndarray,
    element_moments_a: np.ndarray,
    element_moments_b: np.ndarray,
    *,
    moment_springs: Sequence[Mapping] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Assemble the global material and geometric stiffness matrices.

    K_m is assembled from the standard linear Euler-Bernoulli element
    stiffness (identical to what solve_linear_frame uses, via the same
    helper _local_stiffness_frame from nonlinear_linear_solve.py).

    K_g is assembled per-element using the axial forces and bending moments
    from the linear solution.  The element-level K_g formula mirrors
    nonlinear_corotational.py lines 419–421 exactly:

        K_g_elem = (N / L_n) * outer(z, z)
                   - ((M_a + M_b) / L_n^2) * (outer(r, z) + outer(z, r))

    with r = (-c, -s, 0, c, s, 0) and z = (-s, c, 0, s, -c, 0) in element
    global-DOF order (6-vector), using UNDEFORMED geometry (L_n = L_0,
    c = (x_b-x_a)/L_0, s = (y_b-y_a)/L_0).

    Parameters
    ----------
    model
        The NonlinearModel (undeformed geometry).
    dof_map
        DOF index map produced by _build_dof_map.
    element_axial_forces
        Per-element axial force N (N), tension positive; same ordering as
        model.elements.  Obtained from LinearFrameResult.element_axial_forces.
    element_moments_a, element_moments_b
        Per-element bending moment at end-a and end-b respectively (N·mm).
        For the linear solution we recover end-a moment from f_local[2] and
        end-b moment from -f_local[4] (standard Hermite sign convention).
    moment_springs
        Optional pivot-moment springs (same schema as solve_linear_frame).
    """
    n_dof = 3 * len(model.nodes)
    K_m = np.zeros((n_dof, n_dof))
    K_g = np.zeros((n_dof, n_dof))

    nodes_by_name = {n.name: n for n in model.nodes}

    for k, elem in enumerate(model.elements):
        na = nodes_by_name[elem.node_a]
        nb = nodes_by_name[elem.node_b]
        x_a, y_a = na.x_mm, na.y_mm
        x_b, y_b = nb.x_mm, nb.y_mm

        dx = x_b - x_a
        dy = y_b - y_a
        L_0 = float(np.hypot(dx, dy))
        if L_0 <= 0.0:
            raise LinearSolveError(
                f"element {elem.name!r} has zero geometric length"
            )
        angle = float(np.arctan2(dy, dx))
        c = dx / L_0
        s = dy / L_0

        # Global DOF scatter indices.
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        idx = np.array([ia, ja, ka, ib, jb, kb])

        # ---- K_m (linear Euler-Bernoulli, same as solve_linear_frame) ----
        K_local = _local_stiffness_frame(
            elem.E_mpa, elem.area_mm2, elem.inertia_mm4, L_0
        )
        T = _global_transform(angle)
        K_m_elem = T.T @ K_local @ T
        K_m[np.ix_(idx, idx)] += K_m_elem

        # ---- K_g (geometric stiffness at reference-load state) -----------
        # Mirrors nonlinear_corotational.py lines 419–421.
        # At undeformed geometry L_n = L_0.
        N = element_axial_forces[k]  # tension positive
        M_a = element_moments_a[k]
        M_b = element_moments_b[k]

        # Unit chord / chord-normal vectors in element global-DOF space
        # (same as nonlinear_corotational.py _element_corotational_state):
        #   r = (-c, -s, 0,  c,  s, 0)
        #   z = (-s,  c, 0,  s, -c, 0)
        r = np.array([-c, -s, 0.0,  c,  s, 0.0])
        z = np.array([-s,  c, 0.0,  s, -c, 0.0])

        K_g_elem = (N / L_0) * np.outer(z, z)
        coupling = (M_a + M_b) / (L_0 * L_0)
        K_g_elem -= coupling * (np.outer(r, z) + np.outer(z, r))

        K_g[np.ix_(idx, idx)] += K_g_elem

    # Pivot moment springs: add to K_m diagonal (same as _assemble in
    # nonlinear_linear_solve.py; geometric stiffness has no spring term).
    if moment_springs:
        for spring in moment_springs:
            node_name = spring["node"]
            K_theta = float(spring["K_theta_N_mm_per_rad"])
            theta_dof = dof_map[node_name][2]
            K_m[theta_dof, theta_dof] += K_theta

    return K_m, K_g


def _recover_element_end_moments(
    model: NonlinearModel,
    u_global: np.ndarray,
    dof_map: Mapping[str, tuple[int, int, int]],
) -> tuple[np.ndarray, np.ndarray]:
    """Return per-element bending moment at end-a and end-b.

    Uses the same local-stiffness + transform approach as
    _recover_element_forces in nonlinear_linear_solve.py.
    f_local = K_local @ T @ u_global_elem, then:
      M_a = f_local[2]   (moment at end-a, index 2)
      M_b = -f_local[4]  (moment at end-b; the minus sign comes from
                           action-reaction: f_local[4] is the nodal
                           shear at end-b, but f_local[5] = -M_a - M_b
                           for an Euler-Bernoulli element in equilibrium;
                           equivalently, index 5 gives the end-b moment
                           with the sign already consistent for assembly
                           into K_g — see Crisfield Ch 7 sign convention)
    For K_g purposes both M_a and M_b enter as ``M_a + M_b`` (the coupling
    term in the geometric stiffness formula); we store them separately so
    callers can inspect individual values if needed.

    Note: the sign convention used here is:
        M_a = f_local[2]    (positive = CCW moment at end-a)
        M_b = f_local[5]    (positive = CCW moment at end-b, from the
                              end-b row of the element equilibrium)
    """
    nodes_by_name = {n.name: n for n in model.nodes}
    n_e = len(model.elements)
    M_a_arr = np.zeros(n_e)
    M_b_arr = np.zeros(n_e)

    for k, elem in enumerate(model.elements):
        na = nodes_by_name[elem.node_a]
        nb = nodes_by_name[elem.node_b]
        x1, y1 = na.x_mm, na.y_mm
        x2, y2 = nb.x_mm, nb.y_mm
        L_geom = float(np.hypot(x2 - x1, y2 - y1))
        angle = float(np.arctan2(y2 - y1, x2 - x1))
        K_local = _local_stiffness_frame(
            elem.E_mpa, elem.area_mm2, elem.inertia_mm4, L_geom
        )
        T = _global_transform(angle)
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        u_g = np.array([
            u_global[ia], u_global[ja], u_global[ka],
            u_global[ib], u_global[jb], u_global[kb],
        ])
        u_l = T @ u_g
        f_l = K_local @ u_l
        M_a_arr[k] = f_l[2]   # end-a moment (N·mm)
        M_b_arr[k] = f_l[5]   # end-b moment (N·mm)

    return M_a_arr, M_b_arr


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------


def compute_buckling_load_factor(
    model: NonlinearModel,
    loads: Mapping[str, tuple[float, float, float]] | None,
    fixed_dofs: Iterable[tuple[str, int]],
    moment_springs: Sequence[Mapping] | None = None,
) -> BucklingResult:
    """Compute the linearized buckling load factor for the model.

    Procedure
    ---------
    1.  Solve the linear problem at the reference load via
        ``solve_linear_frame`` to obtain displacements and per-element
        axial forces N_ref.
    2.  Recover per-element end moments from the linear displacement field
        (needed for the K_g coupling term).
    3.  Assemble global K_m (linear material stiffness at undeformed
        geometry, including moment springs) and K_g (geometric stiffness
        from reference-load internal forces).
    4.  Reduce both to free DOFs (rows and columns corresponding to
        unconstrained DOFs).
    5.  Solve the generalized eigenproblem K_m φ = −λ K_g φ via
        ``scipy.linalg.eig`` (dense).
    6.  Filter for real positive eigenvalues (see module-level tolerance
        constants ``_IMAG_TOL_REL``, ``_MIN_POSITIVE``, ``_MAX_POSITIVE``).
        The smallest positive real eigenvalue is the buckling load factor.
        If no positive real eigenvalue exists, return ``load_factor=None``
        with an explanatory note (this is physically correct for
        tension-dominated systems where K_g is positive semi-definite and
        stiffens the structure rather than destabilising it).

    Parameters
    ----------
    model
        A connected :class:`~flexure_designer_gen3.nonlinear.NonlinearModel`.
        Geometry, section properties, and optional pivot-spring data are
        read from the model.
    loads
        Map ``{node_name: (Fx, Fy, M)}`` of external nodal reference loads.
        Forces in N, moment in N·mm.  May be ``None`` (zero load → trivial
        result with a note).
    fixed_dofs
        Iterable of ``(node_name, dof_index)`` Dirichlet constraints.
        Same convention as :func:`~flexure_designer_gen3.nonlinear_linear_solve.solve_linear_frame`.
    moment_springs
        Optional pivot moment springs.  Same schema as
        :func:`~flexure_designer_gen3.nonlinear_linear_solve.solve_linear_frame`.

    Returns
    -------
    BucklingResult

    Raises
    ------
    LinearSolveError
        If the linear reference solve fails (e.g. singular K, bad DOF
        names, zero-length elements).
    """
    if not model.nodes:
        raise LinearSolveError("empty model: zero nodes")

    # ------------------------------------------------------------------
    # Step 1: linear reference solve
    # ------------------------------------------------------------------
    if not loads or not any(any(vector) for vector in loads.values()):
        return BucklingResult(None, None, 0, "No nonzero reference load.", "no_load")
    fixed_dofs = tuple(fixed_dofs)
    lin = solve_linear_frame(
        model,
        loads=loads,
        fixed_dofs=fixed_dofs,
        moment_springs=moment_springs,
    )
    u_lin = lin.displacements_mm           # (n_dof,)
    N_ref = lin.element_axial_forces       # (n_elem,); tension positive

    # ------------------------------------------------------------------
    # Step 2: recover per-element end moments from linear displacement
    # ------------------------------------------------------------------
    dof_map = _build_dof_map(model)
    M_a_ref, M_b_ref = _recover_element_end_moments(model, u_lin, dof_map)

    # ------------------------------------------------------------------
    # Step 3: assemble K_m and K_g
    # ------------------------------------------------------------------
    K_m, K_g = _assemble_Km_and_Kg(
        model,
        dof_map,
        N_ref,
        M_a_ref,
        M_b_ref,
        moment_springs=moment_springs,
    )

    # ------------------------------------------------------------------
    # Step 4: reduce to free DOFs
    # ------------------------------------------------------------------
    n_dof = 3 * len(model.nodes)
    fixed_dofs_list = list(fixed_dofs)

    # Build fixed index set.
    fixed_set: set[int] = set()
    for node_name, dof_idx in fixed_dofs_list:
        if node_name not in dof_map:
            raise LinearSolveError(f"fixed_dofs node {node_name!r} not in model")
        if dof_idx not in (0, 1, 2):
            raise LinearSolveError(
                f"dof_index for {node_name!r} must be in {{0,1,2}}, got {dof_idx}"
            )
        fixed_set.add(dof_map[node_name][dof_idx])

    free_idx = np.array(
        [i for i in range(n_dof) if i not in fixed_set], dtype=int
    )
    n_free = len(free_idx)

    if n_free == 0:
        return BucklingResult(
            load_factor=None,
            mode_shape=None,
            n_modes_checked=0,
            notes="All DOFs are fixed; no free DOFs for buckling analysis.",
        )

    K_m_free = K_m[np.ix_(free_idx, free_idx)]
    K_g_free = K_g[np.ix_(free_idx, free_idx)]

    # ------------------------------------------------------------------
    # Step 5: generalized eigenproblem  K_m φ = −λ K_g φ
    # ------------------------------------------------------------------
    # scipy.linalg.eig(A, B) solves A x = λ B x.
    # We want K_m φ = −λ K_g φ, i.e. K_m φ = λ (−K_g) φ.
    # So we pass A = K_m, B = -K_g.
    try:
        eigenvalues_raw, eigenvectors_raw = scipy.linalg.eig(K_m_free, -K_g_free)
    except Exception as exc:
        return BucklingResult(
            load_factor=None,
            mode_shape=None,
            n_modes_checked=0,
            status="solver_failed",
            notes=f"scipy.linalg.eig failed: {exc}",
        )

    # ------------------------------------------------------------------
    # Step 6: filter eigenvalues
    # ------------------------------------------------------------------
    # scipy.linalg.eig can return inf eigenvalues when K_g is singular
    # (e.g. zero axial force → null K_g row).  We filter those out too.
    n_modes_checked = 0
    positive_real_pairs: list[tuple[float, np.ndarray]] = []

    for i, lam_c in enumerate(eigenvalues_raw):
        # Catch inf/nan from singular B = -K_g.
        if not math.isfinite(lam_c.real) or not math.isfinite(lam_c.imag):
            continue
        n_modes_checked += 1
        # Real check: |Im| / max(1, |λ|) < _IMAG_TOL_REL
        abs_lam = abs(lam_c)
        if abs(lam_c.imag) / max(1.0, abs_lam) >= _IMAG_TOL_REL:
            continue
        lam_real = float(lam_c.real)
        if lam_real <= _MIN_POSITIVE:
            continue
        if lam_real > _MAX_POSITIVE:
            continue
        positive_real_pairs.append((lam_real, eigenvectors_raw[:, i].real))

    if not positive_real_pairs:
        # Determine why: all real eigenvalues negative → tension-dominated.
        all_real_neg = n_modes_checked > 0 and all(
            (
                abs(lam_c.imag) / max(1.0, abs(lam_c)) < _IMAG_TOL_REL
                and float(lam_c.real) < 0.0
            )
            for lam_c in eigenvalues_raw
            if math.isfinite(lam_c.real) and math.isfinite(lam_c.imag)
        )
        if all_real_neg:
            reason = (
                "All real eigenvalues are negative, indicating a "
                "tension-dominated structure where K_g is stabilising "
                "(adds stiffness rather than reducing it). "
                "No buckling load exists for this load direction."
            )
        else:
            reason = (
                "No eigenvalue passed the positive-real filter "
                f"(|Im|/max(1,|λ|) < {_IMAG_TOL_REL}, "
                f"{_MIN_POSITIVE} < λ_real < {_MAX_POSITIVE}). "
                f"n_modes_checked={n_modes_checked}."
            )
        return BucklingResult(
            load_factor=None,
            mode_shape=None,
            n_modes_checked=n_modes_checked,
            notes=reason,
            status="tension_dominated" if all_real_neg else "not_evaluated",
        )

    # Smallest positive real eigenvalue.
    positive_real_pairs.sort(key=lambda t: t[0])
    lam_min, phi_free = positive_real_pairs[0]

    # Expand mode shape to full DOF vector (zeros at fixed DOFs).
    phi_full = np.zeros(n_dof)
    phi_full[free_idx] = phi_free
    # Normalise to unit max-abs-displacement.
    norm = np.max(np.abs(phi_full))
    if norm > 0.0:
        phi_full /= norm

    notes = (
        f"Linearized buckling analysis converged. "
        f"load_factor={lam_min:.6g} (smallest positive real eigenvalue). "
        f"n_modes_checked={n_modes_checked}; "
        f"n_positive_real={len(positive_real_pairs)}. "
        f"Eigenvalue filter: |Im|/max(1,|λ|)<{_IMAG_TOL_REL}, "
        f"{_MIN_POSITIVE}<λ<{_MAX_POSITIVE}."
    )
    return BucklingResult(
        load_factor=lam_min,
        status="critical_load",
        mode_shape=phi_full,
        n_modes_checked=n_modes_checked,
        notes=notes,
    )
