"""Sanity tests for the bridge_compound_v0 spec module (Task M5-1).

These four tests verify that the spec parses correctly and encodes the key
design decisions: 2:1 amplification, 6 passive bodies with the correct names,
and the ENABLED_COMPOSITES tuple.

SCAFFOLD-TIER ONLY — no canonical-pool promotion is authorised.
"""


def test_bridge_compound_v0_spec_loads():
    """Spec parses without exception; name and domain are correct."""
    from flexure_designer_gen3.bridge_compound_v0 import bridge_compound_v0_spec

    spec = bridge_compound_v0_spec()
    assert spec.name == "bridge_compound_v0"
    assert spec.domain_width_mm == 60.0
    assert spec.domain_height_mm == 60.0
    assert spec.plate_thickness_mm == 3.0
    assert spec.material_name == "Al6061T6"


def test_bridge_compound_v0_spec_2_to_1_amplification():
    """Motion transform encodes 2:1 amplification, sign='same', input_y → output_y."""
    from flexure_designer_gen3.bridge_compound_v0 import bridge_compound_v0_spec

    spec = bridge_compound_v0_spec()
    assert len(spec.motion_transforms) == 1
    mt = spec.motion_transforms[0]
    assert mt.ratio_input_to_output == 2.0
    assert mt.sign == "same"
    assert mt.input_port == "input"
    assert mt.input_dof == "y"
    assert mt.output_port == "output"
    assert mt.output_dof == "y"


def test_bridge_compound_v0_spec_body_inventory():
    """Spec declares exactly 6 passive bodies with the specified names and roles."""
    from flexure_designer_gen3.bridge_compound_v0 import bridge_compound_v0_spec

    spec = bridge_compound_v0_spec()
    assert len(spec.passive_bodies) == 6

    by_name = {b.name: b for b in spec.passive_bodies}
    expected_names = {
        "input",
        "arm_left_lower",
        "arm_left_upper",
        "arm_right_lower",
        "arm_right_upper",
        "output",
    }
    assert set(by_name.keys()) == expected_names

    assert by_name["input"].role == "input"
    assert by_name["arm_left_lower"].role == "carrier"
    assert by_name["arm_left_upper"].role == "carrier"
    assert by_name["arm_right_lower"].role == "carrier"
    assert by_name["arm_right_upper"].role == "carrier"
    assert by_name["output"].role == "output"


def test_bridge_compound_v0_enabled_composites():
    """ENABLED_COMPOSITES tuple is exactly ('bridge_compound',)."""
    from flexure_designer_gen3.bridge_compound_v0 import (
        BRIDGE_COMPOUND_V0_ENABLED_COMPOSITES,
    )

    assert BRIDGE_COMPOUND_V0_ENABLED_COMPOSITES == ("bridge_compound",)
