"""Saved uniform offsets must reproduce the plan, even when both candidates agree."""

import pytest

from flexure_designer_gen3.builder.width_ranking import compare

from .test_width_ranking import report


@pytest.fixture
def candidates():
    return {"thin": report(60), "wide": report(65)}


def test_agreeing_reports_cannot_relabel_the_seed(candidates):
    for study in candidates.values():
        study["plan"]["seed"] = 99
    with pytest.raises(ValueError, match="seed"):
        compare(candidates)


def test_independent_recheck_must_reproduce_its_own_seed(candidates):
    fresh = report(65, 42)
    fresh["plan"]["seed"] = 99
    with pytest.raises(ValueError, match="seed"):
        compare(candidates, recheck=fresh)


def test_matching_in_band_offsets_must_come_from_seed(candidates):
    for study in candidates.values():
        sample = next(row for row in study["cases"] if row["name"] == "sample_1")
        sample["offsets_mm"]["bA"] = 0.01
        sample["widths_mm"]["bA"] = study["features"]["bA"]["nominal_mm"] + 0.01
    with pytest.raises(ValueError, match="seed"):
        compare(candidates)


def test_reproduction_uses_case_names_and_sorted_feature_ids(candidates):
    fresh = report(65, 42)
    for study in (candidates["wide"], fresh):
        study["cases"].reverse()
        study["features"] = dict(reversed(study["features"].items()))
        for row in study["cases"]:
            row["offsets_mm"] = dict(reversed(row["offsets_mm"].items()))
    result = compare(candidates, recheck=fresh)
    assert result["selected"] == "wide"
    assert result["recheck"]["evaluated_variations"] == 2
