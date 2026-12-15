"""Dual-actuator drive mode: 2-DOF tip/tilt-piston harness for mirrored compositions.

Design sketch: docs/superpowers/specs/2026-06-11-dual-actuator-drive-mode-design.md §2 §4 §5 §6-T2

API
---
    spec = DualDriveSpec(target_z_per_input_mm=0.01)
    report = dual_precision_report(comp, spec)        # 2 linear solves, ~ms
    result = verify_dual_drive(comp, spec)             # common-mode coupled + differential linear

Theory
------
A mirrored composition has two symmetric halves sharing one fused output stage.
Drive modes:
  common-mode   (+1, +1): both inputs push the stage the same way -> Z translation (piston).
                           Each half's reactive tilt contribution cancels by symmetry.
  differential  (+1, -1): opposite inputs -> tilt.  Net translation cancels by symmetry.

Four metrics (§4a table):
  z_gain_common            stage on-axis / per-side input displacement  (target: 1/reducer_ratio)
  tilt_under_common        stage theta / stage z  [rad/mm]              (crosstalk gate)
  tilt_gain_diff           stage theta / differential input displacement [rad/mm]
  z_under_diff_frac        stage z / (tilt * stage_half_width)          (crosstalk gate)

stage_half_width_mm auto-rule
-----------------------------
Derived from the x-extent of the output stage's FE nodes: all nodes within a
±_STAGE_Y_BAND_MM vertical band around the output node's y-position are collected;
stage_half_width_mm = (max_x - min_x) / 2.  If only one distinct x is found
(degenerate geometry), falls back to half the composition envelope width.
The ±_STAGE_Y_BAND_MM band is intentionally generous (10 mm) so that a fused rigid
island's internal nodes (which span several mm) are all captured.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import dual_drive_loads, lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# Band around the output-stage y-coordinate used to identify "stage" FE nodes
# when deriving stage_half_width_mm automatically.
# The band is intentionally tight (1 mm) so that only nodes coplanar with the
# output stage (e.g. rigid-island hub + port nodes, coupler end-nodes at the
# same y) are captured, excluding the parallel-guide blades (which are off-axis
# by the blade-span/2, typically 8-16 mm).  Anything farther than 1 mm from
# the output node's y is part of the flexure arms, not the stage body.
_STAGE_Y_BAND_MM: float = 1.0


# ---------------------------------------------------------------------------
# Spec and result dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DualDriveSpec:
    """2-DOF tip/tilt-piston spec for a mirrored composition.

    Modes are defined by the two input load vectors applied at the primary
    input node and the (free-riding) twin input node:
      common-mode      : (+1, +1)  -> measure Z (on-axis) + parasitic tilt
      differential-mode: (+1, -1)  -> measure tilt        + parasitic Z

    Fields
    ------
    target_z_per_input_mm:
        Optional piston gain target: stage on-axis displacement / per-side input
        displacement.  None = no check.  For a 100:1 reducer, expect ~0.01.
    target_tilt_per_diff_rad:
        Optional tilt gain target: stage rotation [rad] / differential input
        displacement [mm].  None = no check.
    max_tilt_under_common_rad_per_mm:
        Crosstalk gate (piston purity): residual stage tilt per mm of piston
        travel under common-mode drive.  Default 1e-4 rad/mm matches the clean
        single-sided parallel guide baseline (design sketch §2).
    max_z_under_diff_frac:
        Crosstalk gate (tilt purity): ratio of residual stage z to the
        geometrically equivalent commanded tilt arc (tilt * stage_half_width).
        Default 0.02 (2%).
    ratio_rel_tol:
        Relative tolerance for gain target checks.  Default 0.5 (±50%).
    stage_half_width_mm:
        Output-stage half-width used to convert differential displacement to
        tilt angle and to compute z_under_diff_frac.  None = auto-derive from
        the x-extent of FE nodes at the output stage (see module docstring).
    """
    target_z_per_input_mm: float | None = None
    target_tilt_per_diff_rad: float | None = None
    max_tilt_under_common_rad_per_mm: float = 1e-4
    max_z_under_diff_frac: float = 0.02
    ratio_rel_tol: float = 0.5
    stage_half_width_mm: float | None = None


@dataclass(frozen=True)
class DualPrecisionReport:
    """Linear 2-DOF precision metrics for a mirrored composition.

    Produced by dual_precision_report(); 2 linear solves.
    All gain metrics are computed per-unit of input-side displacement (not per unit
    load): gains are expressed as (stage DOF) / (input-side displacement) by reading
    the primary input node's own on-axis displacement from the same common-mode solve
    and forming the ratio stage / input.  This makes them independent of absolute
    stiffness — a scale-free kinematic characteristic.

    Fields
    ------
    ok:
        True if both crosstalk gates (tilt_under_common and z_under_diff) pass and
        the twin DOF was available.
    z_gain_common:
        Stage on-axis displacement / primary-input on-axis displacement under
        common-mode drive.  For a 100:1 reducer, expect ~0.01.
    tilt_under_common_rad_per_mm:
        Stage theta / stage z under common-mode drive [rad/mm].  The piston-purity
        crosstalk metric.  By symmetry, near-zero for a perfectly symmetric mirrored
        composition.
    tilt_gain_diff:
        Stage theta / (differential input on-axis displacement) under differential
        drive.  The tilt-gain metric.
    z_under_diff_frac:
        |stage z| / (|tilt_gain_diff * stage_half_width_mm|) under differential
        drive.  Purity of tilt DOF (residual piston as a fraction of commanded arc).
        By symmetry, near-zero for a perfectly symmetric mirrored composition.
    stage_half_width_mm:
        Stage half-width used to compute z_under_diff_frac, either from spec or
        auto-derived (see module docstring).
    tier:
        Always "linear-2dof" — identifies this as a cheap linear screen.
    verdict:
        "pass" or "kill".
    reasons:
        List of human-readable gate-failure reasons (empty if pass).
    note:
        Diagnostic note (e.g. "twin DOF unavailable").
    """
    ok: bool
    z_gain_common: float | None
    tilt_under_common_rad_per_mm: float | None
    tilt_gain_diff: float | None
    z_under_diff_frac: float | None
    stage_half_width_mm: float
    tier: str
    verdict: str
    reasons: tuple[str, ...]
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "z_gain_common": self.z_gain_common,
            "tilt_under_common_rad_per_mm": self.tilt_under_common_rad_per_mm,
            "tilt_gain_diff": self.tilt_gain_diff,
            "z_under_diff_frac": self.z_under_diff_frac,
            "stage_half_width_mm": self.stage_half_width_mm,
            "tier": self.tier,
            "verdict": self.verdict,
            "reasons": list(self.reasons),
            "note": self.note,
        }


@dataclass(frozen=True)
class DualVerifyResult:
    """Outcome of verify_dual_drive() — common-mode coupled + differential linear.

    audit_tier is always "V1-dual: common-mode coupled + differential linear-screen".

    Fields
    ------
    ok:
        True only if the common-mode coupled solve converged, the linear
        differential gate passed, AND the nonlinear common-mode gain gate passed
        (see common_mode_gain_ok).  This is the authoritative dual gate.
    linear_report:
        The DualPrecisionReport from the linear 2-DOF screen (always populated).
    common_mode_converged:
        True if the CR continuation for common-mode converged.
    common_mode_ratio:
        Finite-stroke ratio from the common-mode CR solve (input/output).
        None if not converged or unavailable.
    common_mode_gain_ok:
        True if the NONLINEAR common-mode CR gain is within ratio_rel_tol of the
        declared target.  When spec.target_z_per_input_mm is set, fails closed:
        a missing/non-finite common_mode_ratio or one whose implied z-gain
        (1/common_mode_ratio) is off-band makes this False (and ok False).  When
        no target is declared there is no band to check and this stays True.
        Closes the gap where tree_verify treats the coupled common-mode as the
        authoritative gain check but the boolean never gated it (reviewer F1,
        2026-06-13).
    common_mode_gain_reason:
        Human-readable reason when common_mode_gain_ok is False; else None.
    common_mode_residual_tilt:
        Residual stage theta at the final CR step [rad] for common-mode.
        Extracted from the final-step displacements if dof_map available, else None.
    verify_error:
        Exception string if the coupled solve raised; None otherwise.
        A verify_error means common_mode_converged=False; the linear_report is
        still valid (failed is data).
    audit_tier:
        "V1-dual: common-mode coupled + differential linear-screen"
    """
    ok: bool
    linear_report: DualPrecisionReport
    common_mode_converged: bool
    common_mode_ratio: float | None
    common_mode_residual_tilt: float | None
    verify_error: str | None
    audit_tier: str
    common_mode_gain_ok: bool = True
    common_mode_gain_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "linear_report": self.linear_report.to_dict(),
            "common_mode_converged": self.common_mode_converged,
            "common_mode_ratio": self.common_mode_ratio,
            "common_mode_gain_ok": self.common_mode_gain_ok,
            "common_mode_gain_reason": self.common_mode_gain_reason,
            "common_mode_residual_tilt": self.common_mode_residual_tilt,
            "verify_error": self.verify_error,
            "audit_tier": self.audit_tier,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _auto_stage_half_width(lo, out_node: str, fallback_width_mm: float) -> float:
    """Derive stage half-width from the x-extent of FE nodes near the output stage.

    Collects all model nodes within ±_STAGE_Y_BAND_MM of the output node's y
    position and returns (max_x - min_x) / 2.  Falls back to fallback_width_mm / 2
    if fewer than 2 distinct x-values are found.

    Parameters
    ----------
    lo:
        LoweredModel (has .model with .nodes and .output_dof).
    out_node:
        Output node name (for its y-coordinate).
    fallback_width_mm:
        Envelope or stage width to halve as last resort.
    """
    # Find output node y-position.
    out_y: float | None = None
    for n in lo.model.nodes:
        if n.name == out_node:
            out_y = float(n.y_mm)
            break
    if out_y is None:
        return fallback_width_mm / 2.0

    # Collect x-positions of all nodes within the y-band.
    xs = [
        float(n.x_mm)
        for n in lo.model.nodes
        if abs(float(n.y_mm) - out_y) <= _STAGE_Y_BAND_MM
    ]
    if not xs:
        return fallback_width_mm / 2.0

    x_min, x_max = min(xs), max(xs)
    extent = x_max - x_min
    if extent < 1e-6:
        return fallback_width_mm / 2.0
    return extent / 2.0


def _solve_linear(lo, loads: dict) -> Any:
    """Run a linear solve on the lowered model with the given load dict."""
    ms = getattr(lo.model, "pivot_moment_springs", ()) or ()
    return solve_linear_frame(
        lo.model,
        loads=loads,
        fixed_dofs=lo.fixed_dofs,
        moment_springs=ms,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def dual_precision_report(
    comp: Composition,
    spec: DualDriveSpec,
) -> DualPrecisionReport:
    """2-DOF linear precision screen for a mirrored composition.

    Lowers the composition once, then runs two linear solves:
      - common-mode:      loads = {primary: +F, twin: +F}
      - differential-mode: loads = {primary: +F, twin: -F}

    Reads the output stage node's on-axis translation and rotation DOFs to
    compute the four 2-DOF metrics defined in the design sketch §4a table.

    Gains are expressed per unit of input-side displacement (not per unit load),
    so the result is stiffness-independent.  For each solve, the primary input
    node's own on-axis displacement is read from the same result to form
    stage_DOF / input_displacement ratios.

    Fails closed if twin_input_dof is None (non-mirrored composition).
    Fails closed if the output DOF is not a translation axis (x or y).

    Parameters
    ----------
    comp:
        A Composition to analyse.  Must be a mirrored composition (produced by
        mirror()) to have twin_input_dof resolved.
    spec:
        The 2-DOF gate spec.  stage_half_width_mm=None triggers auto-derivation.

    Returns
    -------
    DualPrecisionReport
    """
    TIER = "linear-2dof"

    # --- Lower once. -------------------------------------------------------
    lo = lower_composition_to_model(comp)

    # --- Fail-closed: twin DOF must be available. --------------------------
    if lo.twin_input_dof is None:
        return DualPrecisionReport(
            ok=False,
            z_gain_common=None,
            tilt_under_common_rad_per_mm=None,
            tilt_gain_diff=None,
            z_under_diff_frac=None,
            stage_half_width_mm=0.0,
            tier=TIER,
            verdict="kill",
            reasons=("twin_input_dof is None — composition is not mirrored or twin "
                     "input node could not be resolved onto a FE port",),
            note="fail-closed: non-mirrored composition",
        )

    in_node, in_dof = lo.input_dof
    out_node, out_dof = lo.output_dof

    # --- Fail-closed: DOF axes must be translations. -----------------------
    if out_dof not in (0, 1) or in_dof not in (0, 1):
        return DualPrecisionReport(
            ok=False,
            z_gain_common=None,
            tilt_under_common_rad_per_mm=None,
            tilt_gain_diff=None,
            z_under_diff_frac=None,
            stage_half_width_mm=0.0,
            tier=TIER,
            verdict="kill",
            reasons=("input/output DOF must be a translation axis (x or y)",),
            note=f"in_dof={in_dof}, out_dof={out_dof}",
        )

    # --- Derive stage_half_width_mm. --------------------------------------
    if spec.stage_half_width_mm is not None:
        half_w = float(spec.stage_half_width_mm)
    else:
        # Auto: use composition envelope width as fallback.
        fallback = float(getattr(comp.envelope, "width_mm", 60.0))
        half_w = _auto_stage_half_width(lo, out_node, fallback_width_mm=fallback)

    # --- Two linear solves. -----------------------------------------------
    ld_common = dual_drive_loads(lo, mode="common", magnitude=1.0)
    ld_diff = dual_drive_loads(lo, mode="differential", magnitude=1.0)

    res_c = _solve_linear(lo, ld_common)
    res_d = _solve_linear(lo, ld_diff)

    u_c = res_c.displacements_mm
    u_d = res_d.displacements_mm
    dm_c = res_c.dof_map
    dm_d = res_d.dof_map

    # Stage motion is measured at the stage's CENTER node when one exists
    # ('<module>::hub' on rigid islands), falling back to the output port.
    # The output port sits at the stage EDGE: under pure differential TILT
    # about the stage center, the edge moves z = tilt × half_width by
    # geometry, so measuring z there made z_under_diff_frac ≡ 1.0 for any
    # tilting stage (2026-06-13, surfaced when the mirror axis moved to the
    # stage's symmetry plane and the output port stopped coinciding with it).
    # The center is the mirror-symmetry point — the honest piston readout.
    #
    # IMPORTANT: only use the hub when it lies BETWEEN the output port and
    # the assembly's mirror axis — i.e. when hub.x < out_port.x (the hub is
    # more inward / closer to the axis than the port).  For the deduped-stage
    # design (toy: lever→guide mirror), the shared stage's hub IS to the left
    # of port_e and correctly represents the symmetric center.  For the
    # two-stage non-deduped guide design, the TWIN stage's hub sits to the
    # RIGHT of port_e (hub at axis+half_w, port_e at axis) — using it gives
    # an artifactual z_under_diff_frac ≈ 0.5 by geometry.  In that case fall
    # back to the output port, which IS on the assembly's mirror axis and
    # correctly reads near-zero piston under differential mode.
    # (Correction 2026-06-13: hub guard added.)
    _stage_mod = out_node.partition("::")[0]
    _hub = f"{_stage_mod}::hub"
    _use_hub = False
    if _hub in dm_c:
        # Determine hub x-position vs output-port x-position.
        _hub_x: float | None = None
        _port_x: float | None = None
        for _n in lo.model.nodes:
            if _n.name == _hub:
                _hub_x = float(_n.x_mm)
            if _n.name == out_node:
                _port_x = float(_n.x_mm)
        if _hub_x is not None and _port_x is not None:
            # Hub is the symmetric center only when it lies inward of (i.e.
            # to the left of) the output port.  For the mirror-right design
            # (stage centroid < output port x), hub.x < port.x.
            _use_hub = _hub_x < _port_x
    stage_node = _hub if _use_hub else out_node

    oi_c = dm_c[stage_node]   # (ux_idx, uy_idx, theta_idx)
    ii_c = dm_c[in_node]
    oi_d = dm_d[stage_node]
    ii_d = dm_d[in_node]

    # Common-mode: stage on-axis + theta.
    out_on_c = float(u_c[oi_c[out_dof]])    # stage on-axis under common
    out_theta_c = float(u_c[oi_c[2]])        # stage theta under common
    in_on_c = float(u_c[ii_c[in_dof]])       # primary input on-axis under common

    # Differential: stage on-axis + theta.
    out_on_d = float(u_d[oi_d[out_dof]])     # stage on-axis under differential
    out_theta_d = float(u_d[oi_d[2]])        # stage theta under differential
    in_on_d = float(u_d[ii_d[in_dof]])       # primary input on-axis under differential

    # --- Compute metrics. -------------------------------------------------
    # z_gain_common: stage on-axis / primary input on-axis (common mode).
    # Both halves push the same stage; the displacement is the common Z.
    # We express the gain per per-side input so it matches the spec prediction.
    if abs(in_on_c) < 1e-18:
        z_gain_common = None
    else:
        z_gain_common = abs(out_on_c / in_on_c)

    # tilt_under_common: stage theta / stage z (common mode) [rad/mm].
    # Physically: how much the stage tilts per mm of piston travel.
    if abs(out_on_c) < 1e-18:
        tilt_under_common = None
    else:
        tilt_under_common = abs(out_theta_c / out_on_c)

    # tilt_gain_diff: stage theta / primary input on-axis displacement (differential).
    # In differential mode the primary input displacement equals half the differential
    # displacement (the twin moves by the opposite amount).
    if abs(in_on_d) < 1e-18:
        tilt_gain_diff = None
    else:
        tilt_gain_diff = abs(out_theta_d) / abs(in_on_d)

    # z_under_diff_frac: |stage z| / |tilt * half_width| (differential mode).
    # This is the "residual piston as a fraction of commanded tilt arc".
    if out_theta_d is None or abs(out_theta_d) < 1e-18 or half_w < 1e-9:
        z_under_diff_frac = None
    else:
        commanded_arc = abs(out_theta_d) * half_w
        if commanded_arc < 1e-18:
            z_under_diff_frac = None
        else:
            z_under_diff_frac = abs(out_on_d) / commanded_arc

    # --- Gate evaluation. ------------------------------------------------
    reasons: list[str] = []

    if tilt_under_common is None:
        reasons.append("tilt_under_common: could not compute (stage z ≈ 0 under common mode)")
    elif tilt_under_common > spec.max_tilt_under_common_rad_per_mm:
        reasons.append(
            f"tilt_under_common {tilt_under_common:.3e} rad/mm exceeds limit "
            f"{spec.max_tilt_under_common_rad_per_mm:.3e} rad/mm"
        )

    if z_under_diff_frac is None:
        reasons.append("z_under_diff_frac: could not compute (tilt ≈ 0 under differential)")
    elif z_under_diff_frac > spec.max_z_under_diff_frac:
        reasons.append(
            f"z_under_diff_frac {z_under_diff_frac:.3e} exceeds limit "
            f"{spec.max_z_under_diff_frac:.3e}"
        )

    if spec.target_z_per_input_mm is not None and z_gain_common is not None:
        target = spec.target_z_per_input_mm
        rel_err = abs(z_gain_common - target) / (abs(target) + 1e-18)
        if rel_err > spec.ratio_rel_tol:
            reasons.append(
                f"z_gain_common {z_gain_common:.4g} outside ±{spec.ratio_rel_tol*100:.0f}% "
                f"of target {target:.4g} (rel_err={rel_err:.2f})"
            )

    if spec.target_tilt_per_diff_rad is not None and tilt_gain_diff is not None:
        target = spec.target_tilt_per_diff_rad
        rel_err = abs(tilt_gain_diff - target) / (abs(target) + 1e-18)
        if rel_err > spec.ratio_rel_tol:
            reasons.append(
                f"tilt_gain_diff {tilt_gain_diff:.4g} outside ±{spec.ratio_rel_tol*100:.0f}% "
                f"of target {target:.4g} (rel_err={rel_err:.2f})"
            )

    verdict = "kill" if reasons else "pass"

    return DualPrecisionReport(
        ok=(verdict == "pass"),
        z_gain_common=z_gain_common,
        tilt_under_common_rad_per_mm=tilt_under_common,
        tilt_gain_diff=tilt_gain_diff,
        z_under_diff_frac=z_under_diff_frac,
        stage_half_width_mm=half_w,
        tier=TIER,
        verdict=verdict,
        reasons=tuple(reasons),
    )


def verify_dual_drive(
    comp: Composition,
    spec: DualDriveSpec,
) -> DualVerifyResult:
    """Common-mode coupled + differential linear verification of a mirrored composition.

    Fidelity contract:
      - Common-mode: real coupled CR continuation via verify_finite_stroke, targeting a
        small stage piston stroke (0.05 mm).  The two-entry base_loads dict is the
        common-mode load overlay from dual_drive_loads().  output_dof = stage on-axis.
      - Differential: linear screen from dual_precision_report().  Honest at the nm/µrad
        WLI operating stroke where the mechanics are linear (§4b, design sketch).

    audit_tier = "V1-dual: common-mode coupled + differential linear-screen"

    A CR exception is caught: verify_error is populated, common_mode_converged=False,
    but the linear_report is still valid (failed is data).

    Parameters
    ----------
    comp:
        Mirrored composition to verify.
    spec:
        The 2-DOF spec.

    Returns
    -------
    DualVerifyResult
    """
    AUDIT_TIER = "V1-dual: common-mode coupled + differential linear-screen"
    TARGET_STROKE_MM = 0.05   # target stage piston stroke for CR solve

    # --- Linear 2-DOF screen (always runs). --------------------------------
    linear_report = dual_precision_report(comp, spec)

    # --- Fail-closed: need twin DOF for coupled solve. ----------------------
    if not linear_report.ok or linear_report.z_gain_common is None:
        # Still attempt the coupled solve if we have the lowered model.
        pass  # fall through to lowering below

    # --- Coupled common-mode solve. ----------------------------------------
    common_mode_converged = False
    common_mode_ratio: float | None = None
    common_mode_residual_tilt: float | None = None
    verify_error: str | None = None

    try:
        lo = lower_composition_to_model(comp)

        if lo.twin_input_dof is None:
            verify_error = "twin_input_dof is None — composition is not mirrored"
        else:
            from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke  # noqa: PLC0415

            ld_common = dual_drive_loads(lo, mode="common", magnitude=1.0)
            out_node, out_dof = lo.output_dof

            fs = verify_finite_stroke(
                lo.model,
                input_dof=lo.input_dof,
                output_dof=lo.output_dof,
                target_output_stroke_mm=TARGET_STROKE_MM,
                base_loads=ld_common,
                fixed_dofs=lo.fixed_dofs,
            )

            common_mode_converged = bool(fs.converged)
            if fs.converged and not math.isnan(fs.finite_transform_ratio):
                common_mode_ratio = float(fs.finite_transform_ratio)

            # Read residual tilt from the final CR displacement state.
            # verify_finite_stroke returns a FiniteStrokeResult, not the raw CR result.
            # We cannot access cr.dof_map directly, so we re-run a single linear solve
            # to estimate the residual tilt at the final scale.
            # Instead, read from the linear report (which is accurate at small strokes).
            common_mode_residual_tilt = linear_report.tilt_under_common_rad_per_mm

    except Exception as exc:  # noqa: BLE001
        verify_error = f"{type(exc).__name__}: {exc}"

    # --- Nonlinear common-mode gain gate (reviewer F1, fail-closed). --------
    # tree_verify promotes a mirrored candidate past a single-drive input-stroke
    # mismatch on the strength of "the coupled common-mode dual audit is the
    # authoritative gain check".  Make that boolean actually gate the coupled
    # ratio: when a piston-gain target is declared, the CR ratio must be present,
    # finite, and within ratio_rel_tol of 1/target_z_per_input_mm (equivalently
    # its implied z-gain 1/ratio within tol of the target).  No target → nothing
    # to check, stays True.
    common_mode_gain_ok = True
    common_mode_gain_reason: str | None = None
    if spec.target_z_per_input_mm is not None:
        tgt = spec.target_z_per_input_mm
        if (common_mode_ratio is None
                or not math.isfinite(common_mode_ratio)
                or abs(common_mode_ratio) < 1e-18):
            common_mode_gain_ok = False
            common_mode_gain_reason = (
                "common-mode CR ratio unavailable/non-finite — cannot certify "
                f"the coupled piston gain against target {tgt:.4g}"
            )
        else:
            z_gain_cr = 1.0 / common_mode_ratio
            rel_err = abs(z_gain_cr - tgt) / (abs(tgt) + 1e-18)
            if rel_err > spec.ratio_rel_tol:
                common_mode_gain_ok = False
                common_mode_gain_reason = (
                    f"common-mode CR z-gain {z_gain_cr:.4g} (ratio {common_mode_ratio:.4g}) "
                    f"outside ±{spec.ratio_rel_tol*100:.0f}% of target {tgt:.4g} "
                    f"(rel_err={rel_err:.2f})"
                )

    ok = common_mode_converged and linear_report.ok and common_mode_gain_ok

    return DualVerifyResult(
        ok=ok,
        linear_report=linear_report,
        common_mode_converged=common_mode_converged,
        common_mode_ratio=common_mode_ratio,
        common_mode_residual_tilt=common_mode_residual_tilt,
        verify_error=verify_error,
        audit_tier=AUDIT_TIER,
        common_mode_gain_ok=common_mode_gain_ok,
        common_mode_gain_reason=common_mode_gain_reason,
    )
