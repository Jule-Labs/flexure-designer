"""Closed-form out-of-plane honesty check for builder compositions.

TIER: closed-form-proxy — NOT finite-element evidence.

The tool's FE solver is 2D in-plane (x–y plane).  Real blade flexures are
compliant out-of-plane (z-bending + torsion), which is a silent failure mode
when the 2D model alone is trusted.  This module gives a per-blade and
per-composition PROXY, explicitly labeled as closed-form, so the caller can
surface a warning rather than silently ignore z-compliance.

Physics implemented
-------------------

All formulas assume a single straight beam with rectangular cross-section
    length L mm, in-plane thickness t mm, out-of-plane thickness h mm.

(1) In-plane fixed-guided lateral stiffness
    The transverse direction is y (perpendicular to the blade axis, in-plane).
    For fixed-guided boundary conditions (both ends have zero rotation):
        k_ip = 12 * E * I_ip / L^3
    where
        I_ip = h * t^3 / 12   [in-plane second moment: bending about z-axis]
    E in MPa, L in mm, I in mm^4 → k in N/mm.

(2) Out-of-plane (z) fixed-guided stiffness
    The transverse direction is z (out of the x–y plane).
        k_op = 12 * E * I_op / L^3
    where
        I_op = t * h^3 / 12   [out-of-plane second moment: bending about y-axis]
    Ratio:
        k_op / k_ip = I_op / I_ip = (h/t)^2
    For typical spring-steel sheet (h >> t), this ratio is large → stiff OOP.
    Thin-sheet configurations (h ≈ t) may have ratios near 1 → vulnerable.

(3) Torsional stiffness about the blade long axis (x)
    The thin-strip limit overestimates J for finite aspect ratios.
    The implementation uses the Saint-Venant rectangular-section series,
    which applies at arbitrary aspect ratios.
        G = E / (2 * (1 + nu)),  nu = 0.3
        k_tor = G * J / L   [N·mm/rad]

Gravity-sag model
------------------
The composition-level report finds the SOFTEST single blade (minimum k_op
across all fixed_guided_blade instances) and estimates the z-displacement of
a payload under gravity as:

    gravity_sag_mm = payload_kg * 9.81 / min_k_op

Units: payload in kg, 9.81 in N/kg, min_k_op in N/mm → sag in mm.

This is a SINGLE-BLADE WEAKEST-LINK INDICATOR, NOT an assembled stiffness bound.
In the real structure, blades may act in parallel (assembled stiffness higher
than any single blade) or in series along the payload path (assembled stiffness
lower than the softest blade, making actual sag HIGHER than this estimate).
V1 reports the single-blade worst-case as a simple, tractable signal for screening.
A full 3D assembled stiffness estimate would require out-of-plane FE and is out
of scope for this proxy layer.  The caveat is mandatory in any design decision
based on this sag estimate.

Reference: Slocum, A. H., Precision Machine Design (1992), §5; Smith, S. T.,
Flexures (2000), §4.2.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from flexure_designer_gen3.builder.materials import MATERIALS, material_E_mpa
from flexure_designer_gen3.builder.user_materials import is_user_id

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_NU = 0.3  # Poisson's ratio (steel)
_WARN_RATIO_THRESHOLD = 10.0   # k_op/k_ip below this triggers a warning
_WARN_SAG_THRESHOLD_MM = 0.01  # gravity sag above this triggers a warning

# Material E values (MPa), derived live from the materials registry so this
# module can never drift out of sync with it (e.g. missing pla/petg).
_MATERIAL_E: dict[str, float] = {
    name: props.E_mpa for name, props in MATERIALS.items()
}
_DEFAULT_E_MPA = 200_000.0  # spring_steel fallback

_TIER = "closed-form-proxy"


def rectangular_torsion_constant(width_mm: float, depth_mm: float) -> float:
    """Return the rectangular Saint-Venant torsion constant in mm^4.

    Use 64 odd terms of the free-warping series. See the #30 study for
    an independent finite-difference check and the truncation bound.
    """
    width = float(width_mm)
    depth = float(depth_mm)
    if not math.isfinite(width) or width <= 0:
        raise ValueError(f"width_mm must be positive and finite; got {width}")
    if not math.isfinite(depth) or depth <= 0:
        raise ValueError(f"depth_mm must be positive and finite; got {depth}")

    long_side = max(width, depth)
    short_side = min(width, depth)
    series = sum(
        math.tanh(n * math.pi * long_side / (2.0 * short_side)) / n**5
        for n in range(1, 128, 2)
    )
    return (long_side * short_side**3 / 3.0) * (
        1.0 - 192.0 / math.pi**5 * short_side / long_side * series
    )


def torsion_bar_hinge(
    *,
    length_mm: float,
    width_mm: float,
    depth_mm: float,
    shear_modulus_mpa: float,
    torque_nmm: float,
) -> dict[str, float | str]:
    """Two identical collinear bars with fixed outer ends and a rigid central stage.

    Length is the free span of ONE bar. The signed couple acts on the stage
    about the bar axis. Assumes small rotations, uniform isotropic bars and
    free warping away from the attachments. No bending or end corrections.
    """
    for name, value in (("length_mm", length_mm), ("shear_modulus_mpa", shear_modulus_mpa)):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be positive and finite")
    if not math.isfinite(torque_nmm):
        raise ValueError("torque_nmm must be finite")
    section = rectangular_torsion_constant(width_mm, depth_mm)
    stiffness = 2 * shear_modulus_mpa * section / length_mm
    return {
        "tier": _TIER,
        "length_mm": length_mm,
        "width_mm": width_mm,
        "depth_mm": depth_mm,
        "shear_modulus_mpa": shear_modulus_mpa,
        "torque_nmm": torque_nmm,
        "bar_j_mm4": section,
        "hinge_stiffness_nmm_per_rad": stiffness,
        "stage_rotation_rad": torque_nmm / stiffness,
        "reaction_per_mount_nmm": -torque_nmm / 2,
    }


# ---------------------------------------------------------------------------
# Per-blade report
# ---------------------------------------------------------------------------

def blade_out_of_plane_report(params: dict[str, Any]) -> dict[str, float | str]:
    """Compute out-of-plane stiffness proxies for a single fixed-guided blade.

    Parameters
    ----------
    params : dict
        Must contain at minimum:
          length_mm              — blade length L [mm]
          thickness_mm           — in-plane thickness t [mm]
          out_of_plane_thickness_mm — sheet-stock thickness h [mm]
        Optional:
          material               — key in _MATERIAL_E; defaults to spring_steel
          E_mpa                  — overrides material lookup when present

    Returns
    -------
    dict with keys:
      tier                    — always "closed-form-proxy"
      k_ip_n_per_mm           — in-plane fixed-guided stiffness [N/mm]
      k_op_n_per_mm           — out-of-plane fixed-guided stiffness [N/mm]
      stiffness_ratio_op_over_ip — k_op / k_ip = (h/t)^2 [dimensionless]
      k_tor_nmm_per_rad       — torsional stiffness about blade axis [N·mm/rad]
      length_mm, thickness_mm, out_of_plane_thickness_mm, E_mpa — echo of inputs
    """
    L = float(params["length_mm"])
    t = float(params["thickness_mm"])
    h = float(params["out_of_plane_thickness_mm"])

    if "E_mpa" in params:
        E = float(params["E_mpa"])
    else:
        mat = params.get("material", "spring_steel")
        E = material_E_mpa(mat) if is_user_id(mat) else _MATERIAL_E.get(mat, _DEFAULT_E_MPA)

    if L <= 0:
        raise ValueError(f"length_mm must be > 0; got {L}")
    if t <= 0:
        raise ValueError(f"thickness_mm must be > 0; got {t}")
    if h <= 0:
        raise ValueError(f"out_of_plane_thickness_mm must be > 0; got {h}")

    # (1) In-plane stiffness
    I_ip = h * (t ** 3) / 12.0          # mm^4
    k_ip = 12.0 * E * I_ip / (L ** 3)   # N/mm

    # (2) Out-of-plane stiffness
    I_op = t * (h ** 3) / 12.0          # mm^4
    k_op = 12.0 * E * I_op / (L ** 3)   # N/mm

    # Ratio — analytically exact: (h/t)^2
    ratio = k_op / k_ip  # == (h/t)^2 for same L, E

    # (3) Torsional stiffness
    # Exact rectangular-section Saint-Venant series, truncated at odd n=127.
    J = rectangular_torsion_constant(t, h)  # mm^4
    G = E / (2.0 * (1.0 + _NU))        # MPa = N/mm^2
    k_tor = G * J / L                   # N·mm/rad

    return {
        "tier": _TIER,
        "length_mm": L,
        "thickness_mm": t,
        "out_of_plane_thickness_mm": h,
        "E_mpa": E,
        "k_ip_n_per_mm": k_ip,
        "k_op_n_per_mm": k_op,
        "stiffness_ratio_op_over_ip": ratio,
        "k_tor_nmm_per_rad": k_tor,
    }


# ---------------------------------------------------------------------------
# Composition-level report
# ---------------------------------------------------------------------------

@dataclass
class OutOfPlaneReport:
    """Out-of-plane proxy report for a builder Composition.

    TIER: closed-form-proxy — NOT finite-element evidence.

    Fields
    ------
    tier : str
        Always "closed-form-proxy".
    blade_reports : list[dict]
        Per-blade report dicts (from blade_out_of_plane_report), one entry
        per fixed_guided_blade ModuleInstance found in the composition.
    weakest_ratio : float
        Minimum stiffness_ratio_op_over_ip across all blades.
    min_k_op : float
        Minimum k_op_n_per_mm across all blades [N/mm].
    gravity_sag_mm : float
        Estimated z-displacement of payload under gravity through the SOFTEST
        single blade [mm].  Formula: payload_kg * 9.81 / min_k_op.
        Single-blade weakest-link indicator; see sag_caveat.
    payload_kg : float
        Payload mass used for sag estimate [kg].
    sag_caveat : str
        Mandatory disclaimer: this is a single-blade indicator, not an assembled
        bound. Series-loaded blade paths can sag more than this estimate.
    warn_low_ratio : bool
        True if weakest_ratio < 10.  Signals the structure may be
        unexpectedly compliant out-of-plane relative to in-plane.
    warn_high_sag : bool
        True if gravity_sag_mm > 0.01 mm.  Signals sub-10-µm z-stability
        may not be achievable for this payload without additional support.
    n_blades : int
        Number of fixed_guided_blade instances found in the composition.
    """

    tier: str = field(default=_TIER, init=False)
    blade_reports: list[dict] = field(default_factory=list)
    weakest_ratio: float = 0.0
    min_k_op: float = 0.0
    gravity_sag_mm: float = 0.0
    payload_kg: float = 0.5
    sag_caveat: str = (
        "single-blade weakest-link indicator, not an assembled stiffness bound; "
        "series-loaded blade paths can sag more than this estimate"
    )
    warn_low_ratio: bool = False
    warn_high_sag: bool = False
    n_blades: int = 0

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation.  Includes tier at the top level."""
        return {
            "tier": self.tier,
            "n_blades": self.n_blades,
            "payload_kg": self.payload_kg,
            "weakest_ratio": self.weakest_ratio,
            "min_k_op_n_per_mm": self.min_k_op,
            "gravity_sag_mm": self.gravity_sag_mm,
            "sag_caveat": self.sag_caveat,
            "warn_low_ratio": self.warn_low_ratio,
            "warn_high_sag": self.warn_high_sag,
            "blade_reports": self.blade_reports,
        }


