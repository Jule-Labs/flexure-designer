"""TDD tests for mirror_x threading in export.py and audit.py.

Tests that mirror_x parameter is properly passed to geometry functions in two key call sites:
1. export.py composition_outline: lever with mirror_x=True produces x-reflected outline
2. audit.py envelope containment: mirror_x geometry correctly evaluated for envelope validation
"""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.audit import audit_composition


# ---------------------------------------------------------------------------
# Test 1: export.composition_outline respects mirror_x
# ---------------------------------------------------------------------------

def test_composition_outline_mirror_x_horizontal_symmetry() -> None:
    """composition_outline on a lever with mirror_x=True should produce
    x-reflected outline compared to mirror_x=False at the same world position.

    At world position (0, 0), the unmirrored outline extends:
      - input arm: [-input_arm_mm, 0] in local x (left)
      - output arm: [0, +output_arm_mm] in local x (right)

    The mirrored outline should have arms swapped:
      - output arm: [-output_arm_mm, 0] in local x (left)
      - input arm: [0, +input_arm_mm] in local x (right)

    We verify by comparing the x-extents and ensure they are reflections.
    """
    # Build two single-lever compositions: one normal, one mirrored.
    # Both at the same world position (0, 0) so they reflect about x=0.
    params_lever = {
        "input_arm_mm": 8.0,
        "output_arm_mm": 24.0,
        "hinge_length_mm": 4.0,
        "hinge_thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }

    # Composition with normal lever at (0, 0)
    normal_instance = ModuleInstance(
        instance_id="lever_normal",
        module_id="lever",
        x_mm=0.0,
        y_mm=0.0,
        parameters=params_lever,
        mirror_x=False,
    )
    normal_comp = Composition(
        modules=(normal_instance,),
        anchors=(Anchor(id="mount", role="mount", x_mm=0.0, y_mm=0.0),),
        connections=(),
        envelope=EnvelopeRect(width_mm=100, height_mm=100),
    )

    # Composition with mirrored lever at (0, 0)
    mirrored_instance = ModuleInstance(
        instance_id="lever_mirrored",
        module_id="lever",
        x_mm=0.0,
        y_mm=0.0,
        parameters=params_lever,
        mirror_x=True,
    )
    mirrored_comp = Composition(
        modules=(mirrored_instance,),
        anchors=(Anchor(id="mount", role="mount", x_mm=0.0, y_mm=0.0),),
        connections=(),
        envelope=EnvelopeRect(width_mm=100, height_mm=100),
    )

    normal_geom = composition_outline(normal_comp)
    mirrored_geom = composition_outline(mirrored_comp)

    assert not normal_geom.is_empty, "normal lever outline is empty"
    assert not mirrored_geom.is_empty, "mirrored lever outline is empty"

    # Both should have roughly the same area (mirror is congruent).
    assert abs(normal_geom.area - mirrored_geom.area) < 0.01, (
        f"mirrored outline area {mirrored_geom.area} differs significantly "
        f"from normal area {normal_geom.area}"
    )

    # Extract bounding boxes and verify x-extent is reversed.
    normal_minx, normal_miny, normal_maxx, normal_maxy = normal_geom.bounds
    mirrored_minx, mirrored_miny, mirrored_maxx, mirrored_maxy = mirrored_geom.bounds

    # At world (0,0), the mirrored geometry's x-bounds should be negatives of normal's.
    # E.g., if normal goes [-8, 24], mirrored should go [-24, 8].
    assert abs(mirrored_minx - (-normal_maxx)) < 0.01, (
        f"mirrored minx {mirrored_minx} != -{normal_maxx}"
    )
    assert abs(mirrored_maxx - (-normal_minx)) < 0.01, (
        f"mirrored maxx {mirrored_maxx} != -{normal_minx}"
    )
    # Y bounds should be identical (no vertical flip).
    assert abs(mirrored_miny - normal_miny) < 0.01
    assert abs(mirrored_maxy - normal_maxy) < 0.01


# ---------------------------------------------------------------------------
# Test 2: audit.envelope_containment evaluates mirror_x geometry correctly
# ---------------------------------------------------------------------------

def test_audit_envelope_respects_mirrored_geometry() -> None:
    """audit_composition should NOT emit an envelope containment issue when
    a mirrored lever's TRUE (reflected) outline fits inside the envelope,
    even if the unmirrored outline would stick out.

    Strategy:
    - Position a lever so its unmirrored output arm extends past x=0 (left edge).
    - With mirror_x=True, the mirrored output arm extends to the right instead.
    - If the envelope is wide enough to contain the mirrored arm but NOT the
      unmirrored arm, then audit_composition should NOT complain about this
      mirrored lever (it should evaluate the actual mirrored geometry).
    - Invert: position so mirrored arm DOES stick out → audit SHOULD complain.
    """

    params_lever = {
        "input_arm_mm": 8.0,
        "output_arm_mm": 24.0,
        "hinge_length_mm": 4.0,
        "hinge_thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }

    # TEST CASE A: Mirrored lever fits inside envelope.
    # Place the lever at x=30 (hinge root at x=30).
    # Unmirrored: output arm extends from 0 to +24, i.e., x ∈ [30, 54].
    # Mirrored: output arm extends from -24 to 0 (relative), i.e., x ∈ [6, 30].
    # Envelope width=60 contains [6, 30] but NOT [30, 54] if we only went unmirrored.
    # So we'd expect no issue for the mirrored version.

    mirrored_fits = ModuleInstance(
        instance_id="lever_mirrored_fits",
        module_id="lever",
        x_mm=30.0,
        y_mm=10.0,
        parameters=params_lever,
        mirror_x=True,
    )
    comp_fits = Composition(
        modules=(mirrored_fits,),
        anchors=(Anchor(id="mount", role="mount", x_mm=0.0, y_mm=0.0),),
        connections=(),
        envelope=EnvelopeRect(width_mm=60, height_mm=50),
    )

    result_fits = audit_composition(comp_fits)
    # Should NOT contain an envelope containment issue for this instance.
    fits_issues = [iss for iss in result_fits.composition_issues
                   if "envelope" in iss.lower() and "lever_mirrored_fits" in iss]
    assert len(fits_issues) == 0, (
        f"Expected no envelope issue for mirrored lever that fits, but got: {fits_issues}"
    )

    # TEST CASE B: Mirrored lever does NOT fit in envelope.
    # Position at x=50, envelope width=60.
    # Mirrored output arm extends to x ∈ [26, 50].
    # That's fine, still in [0, 60].
    # Let's position at x=55 instead.
    # Mirrored arm at x ∈ [31, 55], still fits in [0, 60].
    # Actually, let's position at x=45 with a narrower envelope (width=40).
    # Mirrored arm at x ∈ [21, 45], fits in [0, 40]? No, 45 > 40, so it sticks out.

    mirrored_sticks = ModuleInstance(
        instance_id="lever_mirrored_sticks",
        module_id="lever",
        x_mm=45.0,
        y_mm=10.0,
        parameters=params_lever,
        mirror_x=True,
    )
    comp_sticks = Composition(
        modules=(mirrored_sticks,),
        anchors=(Anchor(id="mount", role="mount", x_mm=0.0, y_mm=0.0),),
        connections=(),
        envelope=EnvelopeRect(width_mm=40, height_mm=50),
    )

    result_sticks = audit_composition(comp_sticks)
    # SHOULD contain an envelope containment issue for this instance.
    sticks_issues = [iss for iss in result_sticks.composition_issues
                     if "envelope" in iss.lower() and "lever_mirrored_sticks" in iss]
    assert len(sticks_issues) >= 1, (
        f"Expected an envelope issue for mirrored lever that sticks out, but got none. "
        f"All issues: {result_sticks.composition_issues}"
    )
