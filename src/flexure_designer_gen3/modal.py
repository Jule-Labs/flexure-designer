"""First-resonance (modal) analysis for builder compositions.

Computes the lowest natural frequencies of a 2D flexure by solving the
generalized eigenvalue problem:

    K φ = ω² M φ

with K the linear material stiffness and M the lumped-translational mass
matrix, both restricted to free DOFs.

Unit convention (mm-N-MPa system)
----------------------------------
All length quantities are in **mm**, forces in **N**.  For the mass matrix
the consistent unit pairing is:

    K units: N/mm
    M units: tonnes  (1 tonne = 1000 kg)

With these two units ω² = K/M has SI units of rad²/s²:

    [N/mm] / [tonne] = [N/mm / (1000 kg)]
                     = [(kg·m/s²) / (mm · 1000 kg)]
                     = [m / (1000 · s² · mm)]
                     = [1000 mm / (1000 · s² · mm)]  (1 m = 1000 mm)
                     = [1 / s²]   ✓

Therefore:
  • density must be in **tonne/mm³** = density_kg_m3 × 1e-12
  • point masses must be in **tonnes** = mass_kg × 1e-3
  • natural frequency f = sqrt(λ) / (2π)   [Hz]

Mass matrix approximation
--------------------------
**Lumped-translational** only.  For each element of geometric length L and
mass m_e = rho * A * L (all in consistent units):

  • Half the element mass (m_e / 2) is added to each of the two end nodes'
    translational DOFs (ux and uy).
  • Rotary inertia is neglected (adequate for v1; dominant error when
    slender blade L/t >> 1, which is exactly the case here).

This is documented here rather than hidden: the lumped-translational
approximation under-predicts frequencies by ~1–3 % versus the consistent
mass matrix for the first bending mode of a cantilever but is simple,
positive-definite, and sufficient for a vibration-immunity check.

Point masses
-------------
Additional concentrated masses (e.g. the WLI head on the output stage) are
added to the two translational DOFs of the named node.  Rotary inertia of
point masses is not included.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping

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
)


__all__ = [
    "ModalResult",
    "compute_first_modes",
    "first_mode_hz",
]


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModalResult:
    """Result of a lumped-mass modal analysis.

    Attributes
    ----------
    frequencies_hz
        Natural frequencies of the first *n_modes* modes, in ascending order.
        Filtered to positive real values only (rigid-body modes at ω≈0 are
        excluded).  May be shorter than *n_modes* if fewer positive
        eigenvalues exist.
    participation_hint
        Per-mode dominant DOF direction string: 'x', 'y', or 'theta'.
        Determined from which translational DOF component has the largest
        absolute value in the eigenvector at the free DOFs.  Empty string
        when the mode shape could not be categorised.
    notes
        Human-readable diagnostic string summarising the analysis.
    """
    frequencies_hz: list[float]
    participation_hint: list[str]
    notes: str

    def to_dict(self) -> dict:
        return {
            "frequencies_hz": self.frequencies_hz,
            "participation_hint": self.participation_hint,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# Minimum eigenvalue filter (same philosophy as buckling.py)
# ---------------------------------------------------------------------------

# Eigenvalues below this floor are treated as rigid-body / numerical zeros.
# With K in N/mm and M in tonnes, λ = ω² ~ (2π × f)².  At f = 0.001 Hz
# (below any physical structural mode) λ ~ 4×10⁻⁸.  We use 1e-6 as a safe
# threshold.
_MIN_OMEGA2: float = 1e-6


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _assemble_K_and_M(
    model: NonlinearModel,
    dof_map: Mapping[str, tuple[int, int, int]],
    *,
    density_tonne_per_mm3: float,
    point_masses_tonne: dict[str, float],
    out_of_plane_thickness_mm: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Assemble global stiffness K and lumped-translational mass matrix M.

    Parameters
    ----------
    model
        NonlinearModel (undeformed geometry + section properties).
    dof_map
        DOF index map from _build_dof_map.
    density_tonne_per_mm3
        Material density in tonne/mm³ = density_kg_m3 × 1e-12.
    point_masses_tonne
        Additional concentrated masses in tonnes, keyed by node name.
    out_of_plane_thickness_mm
        Fallback out-of-plane plate thickness (mm) used when no element
        carries an explicit out_of_plane_thickness_mm attribute.  Required
        to compute element volume = A_in_plane × L × (h / t_in_plane)
        for section area recovery.  NOTE: CorotationalBeamElement stores
        area_mm2 directly, so we use area_mm2 × L directly without needing
        the out-of-plane thickness for volume.  The parameter is kept in the
        signature for future extension and documentation clarity.
    """
    n_nodes = len(model.nodes)
    n_dof = 3 * n_nodes
    nodes_by_name = {n.name: n for n in model.nodes}

    K = np.zeros((n_dof, n_dof))
    M = np.zeros((n_dof, n_dof))

    for elem in model.elements:
        na = nodes_by_name[elem.node_a]
        nb = nodes_by_name[elem.node_b]
        x_a, y_a = na.x_mm, na.y_mm
        x_b, y_b = nb.x_mm, nb.y_mm

        dx = x_b - x_a
        dy = y_b - y_a
        L_geom = float(np.hypot(dx, dy))
        if L_geom <= 0.0:
            raise LinearSolveError(
                f"element {elem.name!r} has zero geometric length"
            )
        angle = float(np.arctan2(dy, dx))

        ia, ja, ka = dof_map[elem.node_a]
        ib, jb, kb = dof_map[elem.node_b]
        idx = np.array([ia, ja, ka, ib, jb, kb])

        # ---- Stiffness (linear Euler-Bernoulli, same as solve_linear_frame) -
        K_local = _local_stiffness_frame(
            elem.E_mpa, elem.area_mm2, elem.inertia_mm4, L_geom
        )
        T = _global_transform(angle)
        K_elem = T.T @ K_local @ T
        K[np.ix_(idx, idx)] += K_elem

        # ---- Lumped-translational mass matrix ------------------------------
        # Element volume (mm³) = cross-section area_mm2 × geometric length.
        # area_mm2 from CorotationalBeamElement already includes blade_count
        # and out-of-plane thickness: A = n_blades × t_in_plane × h_oop.
        # Mass in tonnes.
        #
        # Synthetic rigid stubs are EXCLUDED from mass lumping (2026-06-12,
        # WLI 2-DOF arc): their area is inflated ~1000× as a stiffness
        # abstraction (STUB_STIFFNESS_RATIO), which lumped ~0.4 kg of fake
        # steel PER STUB onto stage nodes and dominated every mode. Same
        # filter class as sample_element_stresses' rigid_stub guard (M1
        # reviewer). Known v1 approximation: the rigid island's REAL mass
        # (grams-scale plate) is not re-added; negligible against payloads
        # but under-counts bare-structure stage inertia.
        if elem.family == "rigid_stub":
            continue
        vol_mm3 = elem.area_mm2 * L_geom
        m_elem = density_tonne_per_mm3 * vol_mm3   # tonnes

        # Half the element mass to each end node's translational DOFs.
        # Rotary inertia neglected (lumped approximation, documented above).
        m_half = 0.5 * m_elem
        M[ia, ia] += m_half  # ux at node_a
        M[ja, ja] += m_half  # uy at node_a
        M[ib, ib] += m_half  # ux at node_b
        M[jb, jb] += m_half  # uy at node_b
        # Rotational DOFs (ka, kb) get zero mass — lumped-translational only.

    # Point masses: add to translational DOFs of named node.
    for node_name, m_pt in point_masses_tonne.items():
        if node_name not in dof_map:
            raise LinearSolveError(
                f"point_masses node {node_name!r} not in model"
            )
        ipt, jpt, _ = dof_map[node_name]
        M[ipt, ipt] += m_pt
        M[jpt, jpt] += m_pt

    return K, M


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------


