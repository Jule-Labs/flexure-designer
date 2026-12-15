"""Tests for Gen 3 problem DSL."""
from __future__ import annotations

import json

import pytest

from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    ParasiticLimit,
    PassiveBodySpec,
    Region,
    RigidBodyLimit,
    spec_from_json,
    spec_to_json,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_motion_transform_validates_ratio_positive():
    with pytest.raises(ValueError, match="ratio_input_to_output must be positive"):
        MotionTransform(
            input_port="input",
            input_dof="y",
            output_port="output",
            output_dof="y",
            ratio_input_to_output=0.0,
            sign="same",
            tolerance_pct=10.0,
        )


def test_motion_transform_chain_allowed():
    """Chained transforms encode multi-stage reductions."""
    inner = MotionTransform(
        input_port="input",
        input_dof="y",
        output_port="carrier",
        output_dof="y",
        ratio_input_to_output=10.0,
        sign="same",
        tolerance_pct=15.0,
    )
    outer = MotionTransform(
        input_port="carrier",
        input_dof="y",
        output_port="output",
        output_dof="y",
        ratio_input_to_output=10.0,
        sign="same",
        tolerance_pct=15.0,
    )
    spec = wli_v0_spec()
    chained = spec.with_motion_transforms((inner, outer))
    assert len(chained.motion_transforms) == 2


def test_wli_v0_spec_constructs():
    spec = wli_v0_spec()
    assert spec.name == "wli_v0"
    assert spec.domain_width_mm == 80.0
    assert spec.domain_height_mm == 80.0
    assert spec.plate_thickness_mm == 5.0
    assert spec.material_name == "Al6061T6"
    assert len(spec.mounts) >= 1
    assert len(spec.passive_bodies) >= 1
    assert len(spec.motion_targets) >= 1
    assert spec.fabrication.min_feature_mm == 0.3
    assert spec.fabrication.min_gap_mm == 0.5


def test_spec_json_roundtrip():
    spec = wli_v0_spec()
    payload = spec_to_json(spec)
    parsed = json.loads(payload)
    assert parsed["name"] == "wli_v0"
    restored = spec_from_json(payload)
    assert restored == spec