def composition_out_of_plane_report(
    comp: Any,
    *,
    payload_kg: float = 0.5,
) -> OutOfPlaneReport:
    """Compute composition-level out-of-plane stiffness proxy.

    Iterates all ModuleInstance objects in *comp.modules* whose module_id is
    "fixed_guided_blade" and collects per-blade reports.  The composition-level
    weakest_ratio and gravity_sag_mm are derived from the softest single blade.

    Parameters
    ----------
    comp : Composition
        A builder Composition (from flexure_designer_gen3.builder.composition).
    payload_kg : float
        Payload mass for gravity-sag estimate [kg].  Default 0.5 kg.

    Returns
    -------
    OutOfPlaneReport
        Dataclass with per-blade list + aggregate metrics + warning flags.
        Call .to_dict() for a JSON-serializable representation.

    Notes
    -----
    - Only fixed_guided_blade instances are analysed; rigid_island, lever,
      notch_hinge, and connector modules are skipped (they contribute
      negligible flexural OOP compliance in a real flexure monolithic sheet).
    - The gravity-sag estimate uses the softest single blade as a single-blade
      weakest-link indicator (not an assembled stiffness bound). The real
      assembled OOP stiffness depends on whether blades are parallel (assembled
      stiffness higher) or in series along the payload path (assembled stiffness
      lower than the softest blade, making actual sag higher). A full 3D assembly
      analysis is required to determine the true path. V1 surfaces this caveat
      as a mandatory disclaimer (sag_caveat field) rather than treating it as
      a precise value.
    """
    blade_reports: list[dict] = []

    for inst in comp.modules:
        if inst.module_id != "fixed_guided_blade":
            continue
        # Merge instance parameters with required keys; fall back to
        # fixed_guided_blade defaults when a key is absent (matches defaults
        # used in the catalog entry).
        params: dict[str, Any] = {
            "length_mm": 30.0,
            "thickness_mm": 0.5,
            "out_of_plane_thickness_mm": 3.0,
            "material": "spring_steel",
        }
        params.update(inst.parameters)
        rpt = blade_out_of_plane_report(params)
        rpt["instance_id"] = inst.instance_id
        blade_reports.append(rpt)

    if not blade_reports:
        return OutOfPlaneReport(
            blade_reports=[],
            weakest_ratio=0.0,
            min_k_op=0.0,
            gravity_sag_mm=0.0,
            payload_kg=payload_kg,
            warn_low_ratio=False,
            warn_high_sag=False,
            n_blades=0,
        )

    weakest_ratio = min(r["stiffness_ratio_op_over_ip"] for r in blade_reports)
    min_k_op = min(r["k_op_n_per_mm"] for r in blade_reports)

    gravity_force_n = payload_kg * 9.81   # N
    gravity_sag_mm = gravity_force_n / min_k_op  # mm

    return OutOfPlaneReport(
        blade_reports=blade_reports,
        weakest_ratio=weakest_ratio,
        min_k_op=min_k_op,
        gravity_sag_mm=gravity_sag_mm,
        payload_kg=payload_kg,
        warn_low_ratio=weakest_ratio < _WARN_RATIO_THRESHOLD,
        warn_high_sag=gravity_sag_mm > _WARN_SAG_THRESHOLD_MM,
        n_blades=len(blade_reports),
    )
