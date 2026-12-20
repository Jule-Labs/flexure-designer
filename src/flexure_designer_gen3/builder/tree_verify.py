"""Verify tier for composition-tree search — P4 of the generative composition search.

This module is the third (truth-model) tier of the three-tier pipeline (spec §3):
  1. Proposer (LLM)     — generates candidate trees
  2. Cheap screen       — milliseconds/candidate, kills obviously bad trees
  3. Verify (this module) — coupled nonlinear FE via audit_composition

Design notes
------------
- Tier-labeling is a hard requirement.  Every numeric field name says which tier
  it came from:  ``screen_*`` fields are screen-fidelity values from a
  ``ScreenRecord``; ``verified_*`` fields come from the coupled FE
  ``CompositionAuditResult``.  Never copy a screen number into a verified field.

- A solver exception does NOT crash the batch: it is captured as
  ``verify_error`` and the record gets ``tier = "verify_failed"``.  Failed
  trees are data.

- The NSGA-II parameter polish step mentioned in spec §3 ("short per-tree
  NSGA-II parameter polish at surrogate fidelity") is explicitly out of scope
  for P4.  A TODO note marks where it would be inserted.

- Dual-drive extension (Phase 3, 2026-06-12): when a ``DualDriveSpec`` is
  supplied, ``verify_dual_drive`` is called for each candidate IN ADDITION to
  the existing single-drive ``audit_composition`` path.  The single-drive
  verify remains authoritative for ratio/stress/badge/tier.  The dual result
  is recorded in ``dual_verify`` (a sanitised dict from
  ``DualVerifyResult.to_dict()``) and the boolean ``dual_ok`` is a separate
  field — badge semantics are NOT changed.

Spec: docs/superpowers/specs/2026-06-09-generative-composition-search-design.md §3 §4 §5
     docs/superpowers/specs/2026-06-12-wli-2dof-mirrored-stage-arc.md Phase 3
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from flexure_designer_gen3.builder._json_strict import dumps_strict, sanitize
from flexure_designer_gen3.builder.audit import CompositionAuditResult, audit_composition
from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree
from flexure_designer_gen3.builder.tree_screen import ScreenRecord

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec


# ---------------------------------------------------------------------------
# VerifyRecord
# ---------------------------------------------------------------------------


@dataclass
class VerifyRecord:
    """Result of verifying one composition tree at coupled-FE fidelity.

    Field naming convention (HARD REQUIREMENT — do not relax):
      ``screen_*``    — values from the ScreenRecord (linear H2 / screen fidelity).
      ``verified_*``  — values from the coupled FE audit (truth model).
    Never promote a screen number into a verified field.

    Attributes
    ----------
    tree_dict
        JSON-compatible dict from ``tree_to_dict(tree)``.  Persisted as-is.
    tier
        ``"verified"`` when the coupled FE solve converged and the badge is
        ``"audit-valid"``; ``"verify_failed"`` when the solve raised or the
        badge is ``"audit-failed"`` / any non-audit-valid outcome.
    badge
        The ``CompositionAuditResult.badge`` string (or ``"verify_error"`` when
        the call to ``audit_composition`` itself raised).
    warnings
        Warnings surfaced by ``audit_composition`` (band warnings, fatigue,
        input-stroke mismatch, etc.).  May be non-empty even on a passing tree.
    issues
        Hard issues from ``CompositionAuditResult.composition_issues`` — the
        reason a badge is ``"failed"`` or ``"audit-failed"`` (e.g., point
        outside envelope, connectivity error).  Empty on passing trees.
    verify_error
        String describing the exception if ``audit_composition`` raised; ``None``
        on a normal call (converged or not).

    Screen-fidelity summary (from ScreenRecord)
    -------------------------------------------
    screen_ratio
        ``ScreenRecord.ratio`` — |input/output| at screen fidelity (None if screen failed).
    screen_parasitic_frac
        ``ScreenRecord.parasitic_frac`` — off-axis fraction at screen fidelity.
    screen_tilt_rad_per_mm
        ``ScreenRecord.tilt_rad_per_mm`` — tilt at screen fidelity.
    screen_buckling_lf
        ``ScreenRecord.buckling_load_factor`` — linearized buckling load factor at screen
        fidelity (None = tension-dominated = passes).

    Verify-fidelity fields (from CompositionAuditResult coupled FE)
    ----------------------------------------------------------------
    verified_signed_ratio
        ``coupled_signed_ratio`` from the audit: input/output signed ratio at the
        operating point (None when solve did not run or diverged).
    verified_amplification
        ``coupled_amplification`` = 1 / signed_ratio (None same conditions).
    verified_parasitic_mm
        ``coupled_parasitic_mm`` — off-axis parasitic displacement at output (mm).
    verified_max_combined_stress_mpa
        LEGACY field: per-element max(bending, axial) proxy stress, max over elements (MPa).
        Kept unchanged for backward compatibility; NOT bending + axial. Verdicts and displays use
        ``verified_max_sum_stress_mpa``.
    verified_max_sum_stress_mpa
        Extreme-fibre stress: max over elements of bending + |axial| proxy stress (MPa). This is
        what "combined" means for verdicts and displays (2026-11-11, Q-AUDIT-STROKE-MATCH).
    verified_max_bending_stress_mpa
        Max bending proxy stress across all elements (MPa).
    verified_sign_ok
        Whether the output sign matched the composition's declared convention.
    verified_converged
        Whether the coupled nonlinear FE solve converged.
    verified_n_steps
        Number of load steps the solve completed.
    verified_input_stroke_ok
        Whether the achieved input stroke landed within tolerance of the declared
        value (gain-targeting consistency check).
    fatigue_ceiling_mpa
        Minimum fatigue strength (50% probability, R=-1) across blade materials.
        None if no blades.  Does NOT affect badge.
    fatigue_margin_ok
        True if max stress ≤ fatigue ceiling; False if above; None if no ceiling.
        Reporting only — does NOT affect tier.
    stress_ceiling_mpa
        Yield-based stress gate used for the ``audit-valid`` decision (MPa).
    """

    # Core
    tree_dict: dict
    tier: Literal["verified", "verify_failed"]
    badge: str
    warnings: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    verify_error: str | None = None

    # Screen-fidelity summary (clearly labeled)
    screen_ratio: float | None = None
    screen_parasitic_frac: float | None = None
    screen_tilt_rad_per_mm: float | None = None
    screen_buckling_lf: float | None = None

    # Verify-fidelity fields (clearly labeled)
    verified_signed_ratio: float | None = None
    verified_amplification: float | None = None
    verified_parasitic_mm: float | None = None
    verified_max_combined_stress_mpa: float | None = None
    verified_max_bending_stress_mpa: float | None = None
    verified_max_sum_stress_mpa: float | None = None
    verified_sign_ok: bool | None = None
    verified_converged: bool | None = None
    verified_n_steps: int | None = None
    verified_input_stroke_ok: bool | None = None

    # Fatigue reporting (additive; does not change tier)
    fatigue_ceiling_mpa: float | None = None
    fatigue_margin_ok: bool | None = None
    stress_ceiling_mpa: float | None = None

    # Wall time for the coupled FE call
    verify_wall_time_s: float | None = None

    # Dual-drive verify (Phase 3, 2026-06-12) — present only when dual_spec was supplied.
    # dual_verify is the sanitised dict from DualVerifyResult.to_dict() (contains ok /
    # common_mode_converged / common_mode_ratio / linear_report / audit_tier).
    # dual_ok mirrors dual_verify["ok"] as a first-class boolean for easy filtering.
    # Badge/tier are NOT changed by dual results — the single-drive audit remains
    # authoritative for the official promotion decision.
    dual_verify: dict[str, Any] | None = None
    dual_ok: bool | None = None

    # Manufacturability gate (Phase 3a, 2026-06-14) — ADDITIVE INFORMATION ONLY.
    # The fail-closed rendered-geometry validity result from
    # gate_manufacturability(comp, process="wire_edm"), attached AFTER the
    # tier/badge verdict is decided and ONLY for candidates that reached the
    # verified tier (cost control). It is the sanitised dict from
    # GateResult.to_dict() ({passed, process, failures, checks_run,
    # deferred_checks, has_overlay}), or {"error": ..., "passed": False} if the
    # gate itself raised. Its geometry checks can demote tier/badge; a width below the
    # process limits only makes ``passed`` False here.
    manufacturability_gate: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict."""
        return {
            "tree": self.tree_dict,
            "tier": self.tier,
            "badge": self.badge,
            "warnings": list(self.warnings),
            "issues": list(self.issues),
            "verify_error": self.verify_error,
            # Screen-fidelity (labeled)
            "screen_ratio": self.screen_ratio,
            "screen_parasitic_frac": self.screen_parasitic_frac,
            "screen_tilt_rad_per_mm": self.screen_tilt_rad_per_mm,
            "screen_buckling_lf": self.screen_buckling_lf,
            # Verify-fidelity (labeled)
            "verified_signed_ratio": self.verified_signed_ratio,
            "verified_amplification": self.verified_amplification,
            "verified_parasitic_mm": self.verified_parasitic_mm,
            "verified_max_combined_stress_mpa": self.verified_max_combined_stress_mpa,
            "verified_max_bending_stress_mpa": self.verified_max_bending_stress_mpa,
            "verified_max_sum_stress_mpa": self.verified_max_sum_stress_mpa,
            "verified_sign_ok": self.verified_sign_ok,
            "verified_converged": self.verified_converged,
            "verified_n_steps": self.verified_n_steps,
            "verified_input_stroke_ok": self.verified_input_stroke_ok,
            # Fatigue (reporting only)
            "fatigue_ceiling_mpa": self.fatigue_ceiling_mpa,
            "fatigue_margin_ok": self.fatigue_margin_ok,
            "stress_ceiling_mpa": self.stress_ceiling_mpa,
            # Timing
            "verify_wall_time_s": self.verify_wall_time_s,
            # Dual-drive verify (present only when dual_spec was supplied)
            "dual_verify": self.dual_verify,
            "dual_ok": self.dual_ok,
            # Manufacturability gate (additive information; does NOT change verdict)
            "manufacturability_gate": self.manufacturability_gate,
        }


