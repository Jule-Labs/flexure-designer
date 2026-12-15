"""Black-box coverage for the fixed-interface Studio sizing search."""

import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.studio import Brief, Hole, search


@pytest.fixture(scope="module")
def guide_spec():
    return Brief(
        kind="guide",
        axis="y",
        width=100,
        height=100,
        x=45,
        y=50,
        span=30,
        reach=26,
        length=14,
        stroke=1,
        ratio=1,
        tolerance=5,
        max_force=30,
        min_cross=200,
        min_z=3,
        max_drift=0.1,
        max_stress=750,
        holes=(Hole(x=5, y=5, diameter=3.2), Hole(x=95, y=95, diameter=3.2)),
    )


@pytest.fixture(scope="module")
def guide_candidates(guide_spec):
    return search(guide_spec)["candidates"]


@pytest.fixture(scope="module")
def reducer_candidates():
    spec = Brief(
        kind="reducer",
        axis="y",
        width=250,
        height=70,
        x=60,
        y=24,
        span=98,
        reach=60,
        length=41.3,
        stroke=1,
        ratio=10,
        tolerance=10,
        max_force=5,
        min_cross=5,
        min_z=0.5,
        max_drift=5,
        max_stress=750,
    )
    return search(spec)["candidates"]


def test_guide_alternatives_preserve_fixed_anchor_and_custom_holes(guide_candidates):
    assert guide_candidates
    for candidate in guide_candidates:
        comp = candidate["composition"]
        mounts = {(a["x_mm"], a["y_mm"]) for a in comp["anchors"] if a["role"] == "mount"}
        assert mounts == {(45, 65), (45, 35)}
        assert comp["mounting_holes"] == [
            {"id": "hole_1", "x_mm": 5.0, "y_mm": 5.0, "diameter_mm": 3.2},
            {"id": "hole_2", "x_mm": 95.0, "y_mm": 95.0, "diameter_mm": 3.2},
        ]


def test_search_reports_fails_when_force_and_z_limits_are_missed(guide_spec):
    strict = guide_spec.model_copy(update={"max_force": 0.01, "min_z": 1e8, "holes": ()})
    candidates = search(strict)["candidates"]
    assert candidates
    for candidate in candidates:
        assert candidate["status"] == "fails"
        checks = {c["key"]: c for c in candidate["checks"]}
        assert checks["force"]["ok"] is False
        assert checks["z"]["ok"] is False


def test_reducer_reports_signed_ratio_and_motion(reducer_candidates):
    assert reducer_candidates
    for candidate in reducer_candidates:
        ratio = next(c for c in candidate["checks"] if c["key"] == "ratio")
        assert ratio["value"] > 0
        assert ratio["ok"] is True
        assert candidate["output_travel"] > 0
        assert candidate["motion"]["rest"]
        assert candidate["motion"]["end"]
        assert candidate["motion"]["rest"] != candidate["motion"]["end"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"width": 24},
        {"height": 501},
        {"x": 100},
        {"ratio": 2},
        {"span": 8},
    ],
)
def test_rejects_malformed_or_inconsistent_dimensions(overrides):
    values = {
        "kind": "guide",
        "axis": "y",
        "width": 100,
        "height": 100,
        "x": 45,
        "y": 50,
        "span": 30,
        "reach": 26,
        "length": 14,
        "stroke": 1,
        "ratio": 1,
        "tolerance": 5,
        "max_force": 30,
        "min_cross": 200,
        "min_z": 3,
        "max_drift": 0.1,
        "max_stress": 750,
    }
    values.update(overrides)
    with pytest.raises(ValidationError):
        Brief(**values)
