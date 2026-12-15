"""Phase 0.2 — Per-element bending + axial stress proxy + corotational strain
energy sampling from a :class:`CorotationalResult`.

This module is the first building block for Track B's stress-class diagnostic.
It consumes already-computed corotational kinematics (via the private helpers
in ``nonlinear_corotational``) and returns a flat list of
:class:`ElementStressSample` records — one per element, in model order.

Design notes
------------
* ``body_name`` derivation follows the convention
  ``elem.name.split("__")[0]``.  Element names compiled by the Gen 3
  nonlinear compiler are of the form ``<body>__<rest>``, so the split
  reliably recovers the body.  When no ``"__"`` separator is present the
  function falls back to ``elem.family``; callers that have a richer name
  registry may post-process the list.
* ``segment_id`` equals ``element_id`` in this primitive implementation.
  The orchestration layer can parse ``__seg_i_of_n`` suffixes if sub-element
  refinement is used.
* ``c = sqrt(3 * I / A)`` is the half-thickness of a single rectangular
  blade section (follows from ``I/A = t²/12 ⟹ t/2 = sqrt(3 I/A)``).  For
  multi-blade sections both A and I scale linearly with ``n_blades``, so
  ``I/A`` — and therefore ``c`` — is independent of blade count and the
  same formula applies.
* All stresses are proxies in the sense that they are computed from the
  co-rotational local forces, not from a cross-section integration.  They
  are exact for pure bending and pure axial of a rectangular section.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

import numpy as np

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
)
from flexure_designer_gen3.nonlinear_corotational import (
    CorotationalResult,
    _element_corotational_state,
    _element_local_constitutive,
)


__all__ = [
    "ElementStressSample",
    "sample_element_stresses",
]


# ---------------------------------------------------------------------------
# Result record
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ElementStressSample:
    """Per-element stress proxy record at one trajectory step.

    Attributes
    ----------
    body_name
        Best-effort body identifier; ``elem.name.split("__")[0]`` or
        ``elem.family`` as fallback.
    element_id
        ``elem.name``.
    segment_id
        ``elem.name`` (equals ``element_id`` in this primitive; refined
        elements carry the sub-segment name here as ``<orig>__seg_i_of_n``).
    bending_stress_top_mpa
        ``max(|M_a|, |M_b|) * c / I_z``, top-fibre convention.  Positive
        when the extreme bending fibre is in tension on the top face.
    bending_stress_bottom_mpa
        ``-bending_stress_top_mpa`` (symmetric rectangular section).
    max_bending_stress_proxy_mpa
        ``max(|bending_stress_top_mpa|, |bending_stress_bottom_mpa|)``.
    fiber_extreme_at_peak
        ``"top"`` when ``bending_stress_top_mpa >= 0``; ``"bottom"``
        otherwise.
    axial_stress_proxy_mpa
        ``|N| / A``, always non-negative.
    strain_energy_nmm
        ``0.5 * d_l @ C_l @ d_l``, per-element corotational strain energy
        in N·mm.
    volume_mm3
        ``area_mm2 * length_mm`` (mm³).
    centroid_xy_deformed_mm
        Mid-chord centroid in the *deformed* configuration as
        ``(cx, cy)`` in mm.
    """

    body_name: str
    element_id: str
    segment_id: str
    bending_stress_top_mpa: float
    bending_stress_bottom_mpa: float
    max_bending_stress_proxy_mpa: float
    fiber_extreme_at_peak: str
    axial_stress_proxy_mpa: float
    strain_energy_nmm: float
    volume_mm3: float
    centroid_xy_deformed_mm: tuple[float, float]


# ---------------------------------------------------------------------------
# Sampling function
# ---------------------------------------------------------------------------


def sample_element_stresses(
    model: NonlinearModel,
    cr: CorotationalResult,
    step_index: int,
) -> list[ElementStressSample]:
    """Compute per-element bending + axial stress proxies + corotational
    strain energy from a :class:`CorotationalResult` at a given trajectory
    step.

    Parameters
    ----------
    model:
        The compiled :class:`NonlinearModel` whose element list defines the
        output order.
    cr:
        A :class:`CorotationalResult` produced by ``solve_corotational`` (or
        a synthetic equivalent built for testing).
    step_index:
        Index into ``cr.trajectory``; ``0`` is the all-zero initial state,
        ``len(cr.trajectory) - 1`` is the final converged state.

    Returns
    -------
    list[ElementStressSample]
        One record per **non-synthetic** element, in the same order as
        ``model.elements``.  Elements with ``family == "rigid_stub"`` are
        skipped (see the M1.5 filter comment in the loop body), so for
        ``physical_blade_spacing=True`` models the returned list is
        shorter than ``model.elements``.  Each record carries
        ``element_id`` for unambiguous identification; consumers should
        key on ``element_id`` rather than relying on positional alignment
        with ``model.elements``.
    """
    u = cr.trajectory[step_index]

    # Build node lookup once for O(1) access per element.
    nodes_by_name = {n.name: n for n in model.nodes}

    samples: list[ElementStressSample] = []

    for elem in model.elements:
        # ---- skip synthetic rigid stubs (M1 reviewer P1, 2026-05-12) -------
        # The physical_blade_spacing flag emits `family="rigid_stub"` beams
        # (A=I=1e6) to keep offset blade endpoints kinematically rigid with
        # their parent body. Including them in stress aggregation would
        # contribute ~2M mm³ of synthetic volume per stub and dominate
        # volume-weighted p99 + vol_frac_above_* metrics (real blade
        # volume ~200 mm³). They are non-physical and excluded here so
        # downstream M2/M3 stress audits report honest blade-only numbers.
        if elem.family == "rigid_stub":
            continue

        # ---- node positions ------------------------------------------------
        node_a = nodes_by_name[elem.node_a]
        node_b = nodes_by_name[elem.node_b]
        x_a, y_a = node_a.x_mm, node_a.y_mm
        x_b, y_b = node_b.x_mm, node_b.y_mm

        # ---- DOF indices ---------------------------------------------------
        ia, ja, ka = cr.dof_map[elem.node_a]
        ib, jb, kb = cr.dof_map[elem.node_b]
        u_elem = np.array([u[ia], u[ja], u[ka], u[ib], u[jb], u[kb]])

        # ---- corotational kinematics ----------------------------------------
        state = _element_corotational_state(elem, x_a, y_a, x_b, y_b, u_elem)

        # ---- local constitutive matrix -------------------------------------
        C_l, _ = _element_local_constitutive(elem, state.L_0)

        # ---- local deformation vector + internal forces --------------------
        d_l = np.array([state.u_bar, state.theta_a_bar, state.theta_b_bar])
        f_l = C_l @ d_l
        # f_l[0] = N (axial, N)
        # f_l[1] = M_a (moment at node a, N·mm)
        # f_l[2] = M_b (moment at node b, N·mm)

        # ---- half-thickness (valid for single- and multi-blade rectangular) -
        # I/A = t²/12  →  c = t/2 = sqrt(3·I/A)
        c = math.sqrt(3.0 * elem.inertia_mm4 / elem.area_mm2)

        # ---- bending stress proxies ----------------------------------------
        M_peak = max(abs(f_l[1]), abs(f_l[2]))
        bending_stress_top_mpa = M_peak * c / elem.inertia_mm4
        bending_stress_bottom_mpa = -bending_stress_top_mpa
        max_bending_stress_proxy_mpa = abs(bending_stress_top_mpa)
        fiber_extreme_at_peak = (
            "top" if bending_stress_top_mpa >= 0.0 else "bottom"
        )

        # ---- axial stress proxy --------------------------------------------
        axial_stress_proxy_mpa = abs(f_l[0]) / elem.area_mm2

        # ---- strain energy -------------------------------------------------
        strain_energy_nmm = float(0.5 * d_l @ C_l @ d_l)

        # ---- volume --------------------------------------------------------
        volume_mm3 = elem.area_mm2 * elem.length_mm

        # ---- deformed centroid ---------------------------------------------
        cx = 0.5 * ((x_a + float(u[ia])) + (x_b + float(u[ib])))
        cy = 0.5 * ((y_a + float(u[ja])) + (y_b + float(u[jb])))

        # ---- body_name derivation ------------------------------------------
        if "__" in elem.name:
            body_name = elem.name.split("__")[0]
        else:
            body_name = elem.family

        samples.append(
            ElementStressSample(
                body_name=body_name,
                element_id=elem.name,
                segment_id=elem.name,
                bending_stress_top_mpa=float(bending_stress_top_mpa),
                bending_stress_bottom_mpa=float(bending_stress_bottom_mpa),
                max_bending_stress_proxy_mpa=float(max_bending_stress_proxy_mpa),
                fiber_extreme_at_peak=fiber_extreme_at_peak,
                axial_stress_proxy_mpa=float(axial_stress_proxy_mpa),
                strain_energy_nmm=strain_energy_nmm,
                volume_mm3=float(volume_mm3),
                centroid_xy_deformed_mm=(float(cx), float(cy)),
            )
        )

    return samples
