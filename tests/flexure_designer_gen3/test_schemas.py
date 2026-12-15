from __future__ import annotations

import pytest

from flexure_designer_gen3.schemas import (
    FAMILY_SCHEMAS,
    ParameterRange,
    sample_default_params,
    validate_params,
)


def test_compound_parallelogram_schema_present():
    schema = FAMILY_SCHEMAS["compound_parallelogram"]
    assert "blade_length_mm" in schema
    assert isinstance(schema["blade_length_mm"], ParameterRange)
    assert schema["blade_length_mm"].lo > 0


def test_all_primitive_families_have_schemas():
    expected = {
        "parallel_blade",
        "folded_beam",
        "compound_parallelogram",
        "double_compound",
        "bridge",
        "lever",
        "rigid_link",
    }
    assert set(FAMILY_SCHEMAS.keys()) == expected


def test_validate_params_rejects_out_of_range():
    with pytest.raises(ValueError, match="blade_length_mm"):
        validate_params("compound_parallelogram", {"blade_length_mm": 1000.0, "blade_thickness_mm": 0.8, "carrier_height_mm": 15.0, "n_blade_pairs": 2})


def test_validate_params_rejects_missing_keys():
    with pytest.raises(ValueError, match="missing parameter"):
        validate_params("compound_parallelogram", {"blade_length_mm": 30.0})


def test_sample_default_params_passes_validation():
    for family in FAMILY_SCHEMAS:
        params = sample_default_params(family)
        validate_params(family, params)


def test_rigid_link_schema_registered():
    from flexure_designer_gen3.schemas import FAMILY_SCHEMAS, sample_default_params
    assert "rigid_link" in FAMILY_SCHEMAS
    schema = FAMILY_SCHEMAS["rigid_link"]
    assert "cross_section_width_mm" in schema
    assert "cross_section_height_mm" in schema
    defaults = sample_default_params("rigid_link")
    # ParameterRange.default() returns the range midpoint (schemas.py:21).
    # We pick the range (2.0, 4.0) so midpoint = 3.0 matches the sketch's
    # documented default without requiring an explicit-default mechanism.
    assert defaults["cross_section_width_mm"] == 3.0
    assert defaults["cross_section_height_mm"] == 3.0


def test_rigid_link_validate_params_accepts_valid():
    from flexure_designer_gen3.schemas import validate_params
    validate_params("rigid_link", {"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0})


def test_rigid_link_validate_params_rejects_out_of_range():
    import pytest
    from flexure_designer_gen3.schemas import validate_params
    with pytest.raises(ValueError):
        # 0.5 is below the rigid_link cross_section_width_mm range (2.0, 4.0).
        validate_params("rigid_link", {"cross_section_width_mm": 0.5, "cross_section_height_mm": 3.0})
