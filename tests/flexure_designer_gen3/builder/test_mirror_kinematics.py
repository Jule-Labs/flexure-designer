"""T4 — _composition_kinematics mirror-twin exclusion tests.

Verifies that the kinematics walk skips modules whose instance_id belongs to
the mirror() twin half (prefixed "mir_"), so the returned gain is the
primary-half gain rather than a squared/sign-lost product.

No mirror() builder is needed yet — the twin is constructed by hand to match
the shape mirror() will produce: every primary instance_id prefixed with "mir_",
reflected x-coordinates, same parameters.

Design sketch §5 (2026-06-11-mirror-operator-design.md):
    PRBM chain kinematics walk the PRIMARY half only;
    common-mode gain = single-half gain.

Skip rule: _is_mirror_twin(instance_id) — returns True when the top-level
segment (before "::") starts with "mir_" OR contains "_mir_" as a sub-segment
boundary.  See audit._is_mirror_twin docstring for full rationale.
"""
from __future__ import annotations

import math
import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration

from flexure_designer_gen3.builder.audit import _composition_kinematics
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.recipes import build_lever


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_INPUT_STROKE = 0.05  # mm — the declared input stroke used in all kinematic calls


def _mirror_instance(mi: ModuleInstance, axis_x: float) -> ModuleInstance:
    """Reflect a ModuleInstance about a vertical axis at x=axis_x and prefix id."""
    return ModuleInstance(
        instance_id="mir_" + mi.instance_id,
        module_id=mi.module_id,
        x_mm=2.0 * axis_x - mi.x_mm,
        y_mm=mi.y_mm,
        rotation_deg=(180.0 - mi.rotation_deg) % 360.0,
        parameters=mi.parameters,
        sign_flip=mi.sign_flip,
        mirror_x=True,
        label=("mir_" + mi.label) if mi.label else None,
    )


def _mirror_anchor(anchor: Anchor, axis_x: float) -> Anchor | None:
    """Reflect an anchor; drop input/output anchors (v1 has one declared pair)."""
    if anchor.role in ("input", "output"):
        return None
    return Anchor(
        id="mir_" + anchor.id,
        role=anchor.role,
        x_mm=2.0 * axis_x - anchor.x_mm,
        y_mm=anchor.y_mm,
        force_n=anchor.force_n,
        force_axis=anchor.force_axis,
        max_stroke_mm=anchor.max_stroke_mm,
        motion_axis=anchor.motion_axis,
        parasitic_budget_mm=anchor.parasitic_budget_mm,
        pin_dofs=anchor.pin_dofs,
    )


def _build_mirrored_lever_comp(
    input_arm_mm: float = 30.0,
    output_arm_mm: float = 6.0,
) -> Composition:
    """Hand-build a two-sided mirrored lever composition.

    Primary half: from build_lever(ia=input_arm_mm, oa=output_arm_mm).
    Twin half: every module instance_id prefixed "mir_", x reflected about
    the primary output anchor x.

    The composition carries:
    - Primary lever (instance_id="lever")
    - Mirror twin lever (instance_id="mir_lever")
    - Mount anchors from both halves
    - Only ONE input and ONE output anchor (from the primary half)

    This is the shape mirror() will produce after T2 lands.
    """
    _LEVER_PARAMS = {
        "input_arm_mm": input_arm_mm,
        "output_arm_mm": output_arm_mm,
        "hinge_len_mm": 5.0,
        "hinge_t_mm": 0.5,
    }
    primary = build_lever(_LEVER_PARAMS)

    # Find the primary output anchor x — this is the mirror axis.
    output_anchor = next(a for a in primary.anchors if a.role == "output")
    axis_x = output_anchor.x_mm

    # Reflect all modules.
    twin_modules = [_mirror_instance(m, axis_x) for m in primary.modules]

    # Reflect mount anchors only (drop input/output from twin).
    twin_anchors = [
        reflected
        for a in primary.anchors
        for reflected in [_mirror_anchor(a, axis_x)]
        if reflected is not None
    ]

    # Merged composition: primary modules + twin modules; primary anchors + twin mounts.
    all_modules = tuple(primary.modules) + tuple(twin_modules)
    all_anchors = tuple(primary.anchors) + tuple(twin_anchors)

    # Use a large envelope so no containment checks fire.
    env = EnvelopeRect(
        width_mm=primary.envelope.width_mm * 3.0,
        height_mm=primary.envelope.height_mm * 2.0,
    )

    return Composition(
        envelope=env,
        modules=all_modules,
        anchors=all_anchors,
        connections=(),
    )


# ---------------------------------------------------------------------------
# Test 1: mirrored composition returns single-half gain, not squared product
# ---------------------------------------------------------------------------

