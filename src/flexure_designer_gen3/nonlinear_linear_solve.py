"""Phase H2 — small-displacement Euler-Bernoulli 2D frame baseline.

This module solves a plain linear (small-displacement) 2D frame on top of
the H0/H1 :class:`NonlinearModel` data structure. Despite the module name,
"linear" here means small-displacement; co-rotational kinematics, geometric
stiffness, and Newton-Raphson live in H3.

The H2 solver exists to bisect "compiler/model mapping is wrong" from
"co-rotational math is wrong" before H3 starts. Per the merged plan, the
H2 exit gate is a SIGN match against the stored linear FEA
``transform_input_to_output_signed_ratio`` for the Day 31 polished
candidates (cand_0048, cand_0090, cand_0063). Magnitude is not contracted
at H2; that's an H4 question.

Conventions:

- Internal units: mm (length), MPa (E), N (force), N*mm (moment), rad
  (rotation), mm**2 (area), mm**4 (inertia).
- Each node carries 3 global DOFs in fixed order: ``(ux, uy, theta)``.
- Pivot moment springs from the H1 side channel are applied as a diagonal
  contribution on the corresponding ``theta`` DOF: a grounded rotational
  stiffness in parallel with whatever bending stiffness the connected
  elements contribute.
- Boundary conditions are applied by the standard "zero out the row and
  column, set diagonal to 1, set RHS row to 0" rule.
- No element-interior loads; H2 is nodal-loads-only by contract.

Solver size is small (<= ~30 nodes for Gen 3 candidates), so dense numpy
linear algebra is fast enough — no scipy.sparse needed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

import numpy as np

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
)


__all__ = [
    "LinearFrameResult",
    "LinearSolveError",
    "solve_linear_frame",
]


# ---------------------------------------------------------------------------
# Public typed exceptions and result type
# ---------------------------------------------------------------------------


class LinearSolveError(Exception):
    """Raised when the linear frame system cannot be solved.

    Common causes: insufficient Dirichlet constraints (rigid body modes
    remain), zero-length elements, or a fully-disconnected K matrix that
    slipped past validation.
    """


@dataclass(frozen=True)
class LinearFrameResult:
    """The result of a small-displacement frame solve.

    Attributes
    ----------
    displacements_mm
        Flat ``(n_dof,)`` numpy array. Index nodes via :attr:`dof_map`.
        Translational DOFs carry mm; the rotational DOF carries radians.
        (The naming is a small abuse — radians are unitless — but it keeps
        the storage uniform.)
    reactions
        Flat ``(n_dof,)`` numpy array. Reaction force / moment at each DOF.
        Free DOFs are zero by construction (their original RHS rows were
        nodal loads which net out to zero residual after the solve).
    element_axial_forces
        Per-element axial (N), positive in tension, evaluated in the
        UNDEFORMED element frame (small-displacement assumption).
    element_shear_forces
        Per-element shear (N) in the UNDEFORMED element frame.
    element_moments
        Per-element bending moment (N*mm) in the UNDEFORMED element frame
        at the FIRST endpoint of each element. The H2 stress proxy could be
        derived from this; H4 owns that interpretation.
    dof_map
        ``{node_name: (ux_index, uy_index, theta_index)}`` indexing into
        :attr:`displacements_mm` and :attr:`reactions`.
    """
    displacements_mm: np.ndarray
    reactions: np.ndarray
    element_axial_forces: np.ndarray
    element_shear_forces: np.ndarray
    element_moments: np.ndarray
    dof_map: Mapping[str, tuple[int, int, int]]


# ---------------------------------------------------------------------------
# Element math
# ---------------------------------------------------------------------------


def _local_stiffness_frame(E: float, A: float, I: float, L: float) -> np.ndarray:
    """Return the 6x6 Euler-Bernoulli local stiffness for a 2D frame.

    DOF ordering (local frame): ``(ux1, uy1, theta1, ux2, uy2, theta2)``.

    Reference: any standard FEM textbook; Crisfield Ch 7 has the canonical
    layout. The axial block is ``EA/L * [[1,-1],[-1,1]]`` on rows/cols
    {0,3}; the bending block is the standard 4x4 Hermite block on rows/cols
    {1,2,4,5}.
    """
    if L <= 0.0:
        raise LinearSolveError(f"non-positive element length {L!r}; cannot assemble")
    K = np.zeros((6, 6))

    # Axial
    EA_L = E * A / L
    K[0, 0] += EA_L
    K[0, 3] += -EA_L
    K[3, 0] += -EA_L
    K[3, 3] += EA_L

    # Bending (Hermite). DOFs in order: uy1, theta1, uy2, theta2 -> rows 1,2,4,5
    EI = E * I
    L2 = L * L
    L3 = L2 * L
    Kb = np.array([
        [12.0 * EI / L3,  6.0 * EI / L2, -12.0 * EI / L3,  6.0 * EI / L2],
        [ 6.0 * EI / L2,  4.0 * EI / L,  -6.0 * EI / L2,   2.0 * EI / L],
        [-12.0 * EI / L3, -6.0 * EI / L2, 12.0 * EI / L3, -6.0 * EI / L2],
        [ 6.0 * EI / L2,  2.0 * EI / L,  -6.0 * EI / L2,   4.0 * EI / L],
    ])
    bend_idx = [1, 2, 4, 5]
    for i, ii in enumerate(bend_idx):
        for j, jj in enumerate(bend_idx):
            K[ii, jj] += Kb[i, j]
    return K


def _global_transform(angle_rad: float) -> np.ndarray:
    """Return the 6x6 rotation matrix mapping global (x,y,theta) DOFs to
    local element-frame DOFs.

    For a single endpoint the 3x3 block is

        [[ c,  s,  0],
         [-s,  c,  0],
         [ 0,  0,  1]]

    where ``c = cos(angle)``, ``s = sin(angle)``, and ``angle`` is the
    element axis angle measured from global +x to global +y (i.e. CCW).

    This is the matrix T such that ``u_local = T @ u_global`` and
    ``K_global = T.T @ K_local @ T``.
    """
    c = float(np.cos(angle_rad))
    s = float(np.sin(angle_rad))
    T = np.zeros((6, 6))
    T[0, 0] = c;  T[0, 1] = s
    T[1, 0] = -s; T[1, 1] = c
    T[2, 2] = 1.0
    T[3, 3] = c;  T[3, 4] = s
    T[4, 3] = -s; T[4, 4] = c
    T[5, 5] = 1.0
    return T


def _element_endpoints(model: NonlinearModel, elem: CorotationalBeamElement) -> tuple[float, float, float, float]:
    nodes_by_name = {n.name: n for n in model.nodes}
    a = nodes_by_name[elem.node_a]
    b = nodes_by_name[elem.node_b]
    return a.x_mm, a.y_mm, b.x_mm, b.y_mm


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def _build_dof_map(model: NonlinearModel) -> dict[str, tuple[int, int, int]]:
    return {
        n.name: (3 * i + 0, 3 * i + 1, 3 * i + 2)
        for i, n in enumerate(model.nodes)
    }


def _assemble(
    model: NonlinearModel,
    moment_springs: Sequence[Mapping] | None,
) -> tuple[np.ndarray, dict[str, tuple[int, int, int]], list[np.ndarray]]:
    """Assemble the global stiffness matrix and return per-element global K
    blocks for later force recovery.

    Returns ``(K_global, dof_map, per_element_K_global)``.
    """
    n_nodes = len(model.nodes)
    n_dof = 3 * n_nodes
    K = np.zeros((n_dof, n_dof))
    dof_map = _build_dof_map(model)

    per_elem_K_global: list[np.ndarray] = []
    for elem in model.elements:
        x1, y1, x2, y2 = _element_endpoints(model, elem)
        dx = x2 - x1
        dy = y2 - y1
        L_geom = float(np.hypot(dx, dy))
        if L_geom <= 0.0:
            raise LinearSolveError(
                f"element {elem.name!r} has zero geometric length"
            )
        # Use the geometric distance between node positions as the element
        # length for stiffness computation. This guarantees consistency with
        # the rotation transform; the H1 compiler's stored ``length_mm`` may
        # encode a parameter (blade length, lever arm) that does not match
        # the centroid-to-centroid distance. For an Euler-Bernoulli frame the
        # correct length is the geometric one.
        angle = float(np.arctan2(dy, dx))
        K_local = _local_stiffness_frame(elem.E_mpa, elem.area_mm2, elem.inertia_mm4, L_geom)
        T = _global_transform(angle)
        K_elem_global = T.T @ K_local @ T
        per_elem_K_global.append(K_elem_global)

        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        idx = [ia, ja, ka, ib, jb, kb]
        for r in range(6):
            for c in range(6):
                K[idx[r], idx[c]] += K_elem_global[r, c]

    # Pivot moment springs: grounded rotational stiffness, parallel addition
    # on the theta DOF diagonal.
    if moment_springs:
        for spring in moment_springs:
            node_name = spring["node"]
            K_theta = float(spring["K_theta_N_mm_per_rad"])
            theta_dof = dof_map[node_name][2]
            K[theta_dof, theta_dof] += K_theta

    return K, dof_map, per_elem_K_global


def _build_load_vector(
    loads: Mapping[str, tuple[float, float, float]] | None,
    dof_map: Mapping[str, tuple[int, int, int]],
    n_dof: int,
) -> np.ndarray:
    f = np.zeros(n_dof)
    if not loads:
        return f
    for node_name, (Fx, Fy, M) in loads.items():
        if node_name not in dof_map:
            raise LinearSolveError(f"load node {node_name!r} not in model")
        ux, uy, th = dof_map[node_name]
        f[ux] += float(Fx)
        f[uy] += float(Fy)
        f[th] += float(M)
    return f


def _apply_dirichlet(
    K: np.ndarray,
    f: np.ndarray,
    fixed_dofs: Iterable[tuple[str, int]],
    dof_map: Mapping[str, tuple[int, int, int]],
) -> tuple[np.ndarray, np.ndarray, list[int]]:
    """Apply zero-displacement Dirichlet BCs by row/column zero-and-set-diag.

    Returns the modified ``(K_bc, f_bc, fixed_indices)``.
    """
    K_bc = K.copy()
    f_bc = f.copy()
    fixed_indices: list[int] = []
    for node_name, dof_index in fixed_dofs:
        if node_name not in dof_map:
            raise LinearSolveError(f"fixed_dofs node {node_name!r} not in model")
        if dof_index not in (0, 1, 2):
            raise LinearSolveError(
                f"dof_index for {node_name!r} must be in {{0,1,2}}, got {dof_index}"
            )
        gi = dof_map[node_name][dof_index]
        fixed_indices.append(gi)

    for gi in fixed_indices:
        K_bc[gi, :] = 0.0
        K_bc[:, gi] = 0.0
        K_bc[gi, gi] = 1.0
        f_bc[gi] = 0.0
    return K_bc, f_bc, fixed_indices


# ---------------------------------------------------------------------------
# Force recovery
# ---------------------------------------------------------------------------


def _recover_element_forces(
    model: NonlinearModel,
    u_global: np.ndarray,
    dof_map: Mapping[str, tuple[int, int, int]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return per-element ``(N, V, M)`` arrays in the local element frame.

    For each element the local end-displacement vector is
    ``u_local = T @ u_global_elem``; the local internal force vector is
    ``f_local = K_local @ u_local``. We expose the axial component (index
    0 -> -index 3 in the standard sign convention; tension positive), the
    shear at end 1 (index 1), and the bending moment at end 1 (index 2).
    """
    n_e = len(model.elements)
    N_arr = np.zeros(n_e)
    V_arr = np.zeros(n_e)
    M_arr = np.zeros(n_e)
    for k, elem in enumerate(model.elements):
        x1, y1, x2, y2 = _element_endpoints(model, elem)
        L_geom = float(np.hypot(x2 - x1, y2 - y1))
        angle = float(np.arctan2(y2 - y1, x2 - x1))
        K_local = _local_stiffness_frame(elem.E_mpa, elem.area_mm2, elem.inertia_mm4, L_geom)
        T = _global_transform(angle)
        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        u_g = np.array([
            u_global[ia], u_global[ja], u_global[ka],
            u_global[ib], u_global[jb], u_global[kb],
        ])
        u_l = T @ u_g
        f_l = K_local @ u_l
        # Axial: tension positive convention => N = f_l[3] (force at end 2 along axis).
        N_arr[k] = f_l[3]
        V_arr[k] = f_l[1]
        M_arr[k] = f_l[2]
    return N_arr, V_arr, M_arr


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def solve_linear_frame(
    model: NonlinearModel,
    *,
    loads: Mapping[str, tuple[float, float, float]] | None = None,
    fixed_dofs: Iterable[tuple[str, int]] = (),
    moment_springs: Sequence[Mapping] | None = None,
) -> LinearFrameResult:
    """Solve the small-displacement Euler-Bernoulli 2D frame.

    Parameters
    ----------
    model
        A connected :class:`NonlinearModel`. Geometry is taken from
        ``node.x_mm``/``node.y_mm``; section properties come from
        ``elem.area_mm2`` / ``elem.inertia_mm4`` / ``elem.E_mpa``. The
        element length used for stiffness is the GEOMETRIC distance between
        the endpoint node positions, NOT ``elem.length_mm``.
    loads
        Map ``{node_name: (Fx, Fy, M)}`` of external nodal loads. Forces in
        N, moment in N*mm.
    fixed_dofs
        Iterable of ``(node_name, dof_index)`` tuples. ``dof_index`` is
        ``0=ux``, ``1=uy``, ``2=theta``. Each entry pins the DOF to zero
        displacement.
    moment_springs
        Optional list of dicts as produced by
        :func:`nonlinear_compiler.get_pivot_moment_springs`. Each dict must
        carry ``node`` and ``K_theta_N_mm_per_rad``.

    Returns
    -------
    LinearFrameResult

    Raises
    ------
    LinearSolveError
        If the assembled K is singular (e.g. no Dirichlet BCs supplied),
        the model has zero-length elements, or load/BC nodes are unknown.
    """
    if not model.nodes:
        raise LinearSolveError("empty model: zero nodes")

    K, dof_map, _ = _assemble(model, moment_springs)
    n_dof = K.shape[0]
    f = _build_load_vector(loads, dof_map, n_dof)
    K_bc, f_bc, _ = _apply_dirichlet(K, f, fixed_dofs, dof_map)

    try:
        u = np.linalg.solve(K_bc, f_bc)
    except np.linalg.LinAlgError as exc:
        raise LinearSolveError(
            f"singular stiffness matrix; rigid body modes detected "
            f"(numpy: {exc}). Provide enough fixed_dofs to ground the system."
        ) from exc

    # Reactions = K @ u - f_external (on the original, unconstrained K).
    reactions = K @ u - f

    N_arr, V_arr, M_arr = _recover_element_forces(model, u, dof_map)
    return LinearFrameResult(
        displacements_mm=u,
        reactions=reactions,
        element_axial_forces=N_arr,
        element_shear_forces=V_arr,
        element_moments=M_arr,
        dof_map=dict(dof_map),
    )
