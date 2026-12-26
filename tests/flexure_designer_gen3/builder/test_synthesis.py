import math

import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.synthesis import (
    MotionRequest,
    _symmetry_key,
    optimize,
    optimize_many,
)


def _folded_request(ratio: float) -> MotionRequest:
    return MotionRequest(
        axis="y", width=130, height=52, stroke=1, ratio=ratio, tolerance=10,
        max_force=5, min_cross=5, min_z=0.5, max_drift=5, max_stress=750,
        input={"x": 39, "y": 19}, output={"x": 13, "y": 34},
        holes=[{"x": 5, "y": 5, "diameter": 3.2}],
    )


def _guide_request(**overrides) -> MotionRequest:
    data = {
        "axis": "y", "width": 100, "height": 100, "stroke": 1, "ratio": 1, "tolerance": 5,
        "max_force": 30, "min_cross": 200, "min_z": 3, "max_drift": 0.1, "max_stress": 750,
        "input": {"x": 45, "y": 50}, "output": {"x": 71, "y": 50},
    }
    return MotionRequest.model_validate({**data, **overrides})


def _assert_mechanisms(result, request):
    assert 1 <= len(result["candidates"]) <= 4
    assert result["tried"] > result["layouts_tried"] > 1
    assert result["candidates"][0]["status"] == "candidate"

    feasible_areas = [
        candidate["footprint_mm2"]
        for candidate in result["candidates"]
        if candidate["status"] == "candidate"
    ]
    assert feasible_areas == sorted(feasible_areas)
    assert all(c["status"] == "candidate" for c in result["candidates"][:len(feasible_areas)])

    seen = []
    for candidate in result["candidates"]:
        assert not candidate["verified"]
        points = candidate["points"]
        assert points["input"] == request.input.model_dump()
        assert points["output"] == request.output.model_dump()
        for key in ("a", "b"):
            assert all(value == round(value, 6) for value in points[key].values())
        comp = composition_from_dict(candidate["composition"])
        assert [(a.x_mm, a.y_mm) for a in comp.anchors] == [
            (points[key]["x"], points[key]["y"]) for key in ("a", "b", "input", "output")
        ]
        x0, y0, x1, y1 = composition_outline(comp).bounds
        assert candidate["footprint_mm2"] == pytest.approx((x1 - x0) * (y1 - y0))
        assert candidate["footprint_mm2"] < request.width * request.height
        assert [(h.x_mm, h.y_mm, h.diameter_mm) for h in comp.mounting_holes] == [
            (h.x, h.y, h.diameter) for h in request.holes
        ]
        for earlier in seen:
            assert any(
                math.dist(tuple(points[key].values()), tuple(earlier[key].values())) >= 2
                for key in ("a", "b")
            )
        seen.append(points)


@pytest.mark.parametrize("ratio", [10, 15])
def test_synthesizes_feasible_compact_folds_from_two_fixed_ports(ratio):
    request = _folded_request(ratio)
    result = optimize(request)
    _assert_mechanisms(result, request)
    assert "Folded" in result["candidates"][0]["layout"]
    assert sum(c["status"] == "candidate" for c in result["candidates"]) >= 2
    for candidate in result["candidates"]:
        if "Folded" in candidate["layout"]:
            points = candidate["points"]
            assert points["input"]["y"] - points["a"]["y"] == 6
            assert points["b"]["y"] - points["output"]["y"] == 4


def test_synthesizes_straight_reducer_for_distant_ports():
    request = MotionRequest.model_validate({
        **_folded_request(10).model_dump(),
        "width": 250,
        "height": 70,
        "input": {"x": 18.7, "y": 30},
        "output": {"x": 218, "y": 45},
    })
    result = optimize(request)
    _assert_mechanisms(result, request)
    assert "Straight" in result["candidates"][0]["layout"]


def test_shared_search_skips_infeasible_option_and_finds_a_guide():
    invalid = _guide_request(output={"x": 71, "y": 51})
    request = _guide_request()
    result = optimize_many([invalid, request])
    _assert_mechanisms(result, request)
    assert result["candidates"][0]["layout"] == "Compound guide"


def test_guide_symmetry_accounts_for_reflection_and_mount_order():
    comp = {"envelope": {"width_mm": 100, "height_mm": 100}, "mounting_holes": []}
    candidate = {
        "composition": comp,
        "layout": "Compound guide",
        "points": {
            "a": {"x": 45, "y": 65}, "b": {"x": 45, "y": 35},
            "input": {"x": 45, "y": 50}, "output": {"x": 71, "y": 50},
        },
    }
    reflected = {
        **candidate,
        "points": {
            "a": {"x": 55, "y": 35}, "b": {"x": 55, "y": 65},
            "input": {"x": 55, "y": 50}, "output": {"x": 29, "y": 50},
        },
    }
    assert _symmetry_key(candidate) == _symmetry_key(reflected)
    comp["mounting_holes"] = [{"x_mm": 5, "y_mm": 5, "diameter_mm": 3.2}]
    assert _symmetry_key(reflected) is None


@pytest.mark.parametrize("key", ["points", "kind", "a", "b"])
def test_motion_request_accepts_no_supplied_supports_or_topology(key):
    with pytest.raises(ValidationError, match=key):
        MotionRequest.model_validate({**_guide_request().model_dump(), key: {}})


def test_fdm_search_starts_above_the_process_minimum():
    request = _guide_request(material_id="petg", process="fdm", stock_depth_mm=3, max_stress=23)
    result = optimize_many([request])
    assert result["candidates"]
    for row in result["candidates"]:
        assert row["thickness"] >= 0.8
        assert row["stock"]["material_id"] == "petg"
