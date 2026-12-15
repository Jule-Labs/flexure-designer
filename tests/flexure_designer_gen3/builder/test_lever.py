"""TDD tests for the lever amplifier primitive.

Part 1a: sign-witness fix in lowering.py — fragment-declared transforms
         override the synthetic same-sign witness when they match input->output.
Part 1b: lever.py — a compliant hinge + two rigid arms; inverts and amplifies.
Part 1c: register in builder/__init__.py.

Written FIRST; expected to FAIL until Parts 1a-1c land.
"""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger registration

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.audit import audit_composition


# ---------------------------------------------------------------------------
# Helper: build a minimal lever composition
# ---------------------------------------------------------------------------

def _lever_comp(a: float = 8.0, b: float = 24.0) -> Composition:
    """Single lever, hinge at (40,10), pivot at (40,14); hinge_length=4 mm.

    BASE = (40.0, 10.0) — hinge root (mount anchor here)
    P    = (40.0, 14.0) — pivot point (hinge tip, also arm junction)
    input tip  = (40 - a, 14)
    output tip = (40 + b, 14)
    """
    BASE = (40.0, 10.0)
    P = (40.0, 14.0)
    return Composition(
        envelope=EnvelopeRect(width_mm=160.0, height_mm=120.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=BASE[0], y_mm=BASE[1]),
            Anchor(
                id="drive",
                role="input",
                x_mm=P[0] - a,
                y_mm=P[1],
                force_n=1.0,
                max_stroke_mm=0.05,
                force_axis="y",
            ),
            Anchor(
                id="readout",
                role="output",
                x_mm=P[0] + b,
                y_mm=P[1],
                motion_axis="y",
            ),
        ),
        modules=(
            ModuleInstance(
                instance_id="lev",
                module_id="lever",
                x_mm=BASE[0],
                y_mm=BASE[1],
                rotation_deg=0.0,
                parameters={
                    "input_arm_mm": a,
                    "output_arm_mm": b,
                    "hinge_length_mm": 4.0,
                    "hinge_thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0,
                    "n_seg": 8,
                },
            ),
        ),
    )


# ---------------------------------------------------------------------------
# Test 1: lever amplifies and the sign is correct (inverts)
# ---------------------------------------------------------------------------

def test_lever_amplifies_and_converges() -> None:
    """audit_composition on a 3× lever (a=8, b=24) must:
    - converge (coupled_converged=True)
    - reach badge="audit-valid"
    - produce a NEGATIVE signed ratio (lever inverts: output opposite to input)
    - produce output/input amplitude approximately 3× (within ±20%)
    """
    comp = _lever_comp(a=8.0, b=24.0)
    r = audit_composition(comp)

    assert r.coupled_converged is True, (
        f"Lever did NOT converge. badge={r.badge!r}, "
        f"failure_reason={r.coupled_failure_reason!r}, "
        f"issues={list(r.composition_issues)}"
    )
    assert r.badge == "audit-valid", (
        f"badge={r.badge!r}; sign_ok={r.coupled_sign_ok}; "
        f"ratio={r.coupled_signed_ratio}; "
        f"failure_reason={r.coupled_failure_reason!r}; "
        f"issues={list(r.composition_issues)}"
    )

    # coupled_signed_ratio is input/output (FSR convention: positive means same dir).
    # For an inverting lever, output goes the other way → ratio < 0.
    assert r.coupled_signed_ratio is not None
    assert r.coupled_signed_ratio < 0, (
        f"lever must invert: signed_ratio should be < 0, got {r.coupled_signed_ratio}"
    )

    # Amplitude: |output/input| = |1/signed_ratio| ≈ 3 (for a=8, b=24).
    amp = abs(1.0 / r.coupled_signed_ratio)  # output/input magnitude
    assert 2.4 < amp < 3.6, (
        f"Expected amplification ~3×, got {amp:.3f} (signed_ratio={r.coupled_signed_ratio:.4f})"
    )


# ---------------------------------------------------------------------------
# Test 2: guides are unchanged by the sign-witness fix
# ---------------------------------------------------------------------------

def test_guides_unchanged_by_sign_fix() -> None:
    """The parallel_guide example (same-sign, ~1:1) must still reach
    badge='audit-valid' with coupled_sign_ok=True after the sign-witness fix.

    This guards against the fix accidentally breaking the guide path (where
    no fragment declares motion_transforms, so the synthetic same-sign witness
    must still be used).
    """
    from flexure_designer_gen3.builder.examples import get_example

    comp = get_example("parallel_guide")
    r = audit_composition(comp)

    assert r.badge == "audit-valid", (
        f"parallel_guide regressed after sign-witness fix: "
        f"badge={r.badge!r}, failure_reason={r.coupled_failure_reason!r}, "
        f"sign_ok={r.coupled_sign_ok}, issues={list(r.composition_issues)}"
    )
    assert r.coupled_sign_ok is True, (
        f"parallel_guide sign_ok should be True (same-dir guide), "
        f"got {r.coupled_sign_ok!r}"
    )


# ---------------------------------------------------------------------------
# Test 3: lever is registered in the catalog
# ---------------------------------------------------------------------------

def test_lever_in_catalog() -> None:
    """The 'lever' module must be present in MODULE_REGISTRY after import."""
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY

    assert "lever" in MODULE_REGISTRY, (
        f"'lever' not in MODULE_REGISTRY; available: {sorted(MODULE_REGISTRY)}"
    )
    entry = MODULE_REGISTRY["lever"]
    assert entry.display_name  # non-empty
    assert entry.family == "lever"


# ---------------------------------------------------------------------------
# Test 4: lever _audit standalone (primitive isolation)
# ---------------------------------------------------------------------------

def test_lever_standalone_audit() -> None:
    """Call lever._audit directly (isolation — no composition machinery).

    The standalone audit must converge and report a negative signed ratio.
    """
    from flexure_designer_gen3.builder.modules.lever import _audit

    params = {
        "input_arm_mm": 8.0,
        "output_arm_mm": 24.0,
        "hinge_length_mm": 4.0,
        "hinge_thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }
    result = _audit(params)
    assert result.get("available") is True
    assert result.get("converged") is True, (
        f"standalone audit did not converge: {result}"
    )
    sr = result.get("finite_signed_ratio")
    assert sr is not None and sr < 0, (
        f"standalone audit signed ratio should be negative (inverting), got {sr}"
    )


# ---------------------------------------------------------------------------
# Test 5: lever catalog entry has all required ports with display names
# ---------------------------------------------------------------------------

def test_lever_catalog_ports() -> None:
    """The lever catalog entry must declare base, input, output ports,
    each with a non-empty display_name.
    """
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY

    entry = MODULE_REGISTRY["lever"]
    port_ids = {p.id for p in entry.ports}
    assert "base" in port_ids, f"'base' port missing; ports: {port_ids}"
    assert "input" in port_ids, f"'input' port missing; ports: {port_ids}"
    assert "output" in port_ids, f"'output' port missing; ports: {port_ids}"

    for p in entry.ports:
        assert p.display_name.strip(), (
            f"lever port {p.id!r} has empty display_name"
        )
