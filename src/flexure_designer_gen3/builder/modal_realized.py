"""Realized-CONTINUUM modal analysis for flexure mounts / dampers (Q-DYN-1).

This is the **continuum / realized-fidelity** counterpart to the beam-skeleton
modal in :mod:`flexure_designer_gen3.modal` (``compute_first_modes`` /
``first_mode_hz``). Just as :func:`realized_fea.verify_realized` FEAs the
*realized acquired per-process slot-plate solid* (acquisition geometry, NOT a manufacturability certificate — `gate_manufacturability` is the authority and is not run here) rather than the idealized beam skeleton, this
module solves the generalized eigenproblem

    K φ = ω² M φ

on the SAME realized triangle-continuum mesh — K from the CST plane-stress
assembly, M a lumped translational mass matrix from the material density times
the element geometry, PLUS a payload point mass deposited at a declared anchor.
The mounts are fixed (Dirichlet); the lowest ``n_modes`` natural frequencies +
mode shapes are returned.

DISTINCT FROM THE BEAM MODAL — DO NOT CONFLATE THE TWO
-------------------------------------------------------
``modal.compute_first_modes`` runs on the ~14-element beam skeleton (fast,
coarse). ``verify_modal`` (here) runs on the realized continuum mesh (~10s of
thousands of DOF, slow, refined-fidelity). The two answer the SAME question at
DIFFERENT fidelity; quoting a beam-modal number as a continuum result (or vice
versa) is the FSR-fidelity-confusion fault mode this project has been bitten by
before. The reported ``frequencies_hz`` here are CONTINUUM/realized fidelity.

PLANE-STRESS 2D — IN-PLANE MODES ONLY (a genuine slice-1 limitation)
--------------------------------------------------------------------
The realized FEA is a 2D plane-stress model. It captures only the **in-plane**
modes (translation in the x-y plate plane and in-plane rotation). The
**out-of-plane** modes — piston/bounce along the plate normal, rocking/tilt
about an in-plane axis, and torsion about the plate-normal axis — are
**ABSENT**. For a real isolator those out-of-plane modes are frequently the
LOWEST (and most important) physical modes. Therefore the reported f1 is the
lowest IN-PLANE mode, NOT necessarily the global fundamental of the physical 3D
mount. A full 3D / shell modal is a later slice.

Unit convention (matches :mod:`flexure_designer_gen3.modal`)
------------------------------------------------------------
mm-N-MPa system. With K in N/mm and M in tonnes, ω² = K/M comes out in 1/s²:

  • density_tonne_per_mm3 = density_kg_m3 × 1e-12
  • payload point mass in tonnes = payload_kg × 1e-3
  • natural frequency f = sqrt(λ) / (2π)  [Hz]

Mass matrix: lumped-translational. Per CST triangle of in-plane area A (mm²) and
out-of-plane depth h (= ``material.thickness`` mm), element mass
m_el = density_tonne_per_mm3 × A × h (tonnes); m_el/3 is deposited to each of the
three triangle nodes' two translational DOFs. Rotary inertia is neglected
(lumped approximation).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse
import scipy.sparse.linalg

from flexure_designer.analysis import _assemble_cst_sparse

from flexure_designer_gen3.builder.realized_fea import (
    MIN_PATCH_NODES,
    REASON_GEOMETRY_FAILED,
    REASON_GMSH_UNAVAILABLE,
    REASON_PATCH_UNRESOLVED,
    _DEFAULT_MATERIAL,
    _DEFAULT_MESH_SIZE,
    _acquire_manufacturable_geometry,
    _mesh_solid,
    _resolve_patch,
)

# A modal solve with NO payload anchor declared cannot place the isolated mass,
# so it fails closed with this reason (slice 1 reuses the ``output`` role to mark
# the payload location — AnchorRole is a hard-pinned Literal, so we do NOT add a
# new role).
REASON_NO_PAYLOAD_ANCHOR = "no_payload_anchor"
# Eigenvalues below this floor are rigid-body / numerical zeros (same threshold
# convention as modal.py: at f = 0.001 Hz, λ = ω² ~ 4e-8; 1e-6 is a safe floor).
_MIN_OMEGA2 = 1e-6


@dataclass(frozen=True)
class ModalVerdict:
    """Realized-continuum modal verdict (in-plane modes only — see module doc)."""

    process: str
    ok: bool
    reason: str | None
    payload_kg: float
    frequencies_hz: tuple[float, ...] = ()
    mode_dominant_axis: tuple[str, ...] = ()
    n_nodes: int | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        """Strict, JSON-serializable rendering (non-finite floats → ``None``).

        Mirrors :meth:`realized_fea.RealizedVerdict.to_dict` so the output
        survives ``json.dumps(..., allow_nan=False)`` and downstream automation
        never sees a bare ``Infinity``/``NaN`` token.
        """

        def _fin(x):
            if isinstance(x, float) and not math.isfinite(x):
                return None
            return x

        return {
            "process": self.process,
            "ok": self.ok,
            "reason": self.reason,
            "payload_kg": _fin(self.payload_kg),
            "frequencies_hz": [_fin(float(f)) for f in self.frequencies_hz],
            "mode_dominant_axis": list(self.mode_dominant_axis),
            "n_nodes": self.n_nodes,
            "notes": list(self.notes),
        }


_IN_PLANE_CAVEAT = (
    "PLANE-STRESS 2D: in-plane modes ONLY. Out-of-plane piston/rocking + "
    "normal-axis torsion are ABSENT (often the lowest physical modes of a real "
    "mount). The reported f1 is the lowest IN-PLANE mode."
)
_FIDELITY_NOTE = (
    "Realized-CONTINUUM modal (meshed ACQUIRED per-process slot-plate solid; acquisition, "
        "NOT a gate_manufacturability certificate), distinct from the "
    "beam-skeleton modal.compute_first_modes. Do not quote across fidelities."
)


def _assemble_lumped_mass(points, triangles, *, density_tonne_per_mm3, depth_mm):
    """Lumped-translational diagonal mass matrix M (tonnes) on the realized mesh.

    Per CST triangle: m_el = density × area_mm2 × depth_mm; m_el/3 deposited to
    each of the three nodes' two translational DOFs. Returns a 1-D array
    ``node_mass[N]`` (tonnes per node, translational) — the global M is
    ``diag(repeat(node_mass, 2))``.

    Uses the SAME signed-area cross product as ``_assemble_cst_sparse`` so the
    mass and stiffness refer to one identical element geometry.
    """
    pts = np.asarray(points, dtype=float)
    tris = np.asarray(triangles, dtype=int)
    node_mass = np.zeros(len(pts), dtype=float)

    for tri in tris:
        i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        xi, yi = pts[i]
        xj, yj = pts[j]
        xk, yk = pts[k]
        area2 = (xj - xi) * (yk - yi) - (xk - xi) * (yj - yi)
        if abs(area2) < 1e-30:
            continue
        area = abs(area2) / 2.0
        m_el = density_tonne_per_mm3 * area * depth_mm  # tonnes
        m_third = m_el / 3.0
        node_mass[i] += m_third
        node_mass[j] += m_third
        node_mass[k] += m_third

    return node_mass


def verify_modal(
    comp,
    payload_kg: float,
    *,
    process: str = "wire_edm",
    density_kg_m3: float = 7850.0,
    mesh_size: float | None = None,
    n_modes: int = 6,
    material=None,
    limits=None,
    enforce_limits: bool = True,
) -> ModalVerdict:
    """Realized-continuum modal analysis of a flexure mount carrying a payload.

    Solves ``K φ = ω² M φ`` on the realized ACQUIRED per-process slot-plate solid (the
    same `_acquire_manufacturable_geometry` slot-plate the realized viewer uses — acquisition,
    NOT the authoritative `gate_manufacturability`; a modal frequency is not a buildability cert): the
    ``mount`` anchors are fixed (Dirichlet), a ``payload_kg`` point mass is lumped
    at the ``output`` anchor patch (slice 1 reuses the ``output`` role to mark the
    payload location), and the lowest ``n_modes`` natural frequencies + their
    payload-patch dominant axes are returned.

    IN-PLANE MODES ONLY — see the module docstring. The reported f1 is the lowest
    in-plane mode of the 2D plane-stress model; out-of-plane piston/rocking +
    normal-axis torsion are absent. This is the CONTINUUM-fidelity modal, distinct
    from the beam-skeleton ``modal.compute_first_modes``.

    Parameters
    ----------
    comp
        A builder Composition. Must carry ≥1 ``mount`` anchor (fixed BCs) and
        exactly one ``output`` anchor marking the payload location.
    payload_kg
        Payload (isolated mass) in kg, lumped at the output patch.
    process
        Manufacturing process for the realized geometry. Default ``"wire_edm"``.
    density_kg_m3
        Structural material density (kg/m³). Default 7850 (spring steel).
    mesh_size
        gmsh characteristic length (mm). Default ``_DEFAULT_MESH_SIZE`` (0.3 mm).
    n_modes
        Number of lowest modes to return. Default 6.
    material
        Optional ``PlaneStressMaterial`` (E, nu, out-of-plane depth). Default is
        the gen3 spring-steel default (E=200 GPa, nu=0.3, depth=3 mm).
    limits, enforce_limits
        See ``realized_fea._acquire_manufacturable_geometry``.

    Returns
    -------
    ModalVerdict
        ``ok=True`` with ``frequencies_hz`` + ``mode_dominant_axis`` on success;
        ``ok=False`` with a structured ``reason`` (and empty frequency tuple) on
        any closed failure (no payload anchor, unresolved patch, gmsh missing,
        unrealizable geometry, singular solve).
    """
    mat = material or _DEFAULT_MATERIAL
    if mesh_size is None:
        mesh_size = _DEFAULT_MESH_SIZE

    base_notes = (_FIDELITY_NOTE, _IN_PLANE_CAVEAT)

    def _fail(reason: str) -> ModalVerdict:
        return ModalVerdict(
            process=process,
            ok=False,
            reason=reason,
            payload_kg=payload_kg,
            notes=base_notes,
        )

    # --- payload anchor must exist BEFORE the expensive acquire/mesh -----------
    anchors = getattr(comp, "anchors", ()) or ()
    mount_anchors = [a for a in anchors if a.role == "mount"]
    payload_anchors = [a for a in anchors if a.role == "output"]
    if not mount_anchors or not payload_anchors:
        return _fail(REASON_NO_PAYLOAD_ANCHOR)
    payload_anchor = payload_anchors[0]

    # --- step 1: acquire the realized per-process slot-plate geometry --------
    # (acquisition / fail-closed slot-plate; NOT the authoritative gate_manufacturability)
    polygon, fail_reason = _acquire_manufacturable_geometry(comp, process, limits, enforce_limits)
    if fail_reason is not None or polygon is None:
        return _fail(fail_reason or REASON_GEOMETRY_FAILED)

    # --- step 2: mesh the realized solid (the ONE mesh) -----------------------
    try:
        points, triangles = _mesh_solid(polygon, mesh_size)
    except RuntimeError as exc:
        reason = str(exc) if str(exc) == REASON_GMSH_UNAVAILABLE else REASON_GEOMETRY_FAILED
        return _fail(reason)
    points = np.asarray(points, dtype=float)
    n_nodes = len(points)

    # --- step 3: resolve the mount + payload patches (fail closed) ------------
    mount_lists = [_resolve_patch(points, a.x_mm, a.y_mm) for a in mount_anchors]
    mount_idx = (
        np.unique(np.concatenate(mount_lists))
        if mount_lists
        else np.array([], dtype=int)
    )
    payload_idx = _resolve_patch(points, payload_anchor.x_mm, payload_anchor.y_mm)
    if len(mount_idx) < MIN_PATCH_NODES or len(payload_idx) < MIN_PATCH_NODES:
        return _fail(REASON_PATCH_UNRESOLVED)

    # --- K (CST plane stress, N/mm) -------------------------------------------
    K = _assemble_cst_sparse(points, triangles, mat.D, mat.thickness)

    # --- M (lumped translational, tonnes) -------------------------------------
    density_tonne_per_mm3 = density_kg_m3 * 1e-12
    node_mass = _assemble_lumped_mass(
        points,
        triangles,
        density_tonne_per_mm3=density_tonne_per_mm3,
        depth_mm=mat.thickness,
    )
    # Payload point mass (tonnes), split evenly over the resolved payload nodes.
    payload_tonne = payload_kg * 1e-3
    node_mass[payload_idx] += payload_tonne / len(payload_idx)

    # Global diagonal mass on translational DOFs: M = diag(repeat(node_mass, 2)).
    diag_M = np.repeat(node_mass, 2)

    # --- fix mount DOFs (Dirichlet) -> free-DOF submatrices -------------------
    n_dof = 2 * n_nodes
    fixed_dofs = np.concatenate(
        [2 * np.asarray(mount_idx, dtype=int), 2 * np.asarray(mount_idx, dtype=int) + 1]
    )
    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_dofs] = False
    free = np.nonzero(free_mask)[0]

    K_ff = K.tocsr()[free][:, free]
    diag_M_ff = diag_M[free]
    if np.any(diag_M_ff <= 0.0):
        # A massless free DOF makes the generalized eigenproblem singular in M.
        # (Should not happen on a well-meshed solid; fail closed if it does.)
        return _fail(REASON_GEOMETRY_FAILED)
    M_ff = scipy.sparse.diags(diag_M_ff, format="csr")

    # --- generalized eigensolve (lowest modes, sparse shift-invert) -----------
    k_solve = min(n_modes, M_ff.shape[0] - 2)
    if k_solve < 1:
        return _fail(REASON_GEOMETRY_FAILED)
    try:
        eigvals, eigvecs = scipy.sparse.linalg.eigsh(
            K_ff, k=k_solve, M=M_ff, sigma=0.0, which="LM"
        )
    except Exception:
        return _fail("eigensolve_failed")

    if not np.all(np.isfinite(eigvals)):
        return _fail("eigensolve_failed")

    order = np.argsort(eigvals)
    eigvals = eigvals[order]
    eigvecs = eigvecs[:, order]

    # fn = sqrt(|lambda|) / (2pi); rigid-body / numerical-zero modes filtered out.
    freqs = []
    axes = []
    payload_dofs_x = 2 * np.asarray(payload_idx, dtype=int)
    payload_dofs_y = payload_dofs_x + 1
    # Map full-DOF payload indices into the free-DOF subspace (all payload nodes
    # are free — payload is the moving stage, never a mount).
    full_to_free = -np.ones(n_dof, dtype=int)
    full_to_free[free] = np.arange(len(free))

    for col in range(eigvecs.shape[1]):
        lam = eigvals[col]
        if lam < _MIN_OMEGA2:
            continue
        fn = math.sqrt(abs(lam)) / (2.0 * math.pi)

        # Scatter mode shape back to full DOFs (0 at fixed) for the dominant-axis
        # readout at the payload patch.
        phi_free = eigvecs[:, col]
        free_x = full_to_free[payload_dofs_x]
        free_y = full_to_free[payload_dofs_y]
        ux = np.abs(phi_free[free_x[free_x >= 0]]).mean() if np.any(free_x >= 0) else 0.0
        uy = np.abs(phi_free[free_y[free_y >= 0]]).mean() if np.any(free_y >= 0) else 0.0
        axes.append("x" if ux >= uy else "y")
        freqs.append(fn)

    if not freqs:
        return _fail("no_structural_modes")

    notes = base_notes + (
        f"density={density_kg_m3} kg/m3 -> {density_tonne_per_mm3:.3e} tonne/mm3; "
        f"payload={payload_kg} kg ({payload_tonne:.3e} tonne) at output patch "
        f"({len(payload_idx)} nodes); mounts fixed ({len(mount_idx)} patch nodes); "
        f"mesh_size={mesh_size} mm; n_free_dof={len(free)}; "
        f"lumped-translational M (rotary inertia neglected); omega2_floor={_MIN_OMEGA2}.",
    )

    return ModalVerdict(
        process=process,
        ok=True,
        reason=None,
        payload_kg=payload_kg,
        frequencies_hz=tuple(freqs),
        mode_dominant_axis=tuple(axes),
        n_nodes=n_nodes,
        notes=notes,
    )