def compute_first_modes(
    model: NonlinearModel,
    fixed_dofs: Iterable[tuple[str, int]],
    *,
    density_kg_m3: float = 7850.0,
    out_of_plane_thickness_mm: float = 3.0,
    point_masses: dict[str, float] | None = None,
    n_modes: int = 3,
) -> ModalResult:
    """Compute the first *n_modes* natural frequencies of the model.

    Uses a lumped-translational mass matrix (rotary inertia neglected).
    Solves the generalized eigenproblem K φ = ω² M φ on the free DOFs via
    scipy.linalg.eigh (symmetric, dense).

    Parameters
    ----------
    model
        NonlinearModel (undeformed geometry, section properties A and I per
        element, node coordinates in mm).
    fixed_dofs
        Iterable of (node_name, dof_index) Dirichlet constraints.
        Same convention as solve_linear_frame: dof_index in {0, 1, 2}.
    density_kg_m3
        Material density in kg/m³.  Default 7850 (spring steel).
        Converted internally to tonne/mm³ = density_kg_m3 × 1e-12.
    out_of_plane_thickness_mm
        Plate thickness in mm (kept for signature clarity; see _assemble
        docstring).  Default 3.0 mm.
    point_masses
        Optional dict mapping node_name → mass_kg.  Converted to tonnes
        internally.  Useful for adding payload mass (e.g. WLI head) at a
        specific node.
    n_modes
        Number of lowest modes to return.  Default 3.

    Returns
    -------
    ModalResult
        frequencies_hz: list of up to n_modes positive natural frequencies
        in ascending order.

    Raises
    ------
    LinearSolveError
        If the model is empty, has fixed DOF name mismatches, or contains
        zero-length elements.
    """
    if not model.nodes:
        raise LinearSolveError("empty model: zero nodes")

    # Unit conversion: density kg/m³ → tonne/mm³.
    # 1 tonne = 1000 kg; 1 m³ = 1e9 mm³ → 1 kg/m³ = 1e-12 tonne/mm³.
    density_tonne_per_mm3: float = density_kg_m3 * 1e-12

    # Point masses kg → tonne.
    point_masses_tonne: dict[str, float] = {}
    if point_masses:
        for node_name, m_kg in point_masses.items():
            point_masses_tonne[node_name] = m_kg * 1e-3

    dof_map = _build_dof_map(model)
    n_dof = 3 * len(model.nodes)

    K, M = _assemble_K_and_M(
        model,
        dof_map,
        density_tonne_per_mm3=density_tonne_per_mm3,
        point_masses_tonne=point_masses_tonne,
        out_of_plane_thickness_mm=out_of_plane_thickness_mm,
    )

    # Build fixed DOF index set.
    fixed_dofs_list = list(fixed_dofs)
    fixed_set: set[int] = set()
    for node_name, dof_idx in fixed_dofs_list:
        if node_name not in dof_map:
            raise LinearSolveError(
                f"fixed_dofs node {node_name!r} not in model"
            )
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
        return ModalResult(
            frequencies_hz=[],
            participation_hint=[],
            notes="All DOFs are fixed; no free DOFs for modal analysis.",
        )

    K_free = K[np.ix_(free_idx, free_idx)]
    M_free = M[np.ix_(free_idx, free_idx)]

    # Static (Guyan) condensation of massless DOFs (2026-06-12, WLI 2-DOF
    # arc). The lumped-translational mass matrix leaves rotational DOFs
    # massless. The previous treatment gave them a fake epsilon mass
    # (min_nonzero × 1e-8) to make M positive definite — but that made
    # kappa(M) ~ 1e13 (payload 5e-4 tonne vs eps masses ~1e-17), and with
    # rigid-stub stiffness (kappa(K) ~ 1e6) the Cholesky-based generalized
    # eigensolve exceeded double precision: the low modes were eigensolver
    # noise. PROVEN by a 1-ulp coupler-length perturbation flipping the p7
    # single-stage clamped F1 between 31.69 and 89.43 Hz while K and M were
    # identical to 1e-21 relative. Condensing K onto the massive DOFs
    # (K_red = Kmm − Kms Kss⁻¹ Ksm) is the textbook lumped-mass treatment:
    # no fake masses, kappa(M_red) = real mass spread only.
    diag_M = np.diag(M_free).copy()
    massless = diag_M <= 0.0
    massive = ~massless
    if not np.any(massive):
        return ModalResult(
            frequencies_hz=[],
            participation_hint=[],
            notes="no massive DOFs after mass lumping; modal analysis n/a",
        )
    X: np.ndarray | None = None
    if np.any(massless):
        Kmm = K_free[np.ix_(massive, massive)]
        Kms = K_free[np.ix_(massive, massless)]
        Kss = K_free[np.ix_(massless, massless)]
        try:
            X = np.linalg.solve(Kss, Kms.T)
        except np.linalg.LinAlgError:
            # Kss singular: a massless DOF with no rotational stiffness path
            # (e.g. a frictionless pivot without a moment spring). Use
            # least-squares condensation rather than failing the whole
            # analysis; the affected mode shapes are approximate.
            X = np.linalg.lstsq(Kss, Kms.T, rcond=None)[0]
        K_red = Kmm - Kms @ X
        K_red = 0.5 * (K_red + K_red.T)  # kill asymmetry round-off
        M_red = M_free[np.ix_(massive, massive)]
    else:
        K_red = K_free
        M_red = M_free

    # Solve symmetric generalized eigenproblem K φ = ω² M φ on the
    # condensed (all-massive) system. eigh returns eigenvalues ascending.
    try:
        eigenvalues, vec_red = scipy.linalg.eigh(K_red, M_red)
    except Exception as exc:
        return ModalResult(
            frequencies_hz=[],
            participation_hint=[],
            notes=f"scipy.linalg.eigh failed: {exc}",
        )

    # Reconstruct full free-DOF eigenvectors for the participation hints:
    # massless DOFs follow statically, phi_s = −Kss⁻¹ Ksm phi_m = −X phi_m.
    eigenvectors = np.zeros((n_free, vec_red.shape[1]))
    eigenvectors[massive, :] = vec_red
    if X is not None and np.any(massless):
        eigenvectors[massless, :] = -X @ vec_red

    # Filter to positive eigenvalues (rigid-body modes at ω≈0 excluded).
    # f = sqrt(λ) / (2π)  [Hz]

    # Build masks for x, y, theta DOFs from the global indices of free DOFs.
    # free_idx[j] is the global DOF index; global_dof % 3 determines the type:
    # 0 → ux, 1 → uy, 2 → θ.
    x_mask = np.array([free_idx[j] % 3 == 0 for j in range(n_free)])
    y_mask = np.array([free_idx[j] % 3 == 1 for j in range(n_free)])
    t_mask = np.array([free_idx[j] % 3 == 2 for j in range(n_free)])

    freq_hint_pairs: list[tuple[float, str]] = []
    for i, lam in enumerate(eigenvalues):
        if float(lam) < _MIN_OMEGA2:
            continue
        freq = math.sqrt(float(lam)) / (2.0 * math.pi)

        # Participation hint: dominant translational DOF in this eigenvector.
        phi = eigenvectors[:, i]  # free-DOF eigenvector
        # Classify by largest |component| among x-DOFs vs y-DOFs vs theta,
        # using masks built from the global DOF indices.
        x_amp = float(np.max(np.abs(phi[x_mask]))) if np.any(x_mask) else 0.0
        y_amp = float(np.max(np.abs(phi[y_mask]))) if np.any(y_mask) else 0.0
        t_amp = float(np.max(np.abs(phi[t_mask]))) if np.any(t_mask) else 0.0
        hint = "x" if x_amp >= y_amp and x_amp >= t_amp else (
            "y" if y_amp >= t_amp else "theta"
        )

        freq_hint_pairs.append((freq, hint))

        if len(freq_hint_pairs) >= n_modes:
            break

    frequencies_hz = [f for f, _ in freq_hint_pairs]
    participation_hint = [h for _, h in freq_hint_pairs]

    n_positive = sum(1 for lam in eigenvalues if float(lam) >= _MIN_OMEGA2)
    notes = (
        f"Lumped-translational modal analysis. "
        f"n_free_dof={n_free}, n_positive_eigenvalues={n_positive}, "
        f"n_modes_returned={len(frequencies_hz)}. "
        f"density={density_kg_m3} kg/m³ → {density_tonne_per_mm3:.3e} tonne/mm³. "
        f"Rotary inertia neglected (lumped-translational approximation); "
        f"massless DOFs statically condensed (Guyan). "
        f"Point masses: {dict(point_masses or {})}. "
        f"omega2_filter_floor={_MIN_OMEGA2}."
    )
    return ModalResult(
        frequencies_hz=frequencies_hz,
        participation_hint=participation_hint,
        notes=notes,
    )


