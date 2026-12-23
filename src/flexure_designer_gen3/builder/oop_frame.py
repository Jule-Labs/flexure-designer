"""Out-of-plane Phase 1: linear 3D-frame analysis of a lowered 2D composition.

Lifts the merged 2D NonlinearModel (all geometry in the global XY plane) to a
6-DOF/node linear 3D frame. Per-node DOF order: (ux, uy, uz, rx, ry, rz).
Sections are rectangles t×h recovered from (A, I_z): per-blade
t = sqrt(12*I1/A1), h = A1/t, then I_op = n*t*h**3/12 and
J = n times the rectangular Saint-Venant torsion constant from out_of_plane.py.
Rigid stubs (family == "rigid_stub"): the rectangular recovery is invalid for
their synthetically scaled (A, I); convention I_op = I_z and J = I_z (rigid in
every direction). G = E / (2*(1+0.3)).

Fidelity: linear Euler-Bernoulli, no shear deformation, no warping, lumped
translational mass (rotary inertia ignored), rigid-stub convention as above.
Beam-fidelity screen, NOT a validated sign-off.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np
import scipy.linalg

from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.materials import (
    dominant_material, material_props, modal_density, uses_user_material,
)
from flexure_designer_gen3.builder.out_of_plane import (
    composition_out_of_plane_report, rectangular_torsion_constant,
)
from flexure_designer_gen3.builder.plywood import plywood_materials
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearModel
from flexure_designer_gen3.nonlinear_compiler import get_pivot_grounded_dofs
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

_NU = 0.3

# Eigenvalues below this floor are rigid-body / numerical zeros (same floor
# modal.py uses for the 2D lumped-translational solve).
_MIN_OMEGA2 = 1e-6

_FIDELITY = (
    "linear-3d-frame: small-displacement Euler-Bernoulli, no shear deformation, "
    "no warping, lumped translational mass only (rotary inertia neglected), "
    "rigid_stub convention Iop=Iz/J=Iz. Beam-fidelity screen, NOT a validated "
    "sign-off."
)


def _local_k_3d(E, A, Iz, Iop, GJ, L):
    k = np.zeros((12, 12))
    a = E * A / L
    t = GJ / L
    k[0, 0] = a;  k[0, 6] = -a;  k[6, 0] = -a;  k[6, 6] = a
    k[3, 3] = t;  k[3, 9] = -t;  k[9, 3] = -t;  k[9, 9] = t
    b1 = 12*E*Iz/L**3; b2 = 6*E*Iz/L**2; b3 = 4*E*Iz/L; b4 = 2*E*Iz/L
    for i, j, v in [(1,1,b1),(1,5,b2),(1,7,-b1),(1,11,b2),(5,5,b3),(5,7,-b2),
                    (5,11,b4),(7,7,b1),(7,11,-b2),(11,11,b3)]:
        k[i, j] = v; k[j, i] = v
    c1 = 12*E*Iop/L**3; c2 = 6*E*Iop/L**2; c3 = 4*E*Iop/L; c4 = 2*E*Iop/L
    for i, j, v in [(2,2,c1),(2,4,-c2),(2,8,-c1),(2,10,-c2),(4,4,c3),(4,8,c2),
                    (4,10,c4),(8,8,c1),(8,10,c2),(10,10,c3)]:
        k[i, j] = v; k[j, i] = v
    return k


def _transform_3d(cx, cy):
    # Local x = element direction (in the global XY plane); local z = global z;
    # local y = z × x. Rows of R are local axes in global coordinates.
    R = np.array([[cx, cy, 0.0], [-cy, cx, 0.0], [0.0, 0.0, 1.0]])
    T = np.zeros((12, 12))
    for b in range(4):
        T[3*b:3*b+3, 3*b:3*b+3] = R
    return T


def _lift_sections(elements: Sequence[CorotationalBeamElement], nu: float = _NU) -> list[dict]:
    """Recover a rectangular (or rigid-stub) 3D section per 2D beam element.

    Returns a list (same order as ``elements``) of dicts with keys
    ``E, A, Iz, Iop, GJ`` — everything :func:`_assemble_3d` needs to build
    the local 12×12 stiffness for each element.

    ``nu`` is the Poisson's ratio used to derive the shear modulus
    ``G = E / (2*(1+nu))`` for the torsional term ``GJ``. Defaults to 0.3
    (spring steel) for backward compatibility with callers that don't know
    the composition's material; :func:`verify_out_of_plane` resolves the
    real material's ``nu`` and passes it through explicitly.
    """
    out = []
    for e in elements:
        E = float(e.E_mpa); A = float(e.area_mm2); Iz = float(e.inertia_mm4)
        G = E / (2.0 * (1.0 + nu))
        if e.family == "rigid_stub":
            Iop, J = Iz, Iz
        else:
            n = max(1, int(getattr(e, "blade_count", 1) or 1))
            A1, I1 = A / n, Iz / n
            t = math.sqrt(12.0 * I1 / A1)
            h = A1 / t
            Iop = n * t * h**3 / 12.0
            J = n * rectangular_torsion_constant(t, h)
        out.append({"E": E, "A": A, "Iz": Iz, "Iop": Iop, "GJ": G * J})
    return out


def _dof_map_3d(model: NonlinearModel) -> dict[str, int]:
    """Map node name -> base global DOF index (6 DOFs/node, contiguous)."""
    return {n.name: 6*i for i, n in enumerate(model.nodes)}


def _assemble_3d(model: NonlinearModel, sections: list[dict]) -> tuple[np.ndarray, dict[str, int]]:
    """Assemble the global 3D-frame stiffness matrix.

    Returns ``(K, dof_map)`` where ``dof_map[node_name]`` is the base global
    DOF index (local offsets 0..5 = ux, uy, uz, rx, ry, rz).
    """
    dm = _dof_map_3d(model)
    pos = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    n_dof = 6 * len(model.nodes)
    K = np.zeros((n_dof, n_dof))
    for e, s in zip(model.elements, sections):
        xa, ya = pos[e.node_a]; xb, yb = pos[e.node_b]
        L = math.hypot(xb - xa, yb - ya)
        if L <= 1e-9:
            raise ValueError(f"zero-length element {e.name}")
        cx, cy = (xb - xa) / L, (yb - ya) / L
        T = _transform_3d(cx, cy)
        k = T.T @ _local_k_3d(s["E"], s["A"], s["Iz"], s["Iop"], s["GJ"], L) @ T
        ia, ib = dm[e.node_a], dm[e.node_b]
        idx = list(range(ia, ia+6)) + list(range(ib, ib+6))
        K[np.ix_(idx, idx)] += k
    # θz moment springs from the 2D model land on rz (local dof 5).
    for s in getattr(model, "pivot_moment_springs", ()) or ():
        node = getattr(s, "node_id", None) or s.get("node")
        kth = getattr(s, "K_theta", None)
        if kth is None:
            kth = s.get("K_theta_N_mm_per_rad")
        K[dm[node]+5, dm[node]+5] += float(kth)
    return K, dm


# ---------------------------------------------------------------------------
# Constraint mapping: 2D (ux, uy, theta) fixed_dofs -> 3D (ux..rz) fixed_dofs.
# ---------------------------------------------------------------------------

# 2D dof_index -> 3D local dof_index (ux->ux, uy->uy, theta->rz).
_DOF2D_TO_3D = {0: 0, 1: 1, 2: 5}


def _fixed_dofs_3d(fixed_dofs_2d: Sequence[tuple[str, int]]) -> list[tuple[str, int]]:
    """Lift 2D Dirichlet constraints to the 3D frame's 6-DOF/node convention.

    Every fixed 2D DOF maps directly (ux->ux, uy->uy, theta->rz). In
    addition:
      - a node with BOTH ux and uy fixed also gets uz fixed (a 2D in-plane
        pin has no information about out-of-plane translation, but a node
        pinned in both in-plane translations is physically a weld/mount
        point, so the out-of-plane translation is grounded too);
      - a node with all three 2D DOFs fixed (a full 2D clamp) also gets rx
        and ry fixed (a full clamp is rigid in every direction, not just
        the in-plane ones).
    """
    by_node: dict[str, set[int]] = {}
    for node_name, dof2 in fixed_dofs_2d:
        by_node.setdefault(node_name, set()).add(dof2)

    out: list[tuple[str, int]] = []
    for node_name, dofs2 in by_node.items():
        for dof2 in sorted(dofs2):
            out.append((node_name, _DOF2D_TO_3D[dof2]))
        if 0 in dofs2 and 1 in dofs2:
            out.append((node_name, 2))  # uz
        if {0, 1, 2} <= dofs2:
            out.append((node_name, 3))  # rx
            out.append((node_name, 4))  # ry
    return out


# ---------------------------------------------------------------------------
# Static solve
# ---------------------------------------------------------------------------


def _solve_3d(
    model: NonlinearModel,
    fixed_dofs_3d: Sequence[tuple[str, int]],
    loads_3d: Mapping[str, tuple[float, float, float, float, float, float]],
    nu: float = _NU,
) -> tuple[np.ndarray, dict[str, int]]:
    """Solve the linear 3D frame for one load case.

    Parameters
    ----------
    model
        The (lowered) 2D NonlinearModel to lift.
    fixed_dofs_3d
        ``(node_name, dof_index)`` pairs, ``dof_index`` in ``0..5``
        (ux, uy, uz, rx, ry, rz). Already in 3D convention — see
        :func:`_fixed_dofs_3d` to lift 2D constraints.
    loads_3d
        ``{node_name: (Fx, Fy, Fz, Mx, My, Mz)}``.
    nu
        Poisson's ratio used to recover the torsional stiffness (see
        :func:`_lift_sections`). Defaults to 0.3 (spring steel).

    Returns
    -------
    (u, dof_map)
        ``u`` is the full-length ``(6*n_nodes,)`` displacement/rotation
        vector (fixed DOFs are zero); ``dof_map[node_name]`` is that node's
        base global DOF index, matching :func:`_dof_map_3d`. Fixed DOFs are
        eliminated by deleting rows/columns (reduced-system solve) rather
        than :func:`nonlinear_linear_solve._apply_dirichlet`'s zero-row/
        set-diagonal-to-1 convention — same solution, and it also shrinks
        the eigenproblem the modal analysis reuses this assembly for.
    """
    if not model.nodes:
        raise ValueError("empty model: zero nodes")

    sections = _lift_sections(model.elements, nu)
    K, dm = _assemble_3d(model, sections)
    n_dof = K.shape[0]

    f = np.zeros(n_dof)
    for node_name, vec in (loads_3d or {}).items():
        if node_name not in dm:
            raise ValueError(f"load node {node_name!r} not in model")
        base = dm[node_name]
        for k in range(6):
            f[base + k] += float(vec[k])

    fixed_idx: set[int] = set()
    for node_name, dof_index in fixed_dofs_3d:
        if node_name not in dm:
            raise ValueError(f"fixed_dofs node {node_name!r} not in model")
        if dof_index not in range(6):
            raise ValueError(f"dof_index must be in 0..5, got {dof_index}")
        fixed_idx.add(dm[node_name] + dof_index)

    free_idx = np.array([i for i in range(n_dof) if i not in fixed_idx], dtype=int)
    u = np.zeros(n_dof)
    if free_idx.size == 0:
        return u, dm

    K_ff = K[np.ix_(free_idx, free_idx)]
    f_f = f[free_idx]
    try:
        u_f = np.linalg.solve(K_ff, f_f)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            f"singular 3D stiffness matrix; rigid body modes detected "
            f"(numpy: {exc}). Provide enough fixed_dofs_3d to ground the system."
        ) from exc

    u[free_idx] = u_f
    return u, dm


# ---------------------------------------------------------------------------
# Modal analysis (lumped translational mass, Guyan-condensed massless DOFs)
# ---------------------------------------------------------------------------


def _lumped_mass_3d(
    model: NonlinearModel,
    dm: dict[str, int],
    output_node: str,
    payload_kg: float,
    density_kg_m3: float,
) -> np.ndarray:
    """Diagonal lumped-translational mass vector, mirroring modal.py:198-231.

    ρ·A·L split in halves onto each element's two end nodes' translational
    (ux, uy, uz) DOFs; rigid_stub elements are excluded (synthetic stiffness
    abstraction, not real mass); payload is added to the output node's three
    translational DOFs. Rotational DOFs always carry zero mass.
    """
    n_dof = 6 * len(model.nodes)
    mass = np.zeros(n_dof)
    pos = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    density_tonne_per_mm3 = density_kg_m3 * 1e-12  # kg/m^3 -> tonne/mm^3

    for e in model.elements:
        if e.family == "rigid_stub":
            continue
        xa, ya = pos[e.node_a]; xb, yb = pos[e.node_b]
        L = math.hypot(xb - xa, yb - ya)
        vol_mm3 = e.area_mm2 * L
        m_half = 0.5 * density_tonne_per_mm3 * vol_mm3
        ia, ib = dm[e.node_a], dm[e.node_b]
        for k in range(3):  # ux, uy, uz
            mass[ia + k] += m_half
            mass[ib + k] += m_half

    if output_node in dm:
        payload_tonne = payload_kg * 1e-3  # kg -> tonne
        io = dm[output_node]
        for k in range(3):
            mass[io + k] += payload_tonne

    return mass


def _oop_modes(
    model: NonlinearModel,
    fixed_dofs_3d: Sequence[tuple[str, int]],
    output_node: str,
    payload_kg: float,
    density_kg_m3: float,
    nu: float = _NU,
) -> tuple[float | None, list[tuple[float, float]], str | None]:
    """Lowest OOP-classified mode (Hz), the first 6 (hz, oop_frac) pairs, and
    a modal-health note.

    ``nu`` is the Poisson's ratio used to assemble the 3D stiffness (see
    :func:`_lift_sections`); defaults to 0.3 (spring steel).

    A mode is classified OOP when ``sum(m*phi_uz**2) / sum(m*(phi_ux**2 +
    phi_uy**2 + phi_uz**2)) > 0.5``. Massless DOFs (all rotational DOFs,
    plus any translational DOF with no adjacent non-rigid-stub element) are
    statically (Guyan) condensed out before the generalized eigensolve —
    same treatment as modal.py's 2D solver.

    The third return value, ``modal_note``, is ``None`` when the modal path
    ran cleanly. It is set to a specific message when either (a) the
    massless-DOF condensation's direct solve hit a singular ``K_rr`` and
    fell back to a least-squares solve (the modes are still returned, but
    the condensation is degraded), or (b) the generalized eigensolve itself
    raised (in which case both the min mode and the modes list are empty —
    a broken modal model, not "no OOP modes found").
    """
    sections = _lift_sections(model.elements, nu)
    K, dm = _assemble_3d(model, sections)
    mass = _lumped_mass_3d(model, dm, output_node, payload_kg, density_kg_m3)
    n_dof = K.shape[0]

    fixed_idx: set[int] = set()
    for node_name, dof_index in fixed_dofs_3d:
        fixed_idx.add(dm[node_name] + dof_index)
    free_idx = np.array([i for i in range(n_dof) if i not in fixed_idx], dtype=int)
    if free_idx.size == 0:
        return None, [], None

    K_free = K[np.ix_(free_idx, free_idx)]
    m_free = mass[free_idx]
    massive = m_free > 0.0
    massless = ~massive
    if not np.any(massive):
        return None, [], None

    modal_note: str | None = None
    if np.any(massless):
        Kmm = K_free[np.ix_(massive, massive)]
        Kmr = K_free[np.ix_(massive, massless)]
        Krr = K_free[np.ix_(massless, massless)]
        try:
            X = np.linalg.solve(Krr, Kmr.T)
        except np.linalg.LinAlgError:
            X = np.linalg.lstsq(Krr, Kmr.T, rcond=None)[0]
            modal_note = (
                "massless-DOF static condensation: K_rr was singular; fell "
                "back to a least-squares solve (np.linalg.lstsq) instead of "
                "a direct solve. The condensed stiffness — and therefore the "
                "reported modes — may be degraded."
            )
        K_c = Kmm - Kmr @ X
        K_c = 0.5 * (K_c + K_c.T)  # kill asymmetry round-off
    else:
        K_c = K_free[np.ix_(massive, massive)]
    M_mm = np.diag(m_free[massive])

    try:
        eigenvalues, vec_red = scipy.linalg.eigh(K_c, M_mm)
    except Exception as exc:  # noqa: BLE001 -- eigensolve failure degrades to "no modes"
        return None, [], (
            f"generalized eigensolve failed ({type(exc).__name__}: {exc}); "
            "no modes could be computed (this is a broken modal model, not "
            "an absence of out-of-plane modes)."
        )

    massive_global = free_idx[massive]
    local_type = massive_global % 6  # guaranteed in {0, 1, 2}: only translations get mass
    m_vals = m_free[massive]
    uz_sel = local_type == 2

    pairs: list[tuple[float, float]] = []
    for i in range(len(eigenvalues)):
        lam = float(eigenvalues[i])
        if lam < _MIN_OMEGA2:
            continue
        freq = math.sqrt(lam) / (2.0 * math.pi)
        phi = vec_red[:, i]
        den = float(np.sum(m_vals * phi**2))
        frac = float(np.sum(m_vals[uz_sel] * phi[uz_sel]**2) / den) if den > 0 else 0.0
        pairs.append((freq, frac))

    oop_min = next((f for f, frac in pairs if frac > 0.5), None)
    return oop_min, pairs[:6], modal_note


def _resolve_nu(comp: Any) -> float:
    """Look up Poisson's ratio from ``comp``'s dominant material.

    Fails soft to ``_NU`` (0.3, spring steel) if the dominant material name
    isn't registered in the materials registry (or any other lookup error),
    since this is a modelling-fidelity input, not something that should
    crash a fail-soft verifier.

    Raises ValueError if a user-supplied material has no Poisson's ratio
    (issue #45). The torsional stiffness then has no basis.
    """
    if uses_user_material(comp):
        if plywood_materials(comp):  # also when another material is dominant
            raise ValueError("the out-of-plane stiffness of plywood is not modelled")
        nu = material_props(dominant_material(comp)).nu
        if nu is None:
            raise ValueError("no Poisson's ratio was given for the user-supplied material")
        return float(nu)
    try:
        return float(material_props(dominant_material(comp)).nu)
    except Exception:  # noqa: BLE001 -- fail-soft: unknown material -> spring-steel nu
        return _NU


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def verify_out_of_plane(
    comp: Any,
    *,
    payload_kg: float = 0.0,
    density_kg_m3: float | None = None,
) -> dict:
    """Lift a builder Composition's lowered 2D beam model to a linear 3D
    frame and probe out-of-plane stiffness, tip/tilt stiffness, and modes.

    Parameters
    ----------
    comp
        A builder Composition (anything :func:`lower_composition_to_model`
        accepts).
    payload_kg
        Point mass added at the output node's three translational DOFs for
        the modal analysis. Default 0.0 (bare structure).
    density_kg_m3
        Material density for the lumped mass matrix. Default ``None``,
        meaning "infer": the density is looked up from ``comp``'s dominant
        material via
        :func:`flexure_designer_gen3.builder.materials.density_for_composition`
        (falling back to 7850, spring steel, if the composition's material
        can't be resolved). A composition lowered with, e.g., PLA stiffness
        (~57x softer than steel) previously silently kept the spring-steel
        modal mass by default, throwing the reported modes off by roughly
        sqrt(rho_steel / rho_pla). Pass an explicit float to override
        inference.

    Returns
    -------
    dict
        Keys: ``ok, oop_stiffness_n_per_mm, tip_stiffness_nmm_per_rad,
        tilt_stiffness_nmm_per_rad, in_plane_stiffness_n_per_mm,
        in_plane_consistency_rel_err, oop_min_mode_hz, oop_modes_hz,
        density_kg_m3_used, nu_used, modal_note, stiffness_ratio_in_over_oop,
        proxy_comparison, fidelity, error``.
        ``nu_used`` is the Poisson's ratio used to build the torsional
        stiffness (see :func:`_lift_sections`), resolved from ``comp``'s
        dominant material (:func:`_resolve_nu`) — previously this was
        unconditionally 0.3 (spring steel) even for, e.g., PLA (nu=0.36),
        making torsional terms wrong by several percent for non-steel
        materials.
        ``ok`` is True only when the 3D lift's in-plane result agrees with
        the existing 2D solver within 1e-3 relative error (a self-consistency
        gate, not a physical-correctness gate) and no exception occurred.
        ``ok`` does NOT reflect the health of the modal analysis (mass
        condensation / eigensolve) — that's reported separately via
        ``modal_note``: ``None`` when the modal path ran clean, or a
        specific message when the massless-DOF condensation fell back to a
        least-squares solve (singular ``K_rr``) or the eigensolve itself
        raised (in which case ``oop_min_mode_hz`` is ``None`` and
        ``oop_modes_hz`` is empty).
        Fail-soft: never raises — any exception is caught, ``ok`` set False
        and ``error`` set to the exception message.
    """
    try:
        density_kg_m3_used = (
            float(density_kg_m3) if density_kg_m3 is not None
            else modal_density(comp, default=None)
        )
        nu_used = _resolve_nu(comp)
        lo = lower_composition_to_model(comp)
        model = lo.model
        # Union pivot-grounded translational DOFs into the constraint set, same
        # pattern as nonlinear_finite_stroke.verify_finite_stroke (:691) and
        # deformation_export.py (:361): dedupe via dict.fromkeys, feed the
        # combined list to both the 3D lift and the 2D consistency solve below.
        fixed_2d: list[tuple[str, int]] = list(
            dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(model)))
        )
        fixed3d = _fixed_dofs_3d(fixed_2d)

        # ---- k_in: unit force at input_dof node along its declared 2D axis.
        in_node, in_axis2d = lo.input_dof
        in_axis3d = {0: 0, 1: 1}[in_axis2d]  # 0=Fx, 1=Fy; only translational inputs supported
        load3d = [0.0]*6
        load3d[in_axis3d] = 1.0
        u3d, dm3d = _solve_3d(model, fixed3d, {in_node: tuple(load3d)}, nu_used)
        u_in_3d = u3d[dm3d[in_node] + in_axis3d]
        k_in = float(1.0 / abs(u_in_3d))

        # ---- 2D consistency check: same unit load through the existing 2D solver.
        fx2d = 1.0 if in_axis2d == 0 else 0.0
        fy2d = 1.0 if in_axis2d == 1 else 0.0
        moment_springs = [
            {"node": s.node_id, "K_theta_N_mm_per_rad": s.K_theta}
            for s in (model.pivot_moment_springs or ())
        ]
        result2d = solve_linear_frame(
            model,
            loads={in_node: (fx2d, fy2d, 0.0)},
            fixed_dofs=fixed_2d,
            moment_springs=moment_springs,
        )
        ux2d_i, uy2d_i, _th2d_i = result2d.dof_map[in_node]
        u_in_2d = result2d.displacements_mm[ux2d_i if in_axis2d == 0 else uy2d_i]
        rel_err = float(abs(u_in_3d - u_in_2d) / max(abs(u_in_2d), 1e-12))

        # ---- oop_stiffness: unit Fz at output_dof node.
        out_node, _out_axis2d = lo.output_dof
        u_fz, dm_fz = _solve_3d(model, fixed3d, {out_node: (0.0, 0.0, 1.0, 0.0, 0.0, 0.0)}, nu_used)
        uz = u_fz[dm_fz[out_node] + 2]
        oop_k = float(1.0 / abs(uz))

        # ---- tip: unit Mx at output node.
        u_mx, dm_mx = _solve_3d(model, fixed3d, {out_node: (0.0, 0.0, 0.0, 1.0, 0.0, 0.0)}, nu_used)
        rx = u_mx[dm_mx[out_node] + 3]
        tip_k = float(1.0 / abs(rx))

        # ---- tilt: unit My at output node.
        u_my, dm_my = _solve_3d(model, fixed3d, {out_node: (0.0, 0.0, 0.0, 0.0, 1.0, 0.0)}, nu_used)
        ry = u_my[dm_my[out_node] + 4]
        tilt_k = float(1.0 / abs(ry))

        if density_kg_m3_used is None:
            oop_min_hz, oop_modes = None, []
            modal_note = "no density was given for the user-supplied material"
        else:
            oop_min_hz, oop_modes, modal_note = _oop_modes(
                model, fixed3d, out_node, payload_kg, density_kg_m3_used, nu_used,
            )
        oop_min_hz = float(oop_min_hz) if oop_min_hz is not None else None
        oop_modes = [(float(f), float(frac)) for f, frac in oop_modes]

        # ---- proxy comparison: closed-form per-blade OOP proxy (out_of_plane.py).
        proxy_comparison = None
        try:
            proxy_rpt = composition_out_of_plane_report(comp, payload_kg=payload_kg)
            if proxy_rpt.n_blades > 0 and proxy_rpt.min_k_op > 0:
                proxy_comparison = {
                    "proxy_oop_stiffness_n_per_mm": float(proxy_rpt.min_k_op),
                    "rel_delta": float((oop_k - proxy_rpt.min_k_op) / proxy_rpt.min_k_op),
                }
        except Exception:  # noqa: BLE001 -- proxy is best-effort context, not load-bearing
            proxy_comparison = None

        ok = bool(rel_err <= 1e-3)
        return {
            "ok": ok,
            "oop_stiffness_n_per_mm": oop_k,
            "tip_stiffness_nmm_per_rad": tip_k,
            "tilt_stiffness_nmm_per_rad": tilt_k,
            "in_plane_stiffness_n_per_mm": k_in,
            "in_plane_consistency_rel_err": rel_err,
            "oop_min_mode_hz": oop_min_hz,
            "oop_modes_hz": oop_modes,
            "density_kg_m3_used": density_kg_m3_used,
            "nu_used": nu_used,
            "modal_note": modal_note,
            "stiffness_ratio_in_over_oop": float(k_in / oop_k),
            "proxy_comparison": proxy_comparison,
            "fidelity": _FIDELITY,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 -- verify_out_of_plane must fail-soft, never raise
        return {
            "ok": False,
            "oop_stiffness_n_per_mm": None,
            "tip_stiffness_nmm_per_rad": None,
            "tilt_stiffness_nmm_per_rad": None,
            "in_plane_stiffness_n_per_mm": None,
            "in_plane_consistency_rel_err": None,
            "oop_min_mode_hz": None,
            "oop_modes_hz": None,
            "density_kg_m3_used": None,
            "nu_used": None,
            "modal_note": None,
            "stiffness_ratio_in_over_oop": None,
            "proxy_comparison": None,
            "fidelity": _FIDELITY,
            "error": str(exc),
        }