# ---------------------------------------------------------------------------
# verify_tree — single-tree entry point
# ---------------------------------------------------------------------------


def verify_tree(
    tree: "Leaf | Node",
    screen_record: ScreenRecord | None = None,
    dual_spec: "DualDriveSpec | None" = None,
) -> VerifyRecord:
    """Lower tree via ``expand_tree`` and run ``audit_composition``.

    A solver exception does NOT crash: it is captured as ``verify_error`` and
    the record gets ``tier = "verify_failed"``.

    When ``dual_spec`` is provided, ``verify_dual_drive(comp, dual_spec)`` is
    also called and the result is recorded in ``dual_verify`` / ``dual_ok``.
    The dual result is ADDITIVE — it does not affect ``tier`` or ``badge``.

    Parameters
    ----------
    tree
        The composition tree (Leaf or Node) to verify.
    screen_record
        Optional ``ScreenRecord`` from the cheap screen tier.  When provided,
        its metrics are copied into the ``screen_*`` fields of the result so
        the returned record carries both tiers in a single artifact.  The
        screen record is NEVER promoted into ``verified_*`` fields.
    dual_spec
        Optional ``DualDriveSpec`` for the 2-DOF dual-drive verify step.
        When provided, ``verify_dual_drive`` is called after the single-drive
        audit; its result is stored as ``dual_verify`` (sanitised dict) and
        ``dual_ok`` (boolean).  None = exact current single-drive behavior
        (no ``dual_verify`` / ``dual_ok`` keys in the serialised record).

    Returns
    -------
    VerifyRecord
        Always returns (never raises).  ``tier`` is ``"verified"`` iff the
        coupled FE converged and badge == ``"audit-valid"``.
    """
    from flexure_designer_gen3.builder.tree import tree_to_dict
    tree_dict = tree_to_dict(tree)

    # --- Screen-fidelity summary (labeled) ---
    s_ratio = screen_record.ratio if screen_record else None
    s_parasitic = screen_record.parasitic_frac if screen_record else None
    s_tilt = screen_record.tilt_rad_per_mm if screen_record else None
    s_buckling = screen_record.buckling_load_factor if screen_record else None

    # --- Expand tree to Composition ---
    try:
        comp = expand_tree(tree)
    except Exception as exc:
        return VerifyRecord(
            tree_dict=tree_dict,
            tier="verify_failed",
            badge="verify_error",
            verify_error=f"expand_tree raised: {type(exc).__name__}: {exc}",
            screen_ratio=s_ratio,
            screen_parasitic_frac=s_parasitic,
            screen_tilt_rad_per_mm=s_tilt,
            screen_buckling_lf=s_buckling,
        )

    # --- Coupled FE via audit_composition ---
    t0 = time.monotonic()
    try:
        result: CompositionAuditResult = audit_composition(comp)
    except Exception as exc:
        elapsed = time.monotonic() - t0
        return VerifyRecord(
            tree_dict=tree_dict,
            tier="verify_failed",
            badge="verify_error",
            verify_error=f"audit_composition raised: {type(exc).__name__}: {exc}",
            screen_ratio=s_ratio,
            screen_parasitic_frac=s_parasitic,
            screen_tilt_rad_per_mm=s_tilt,
            screen_buckling_lf=s_buckling,
            verify_wall_time_s=elapsed,
        )
    elapsed = time.monotonic() - t0

    # --- Harvest verified-tier fields ---
    tier: Literal["verified", "verify_failed"] = (
        "verified" if result.badge == "audit-valid" else "verify_failed"
    )

    # --- Dual-drive verify (additive; does not affect tier/badge) ---
    dual_verify_dict: dict[str, Any] | None = None
    dual_ok: bool | None = None
    if dual_spec is not None:
        try:
            from flexure_designer_gen3.builder.dual_drive import verify_dual_drive  # noqa: PLC0415
            dvr = verify_dual_drive(comp, dual_spec)
            dual_verify_dict = sanitize(dvr.to_dict())
            dual_ok = bool(dvr.ok)
        except Exception as _dual_exc:  # noqa: BLE001
            # Dual verify failure is recorded but never crashes the batch.
            dual_verify_dict = sanitize({
                "ok": False,
                "verify_error": f"verify_dual_drive raised: {type(_dual_exc).__name__}: {_dual_exc}",
                "audit_tier": "V1-dual: common-mode coupled + differential linear-screen",
            })
            dual_ok = False

    # --- Off-design stroke-mismatch exemption for dual-drive candidates ----
    # Single-drive verify on a MIRRORED composition drives one input with the
    # twin free-riding — an operating condition a dual-driven stage never
    # sees. Its gain-targeting can overshoot the declared input stroke
    # (input_stroke_ok=False) purely because of that off-design loading. When
    # the ONLY badge-failing condition is the stroke mismatch (coupled solve
    # converged, stress within ceiling, sign ok) AND the dual audit passed
    # (coupled common mode + linear differential — the authoritative gain
    # check for this candidate class), promote the badge to audit-valid with
    # an explicit provenance warning. All other badge failures are untouched.
    badge = result.badge
    warnings_out = list(result.composition_warnings)
    if (
        dual_ok
        and badge == "audit-failed"
        and result.coupled_converged
        and result.coupled_input_stroke_ok is False
        and result.coupled_sign_ok is not False
        and (
            (result.max_sum_stress_mpa if result.max_sum_stress_mpa is not None
             else result.max_combined_stress_mpa) or 0.0
        ) <= (result.stress_ceiling_mpa or float("inf"))
    ):
        badge = "audit-valid"
        tier = "verified"
        warnings_out.append(
            "single-drive input-stroke mismatch exempted: dual-drive candidate "
            "(mirrored) — the coupled common-mode dual audit is the "
            "authoritative gain check (dual_ok=True); the single-drive solve "
            "is an off-design stress/fatigue envelope only."
        )

    # --- Manufacturability gate (Phase 3b: AUTHORITATIVE for verified status) ---
    # Run AFTER the tier/badge verdict (incl. the dual-drive exemption above) and
    # ONLY for candidates that reached the verified tier (cost control: never run
    # the rendered-geometry gate for screen-killed / unverified candidates).
    # ``audit_composition`` already fail-closes its own badge on this gate; we
    # re-run it here because the dual-drive exemption can PROMOTE to verified after
    # the audit, and rendered-geometry validity must SURVIVE that promotion
    # (reviewer 2026-06-15 P1: the exemption must not re-promote an unmanufacturable
    # part). make_overlay=False — the durable SVG overlay is written at the archive
    # layer, not per verify record.
    manufacturability_gate: dict[str, Any] | None = None
    if tier == "verified" and comp is not None:
        try:
            from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: PLC0415
                gate_manufacturability,
            )
            _gate = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
            manufacturability_gate = _gate.to_dict()
        except Exception as exc:  # noqa: BLE001
            manufacturability_gate = {"error": str(exc), "passed": False}
        # Phase 3b authority — fail closed: a verified candidate (including one the
        # dual-drive exemption just promoted) whose rendered geometry does NOT pass
        # the gate is demoted. The gate is authoritative for "verified", not
        # informational; no later promotion/exemption may bypass it.
        # A width below the process limits is reported in the gate result, not here: "verified"
        # is the mechanical claim, and the scoreboard counts manufacturable parts separately.
        if not manufacturability_gate.get("geometry_passed", manufacturability_gate.get("passed")):
            badge = "audit-failed"
            tier = "verify_failed"
            _why = (manufacturability_gate.get("error")
                    or ", ".join(sorted({f["check_id"]
                                         for f in manufacturability_gate.get("failures", [])})))
            warnings_out.append(
                f"manufacturability gate failed ({_why}) — rendered geometry not "
                "buildable; not verified (Part 3b authority overrides any dual-drive "
                "exemption)."
            )

    return VerifyRecord(
        tree_dict=tree_dict,
        tier=tier,
        badge=badge,
        warnings=warnings_out,
        issues=list(result.composition_issues),
        verify_error=None,
        # Screen-fidelity (labeled)
        screen_ratio=s_ratio,
        screen_parasitic_frac=s_parasitic,
        screen_tilt_rad_per_mm=s_tilt,
        screen_buckling_lf=s_buckling,
        # Verify-fidelity (labeled — never copy screen values into these)
        verified_signed_ratio=result.coupled_signed_ratio,
        verified_amplification=result.coupled_amplification,
        verified_parasitic_mm=result.coupled_parasitic_mm,
        verified_max_combined_stress_mpa=result.max_combined_stress_mpa,
        verified_max_bending_stress_mpa=result.max_bending_stress_mpa,
        verified_max_sum_stress_mpa=result.max_sum_stress_mpa,
        verified_sign_ok=result.coupled_sign_ok,
        verified_converged=result.coupled_converged,
        verified_n_steps=result.coupled_n_steps,
        verified_input_stroke_ok=result.coupled_input_stroke_ok,
        # Fatigue (reporting only)
        fatigue_ceiling_mpa=result.fatigue_ceiling_mpa,
        fatigue_margin_ok=result.fatigue_margin_ok,
        stress_ceiling_mpa=result.stress_ceiling_mpa,
        # Timing
        verify_wall_time_s=elapsed,
        # Dual-drive (additive; badge/tier unchanged)
        dual_verify=dual_verify_dict,
        dual_ok=dual_ok,
        # Manufacturability gate (additive information; badge/tier unchanged)
        manufacturability_gate=manufacturability_gate,
    )


