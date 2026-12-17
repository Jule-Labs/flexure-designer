"""Beam Constraint Model (BCM) — closed-form mid-fidelity beam analysis.

Reference: Awtar, Slocum, Sevincer 2007 — "Characteristics of Beam-Based
Flexure Modules", J. Mech. Des. The linear (small-p) compliance matrix
captures axial-bending coupling that PRBM doesn't model.

v1.6 implements the linear (small-p) compliance matrix only. Higher-order
axial-load corrections (load stiffening / softening terms) are deferred to
v1.7.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class BcmBeam:
    """A single fixed-guided beam under combined F (transverse), P (axial), M (tip moment).

    All dimensions in mm; forces in N; stiffness EI in N·mm², EA in N.

    ``EA_n`` is the axial stiffness E·A. When it is omitted the beam is
    treated as axially rigid (inextensible) and the axial entry is zero.
    """

    length_mm: float
    EI_n_mm2: float
    EA_n: float | None = None

    def normalized_compliance_matrix(self) -> np.ndarray:
        """3×3 normalized compliance matrix C (linear, small-p).

        Maps normalised loads [f, p, m] to normalised displacements [uy, ux, theta]:

            f = F·L²/EI   (transverse force)
            p = P·L²/EI   (axial force)
            m = M·L/EI    (tip moment)

            uy = ΔY/L     (transverse tip displacement)
            ux = ΔX/L     (axial tip displacement — shortening)
            θ             (tip rotation, rad)

        The axial entry is the elastic stretch of a bar, L/(E·A), in the
        normalisation above: EI/(EA·L²). For a rectangular section of
        thickness T this is (T/L)²/12.

        Returns
        -------
        np.ndarray, shape (3, 3)
        """
        L = self.length_mm
        if self.EA_n is None:
            axial = 0.0
        else:
            axial = self.EI_n_mm2 / (self.EA_n * L * L)
        return np.array([
            [1.0 / 3.0,  0.0,   1.0 / 2.0],
            [0.0,        axial, 0.0      ],
            [1.0 / 2.0,  0.0,   1.0      ],
        ])

    def physical_compliance_matrix(self) -> np.ndarray:
        """3×3 compliance matrix in physical units.

        Maps [F, P, M] (N, N, N·mm) → [Δy, Δx, θ] (mm, mm, rad).

        De-normalisation scaling:
          row 0 (Δy = uy_norm · L):     out-scale = L
          row 1 (Δx = ux_norm · L):     out-scale = L
          row 2 (θ — already radians):  out-scale = 1

          col 0 (F → f = F·L²/EI):   in-scale = L²/EI
          col 1 (P → p = P·L²/EI):   in-scale = L²/EI
          col 2 (M → m = M·L/EI):    in-scale = L/EI

        C_phys[i,j] = Cn[i,j] * out_scales[i] * in_scales[j]
        """
        L = self.length_mm
        EI = self.EI_n_mm2
        Cn = self.normalized_compliance_matrix()

        out_scales = np.array([L, L, 1.0])
        in_scales = np.array([L * L / EI, L * L / EI, L / EI])

        return Cn * out_scales[:, None] * in_scales[None, :]

    def fixed_guided_compliance(self) -> float:
        """Tip Y-compliance (mm/N) for fixed-guided (both-ends-clamped) BC.

        For a fixed-guided beam the tip rotation is constrained to zero.
        Condensing the 3×3 cantilever matrix to the 2-DOF (F, P) subspace
        with θ = 0 reduces the transverse compliance to L³/(12·EI), which
        matches the Euler-Bernoulli analytical result exactly.

        Returns
        -------
        float : ΔY/F  (mm/N)
        """
        L = self.length_mm
        EI = self.EI_n_mm2
        return L ** 3 / (12.0 * EI)


def bcm_fixed_guided_compliance(length_mm: float, EI_n_mm2: float) -> float:
    """Convenience wrapper: tip Y-compliance under unit transverse force, fixed-guided BC.

    Matches the analytical formula L³/(12·E·I) exactly (closed-form derivation,
    no numerical solver required).

    Parameters
    ----------
    length_mm : float
        Beam length (mm).
    EI_n_mm2 : float
        Bending stiffness E·I (N·mm²).

    Returns
    -------
    float : compliance ΔY/F in mm/N.
    """
    return BcmBeam(length_mm=length_mm, EI_n_mm2=EI_n_mm2).fixed_guided_compliance()