def test_mirrored_comp_returns_primary_half_gain():
    """_composition_kinematics on a mirrored composition must return the
    primary-half PRBM gain, NOT the squared/sign-lost product.

    Lever ia=30, oa=6 → gain = −oa/ia = −6/30 = −0.2 (inverting).
    Before the fix: both halves walk → gain = (−0.2) × (−0.2) = +0.04 (wrong sign, wrong magnitude).
    After the fix: twin is skipped → gain ≈ −0.2.
    """
    comp = _build_mirrored_lever_comp(input_arm_mm=30.0, output_arm_mm=6.0)

    # Sanity: composition has exactly 2 module instances (1 primary + 1 twin).
    assert len(comp.modules) == 2, (
        f"Expected 2 modules (primary + twin), got {len(comp.modules)}: "
        f"{[m.instance_id for m in comp.modules]}"
    )
    primary_ids = [m.instance_id for m in comp.modules if not m.instance_id.startswith("mir_")]
    twin_ids = [m.instance_id for m in comp.modules if m.instance_id.startswith("mir_")]
    assert len(primary_ids) == 1, f"Expected 1 primary module, got: {primary_ids}"
    assert len(twin_ids) == 1, f"Expected 1 twin module, got: {twin_ids}"

    kin = _composition_kinematics(comp, _INPUT_STROKE)

    assert kin["ok"], f"_composition_kinematics returned ok=False: {kin}"
    gain = kin["gain"]
    assert gain is not None and math.isfinite(gain), (
        f"gain must be a finite float, got {gain!r}"
    )

    # Sign: must be negative (lever is inverting; twin must not cancel the sign).
    assert gain < 0, (
        f"gain must be negative (lever is inverting; if positive, "
        f"twin was not excluded and signs cancelled: got {gain:.6f})"
    )

    # Magnitude: must be ≈ 0.2 (single-half gain = oa/ia = 6/30 = 0.2).
    # NOT 0.04 (which would be the squared two-half walk result).
    expected = -6.0 / 30.0   # = -0.2
    assert abs(gain - expected) / abs(expected) <= 0.10, (
        f"gain={gain:.6f} is outside 10% of expected {expected:.4f}. "
        f"If |gain| ≈ 0.04, the twin was NOT excluded and gains were multiplied. "
        f"If |gain| ≈ 0.2, the fix is working."
    )


# ---------------------------------------------------------------------------
# Test 2: nested twin prefix "in_mir_..." is also excluded
# ---------------------------------------------------------------------------

def test_nested_mirror_prefix_also_excluded():
    """instance_ids with nested "mir_" segment (e.g., "in_mir_lever") must also
    be excluded, because _is_mirror_twin checks for "_mir_" substring in the
    top-level segment.

    Rule (from audit._is_mirror_twin): skip if the top-level segment (before "::")
    starts with "mir_" OR contains "_mir_" as a substring.  The "_mir_" check is
    conservative: any id containing "_mir_" is treated as a twin, regardless of
    position.  This is intentional — primary module ids should never include "_mir_".

    Verified cases:
      "lever"            → primary, NOT skipped
      "mir_lever"        → twin (startswith "mir_"), skipped
      "in_mir_lever"     → twin (contains "_mir_"), skipped
      "mir_coupler"      → twin (startswith "mir_"), skipped
      "primary_lever"    → primary, NOT skipped
      "lever_mir_extra"  → caught by "_mir_" substring check, skipped
                           (conservative; primary ids must not contain "_mir_")
    """
    from flexure_designer_gen3.builder.audit import _is_mirror_twin

    assert not _is_mirror_twin("lever"), "primary 'lever' must NOT be skipped"
    assert _is_mirror_twin("mir_lever"), "'mir_lever' must be skipped"
    assert _is_mirror_twin("in_mir_lever"), "'in_mir_lever' must be skipped"
    assert _is_mirror_twin("mir_coupler"), "'mir_coupler' must be skipped"
    assert not _is_mirror_twin("primary_lever"), "'primary_lever' must NOT be skipped"
    # "lever_mir_extra" contains "_mir_" → conservatively skipped.
    # Primary module ids should never contain "_mir_".
    assert _is_mirror_twin("lever_mir_extra"), (
        "'lever_mir_extra' contains '_mir_' and IS skipped by the conservative rule; "
        "primary module ids must not contain '_mir_'"
    )