# ---------------------------------------------------------------------------
# verify_records — batch driver with artifact persistence
# ---------------------------------------------------------------------------


def verify_records(
    trees_and_screens: "list[tuple[Leaf | Node, ScreenRecord | None]]",
    artifacts_dir: Path | str | None = None,
    dual_spec: "DualDriveSpec | None" = None,
) -> list[VerifyRecord]:
    """Verify a batch of trees; optionally persist per-candidate JSON artifacts.

    A solver exception on any individual tree does NOT stop the batch: the
    failed record is captured with ``tier = "verify_failed"`` and the batch
    continues.

    Parameters
    ----------
    trees_and_screens
        List of (tree, screen_record) pairs.  ``screen_record`` may be None
        when the caller does not have screen metrics (e.g. direct use without
        the proposer loop).
    artifacts_dir
        When provided, writes ``<artifacts_dir>/NNN.json`` per candidate
        (NNN = zero-padded index).  The directory is created if absent.
    dual_spec
        Optional ``DualDriveSpec`` forwarded to each ``verify_tree`` call.
        None (default) = exact current single-drive-only behavior.

    Returns
    -------
    list[VerifyRecord]
        One record per input tree, in input order.  Never raises.
    """
    results: list[VerifyRecord] = []
    for tree, screen_rec in trees_and_screens:
        vr = verify_tree(tree, screen_record=screen_rec, dual_spec=dual_spec)
        results.append(vr)

    if artifacts_dir is not None:
        out_dir = Path(artifacts_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        width = max(3, len(str(max(len(results) - 1, 0))))
        for i, vr in enumerate(results):
            path = out_dir / f"{str(i).zfill(width)}.json"
            path.write_text(dumps_strict(vr.to_dict(), indent=2))

    return results
