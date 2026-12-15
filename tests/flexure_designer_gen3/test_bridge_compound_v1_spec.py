"""Sanity tests for bridge_compound_v1 spec.

Five focused tests for M5 v1 diagnostic probe:
1. Spec parsing + name + domain.
2. Motion transform ratio = 0.5 (DSL convention for G=2).
3. Passive body inventory (6 bodies with correct names).
4. Anchor bodies y-coordinates match guided bodies (F3 enforcement).
5. ENABLED_COMPOSITES tuple exact match.
"""
from flexure_designer_gen3.bridge_compound_v1 import (
    BRIDGE_COMPOUND_V1_ENABLED_COMPOSITES,
    bridge_compound_v1_spec,
)


def test_bridge_compound_v1_spec_loads():
    """Spec parses; name and domain are correct."""
    spec = bridge_compound_v1_spec()
    assert spec.name == "bridge_compound_v1"
    assert spec.domain_width_mm == 60.0
    assert spec.domain_height_mm == 60.0
    assert spec.plate_thickness_mm == 3.0
    assert spec.material_name == "Al6061T6"


def test_bridge_compound_v1_spec_target_ratio_is_0_5():
    """Motion transform has ratio_input_to_output == 0.5 (DSL R for G=2)."""
    spec = bridge_compound_v1_spec()
    assert len(spec.motion_transforms) == 1
    xform = spec.motion_transforms[0]
    assert xform.input_port == "input"
    assert xform.input_dof == "y"
    assert xform.output_port == "output"
    assert xform.output_dof == "y"
    assert xform.ratio_input_to_output == 0.5, (
        "DSL convention: physical G=2 ⇒ ratio_input_to_output=0.5"
    )
    assert xform.sign == "same"


def test_bridge_compound_v1_spec_body_inventory():
    """Exactly 6 passive bodies with correct names and roles."""
    spec = bridge_compound_v1_spec()
    bodies = spec.passive_bodies
    assert len(bodies) == 6

    body_dict = {b.name: b for b in bodies}
    assert set(body_dict.keys()) == {
        "input",
        "output",
        "arm_left_base",
        "arm_right_base",
        "anchor_input",
        "anchor_output",
    }

    # Check roles
    assert body_dict["input"].role == "input"
    assert body_dict["output"].role == "output"
    assert body_dict["arm_left_base"].role == "carrier"
    assert body_dict["arm_right_base"].role == "carrier"
    assert body_dict["anchor_input"].role == "grounded_reaction"
    assert body_dict["anchor_output"].role == "grounded_reaction"


def test_bridge_compound_v1_anchor_bodies_same_y_as_guided_bodies():
    """Anchor bodies y-coordinates match guided bodies (reviewer F3 enforcement)."""
    spec = bridge_compound_v1_spec()
    bodies = spec.passive_bodies
    body_dict = {b.name: b for b in bodies}

    # Input and anchor_input: both should be at y ≈ 31
    input_y0 = body_dict["input"].region.y0
    input_y1 = body_dict["input"].region.y1
    input_centroid_y = (input_y0 + input_y1) / 2.0

    anchor_input_y0 = body_dict["anchor_input"].region.y0
    anchor_input_y1 = body_dict["anchor_input"].region.y1
    anchor_input_centroid_y = (anchor_input_y0 + anchor_input_y1) / 2.0

    assert (
        abs(input_centroid_y - anchor_input_centroid_y) < 1.0
    ), f"input y={input_centroid_y}, anchor_input y={anchor_input_centroid_y}"

    # Output and anchor_output: both should be at y ≈ 19
    output_y0 = body_dict["output"].region.y0
    output_y1 = body_dict["output"].region.y1
    output_centroid_y = (output_y0 + output_y1) / 2.0

    anchor_output_y0 = body_dict["anchor_output"].region.y0
    anchor_output_y1 = body_dict["anchor_output"].region.y1
    anchor_output_centroid_y = (anchor_output_y0 + anchor_output_y1) / 2.0

    assert (
        abs(output_centroid_y - anchor_output_centroid_y) < 1.0
    ), f"output y={output_centroid_y}, anchor_output y={anchor_output_centroid_y}"


def test_bridge_compound_v1_enabled_composites():
    """ENABLED_COMPOSITES tuple is exactly ('bridge_compound_v1',)."""
    assert BRIDGE_COMPOUND_V1_ENABLED_COMPOSITES == ("bridge_compound_v1",)