def test_nested_prefix_in_mir_skipped_in_walk():
    """Composition with "in_mir_lever" twin instance: kinematics must walk
    only the primary lever.
    """
    _LEVER_PARAMS = {
        "input_arm_mm": 30.0,
        "output_arm_mm": 6.0,
        "hinge_len_mm": 5.0,
        "hinge_t_mm": 0.5,
    }
    primary = build_lever(_LEVER_PARAMS)
    primary_lever = primary.modules[0]

    # Construct a twin with "in_mir_" prefix (simulating nest's "in_" prefix on a mir_ twin).
    twin_lever = ModuleInstance(
        instance_id="in_mir_lever",
        module_id=primary_lever.module_id,
        x_mm=primary_lever.x_mm + 50.0,
        y_mm=primary_lever.y_mm,
        rotation_deg=primary_lever.rotation_deg,
        parameters=primary_lever.parameters,
    )

    comp = Composition(
        envelope=EnvelopeRect(width_mm=300.0, height_mm=100.0),
        modules=(primary_lever, twin_lever),
        anchors=primary.anchors,
        connections=(),
    )

    kin = _composition_kinematics(comp, _INPUT_STROKE)
    assert kin["ok"], f"ok=False: {kin}"
    gain = kin["gain"]
    assert gain is not None and math.isfinite(gain), f"gain must be finite, got {gain!r}"

    expected = -6.0 / 30.0  # = -0.2
    assert gain < 0, f"gain must be negative (inverting lever), got {gain:.6f}"
    assert abs(gain - expected) / abs(expected) <= 0.10, (
        f"gain={gain:.6f} is outside 10% of {expected:.4f}; "
        "'in_mir_lever' was not excluded from the walk"
    )


# ---------------------------------------------------------------------------
# Test 3: unmirrored composition gain is unchanged (regression pin)
# ---------------------------------------------------------------------------

def test_unmirrored_single_lever_gain_unchanged():
    """_composition_kinematics on an UNMIRRORED single lever must return the
    expected gain (−oa/ia).  The mirror-twin exclusion must not affect
    normal compositions.

    Lever ia=30, oa=6 → expected gain ≈ −0.2 (within 10% rel).
    """
    _LEVER_PARAMS = {
        "input_arm_mm": 30.0,
        "output_arm_mm": 6.0,
        "hinge_len_mm": 5.0,
        "hinge_t_mm": 0.5,
    }
    primary = build_lever(_LEVER_PARAMS)

    kin = _composition_kinematics(primary, _INPUT_STROKE)
    assert kin["ok"], f"ok=False: {kin}"
    gain = kin["gain"]
    assert gain is not None and math.isfinite(gain), f"gain must be finite, got {gain!r}"

    expected = -6.0 / 30.0  # = -0.2
    assert gain < 0, f"single-lever gain must be negative, got {gain:.6f}"
    assert abs(gain - expected) / abs(expected) <= 0.10, (
        f"gain={gain:.6f} is outside 10% of {expected:.4f}; "
        "mirror-twin exclusion may have broken unmirrored composition walk"
    )


# ---------------------------------------------------------------------------
# Test 4: depth-2 chained (lever→guide) gain regression pin
# ---------------------------------------------------------------------------

def test_depth2_chained_lever_guide_gain_unchanged():
    """Regression: depth-2 chained lever→guide PRBM gain must still be ≈ −0.2×1 = −0.2.

    Lever ia=8, oa=24 → lever gain = −24/8 = −3.0 (amplifier).
    Guide gain ≈ +1.0.
    Chained gain = −3.0 × 1.0 = −3.0 (inverting amplifier).

    This pins the declaration-order fallback walk used for chained compositions
    against regression from the mirror-twin exclusion logic.
    """
    import flexure_designer_gen3.builder  # noqa: F401 — ensure registration
    from flexure_designer_gen3.builder.recipes import build_guide
    from flexure_designer_gen3.builder.nest import nest

    _LEVER = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
    _GUIDE = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0}

    outer = build_lever(_LEVER)
    inner = build_guide(_GUIDE, motion_axis="y")
    comp = nest(outer, inner, mode="chained")

    kin = _composition_kinematics(comp, _INPUT_STROKE)
    assert kin["ok"], f"ok=False: {kin}"
    gain = kin["gain"]
    assert gain is not None and math.isfinite(gain), f"gain must be finite, got {gain!r}"

    # Inverting amplifier: gain should be negative and ≈ −3.0.
    assert gain < 0, f"lever→guide chained gain must be negative (inverting), got {gain:.6f}"
    expected_magnitude = 3.0
    assert abs(abs(gain) - expected_magnitude) / expected_magnitude <= 0.20, (
        f"|gain|={abs(gain):.4f} is outside 20% of expected {expected_magnitude:.1f}; "
        "the declaration-order fallback walk may be affected by the mir_ exclusion"
    )