def first_mode_hz(
    comp,
    *,
    payload_kg: float = 0.5,
    density_kg_m3: float = 7850.0,
    out_of_plane_thickness_mm: float = 3.0,
    n_modes: int = 3,
    clamp_input: bool = False,
) -> ModalResult:
    """Convenience wrapper: lower a builder Composition and compute its modes.

    Attaches *payload_kg* as a point mass at the output node (representing
    e.g. the WLI head on the moving stage), then calls compute_first_modes.

    Parameters
    ----------
    comp
        A :class:`~flexure_designer_gen3.builder.composition.Composition`.
    payload_kg
        Mass of the concentrated payload at the output node in kg.
        Default 0.5 kg (WLI head).
    density_kg_m3
        Spring-steel density.  Default 7850 kg/m³.
    out_of_plane_thickness_mm
        Fallback out-of-plane thickness in mm.  Default 3.0 mm.
    n_modes
        Number of lowest modes to return.
    clamp_input
        When True, the input drive DOF is added to the fixed set before
        solving, mimicking operation with a stiff displacement-source
        actuator (e.g. a motorized screw) that holds the input in place.

        *Clamped* = operationally correct for a stiff displacement-source
        actuator (motorized screw); the input-arm mode is suppressed and
        the reported first mode is the first structural mode the actuator
        does not eliminate.

        *Free* (default, clamp_input=False) = worst case (handling,
        assembly, actuator disengaged); the input-arm mode is unconstrained
        and often appears as the lowest mode.

        If ``lowered.input_dof[0]`` is an empty string (no input node
        resolved), the flag is silently ignored and the call behaves as
        if clamp_input=False.

    Returns
    -------
    ModalResult

    Raises
    ------
    LinearSolveError
        If the lowered model has structural issues.
    ValueError
        If the composition cannot be lowered (e.g. connectivity failure).
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model

    lowered = lower_composition_to_model(comp)

    # Attach payload at the output node.
    output_node = lowered.output_dof[0]
    point_masses: dict[str, float] = {}
    if output_node and payload_kg > 0.0:
        point_masses[output_node] = payload_kg

    # Build fixed DOF list, optionally clamping the input drive DOF.
    fixed_dofs = list(lowered.fixed_dofs)
    if clamp_input:
        input_node = lowered.input_dof[0]
        if input_node:  # non-empty string: a real node was resolved
            fixed_dofs.append((input_node, lowered.input_dof[1]))

    return compute_first_modes(
        lowered.model,
        fixed_dofs,
        density_kg_m3=density_kg_m3,
        out_of_plane_thickness_mm=out_of_plane_thickness_mm,
        point_masses=point_masses if point_masses else None,
        n_modes=n_modes,
    )
