import pytest
from pydantic import ValidationError
from shapely import box

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.freeform_seed import evaluate
from flexure_designer_gen3.builder.interface_points import PointBrief, search

_ROLES = ("a", "b", "input", "output")
_GUIDE = ((45, 65), (45, 35), (45, 50), (71, 50))
_FOLDED = ((109, 13), (69, 38), (39, 19), (13, 34))


def _brief(coords=_GUIDE, **overrides):
    points = {
        role: {"x": x, "y": y, "mode": "fixed"} for role, (x, y) in zip(_ROLES, coords, strict=True)
    }
    return {
        "width": 100,
        "height": 100,
        "stroke": 1,
        "ratio": 1,
        "points": points,
        **overrides,
    }


def _solution(candidate, axis, stroke):
    c = composition_from_dict(candidate["composition"])
    assert [a.role for a in c.anchors] == ["mount", "mount", "input", "output"]
    assert c.anchors[2].force_axis == c.anchors[3].motion_axis == axis
    assert c.anchors[2].max_stroke_mm == stroke
    assert [(a.x_mm, a.y_mm) for a in c.anchors] == [
        (candidate["points"][role]["x"], candidate["points"][role]["y"]) for role in _ROLES
    ]
    assert candidate["path"].startswith("M") and candidate["path"].endswith("Z")
    actual = evaluate(c, stroke)
    for name in ("ratio", "travel_mm", "force", "stress", "drift"):
        assert candidate["metrics"][name] == pytest.approx(actual[name])
    return c


@pytest.mark.parametrize(
    ("spec", "family"),
    [
        (_brief(), "Compound guide"),
        (_brief(_FOLDED, width=130, height=52, ratio=15), "Folded two-lever reducer"),
    ],
)
def test_synthesizes_working_native_parts_around_four_fixed_interfaces(spec, family):
    req = PointBrief.model_validate(spec)
    result = search(req)
    assert result["tried"] > result["layouts_tried"] == 1
    best = result["candidates"][0]
    assert best["name"] == family
    assert best["failed"] == []
    assert best["points"] == {
        role: {"x": point["x"], "y": point["y"]} for role, point in spec["points"].items()
    }
    assert best["metrics"]["ratio"] == pytest.approx(req.ratio, rel=req.tolerance / 100)
    _solution(best, req.axis, req.stroke)


def test_rotated_guide_moves_bounded_port_without_violating_keepout():
    coords = [(y, 100 - x) for x, y in _GUIDE]
    spec = _brief(coords, axis="x", keepouts=[{"x": 49, "y": 53, "width": 2, "height": 1}])
    spec["points"]["input"].update(x=51, mode="bounded", dx=1, dy=6)
    req = PointBrief.model_validate(spec)
    result = search(req)
    zone = box(49, 53, 51, 54)
    assert result["candidates"]
    for row in result["candidates"]:
        assert row["points"]["input"]["x"] == 50
        assert 49 <= row["points"]["input"]["y"] < 53
        for role in ("a", "b", "output"):
            assert row["points"][role] == {
                "x": spec["points"][role]["x"],
                "y": spec["points"][role]["y"],
            }
        assert not composition_outline(_solution(row, "x", req.stroke)).intersects(zone)


def test_free_mounts_and_bounded_output_connect_fixed_input():
    spec = _brief(_FOLDED, width=130, height=52, ratio=15)
    for role in ("a", "b"):
        spec["points"][role].update(x=40, y=20, mode="free")
    spec["points"]["output"].update(x=14, mode="bounded", dx=2, dy=0)
    req = PointBrief.model_validate(spec)
    result = search(req)
    assert result["layouts_tried"] > 1
    best = result["candidates"][0]
    assert best["failed"] == []
    assert best["points"]["a"] != {"x": 40, "y": 20}
    assert best["points"]["b"] != {"x": 40, "y": 20}
    assert best["points"]["input"] == {"x": 39, "y": 19}
    assert 12 <= best["points"]["output"]["x"] <= 16
    assert best["points"]["output"]["y"] == 34
    _solution(best, "y", req.stroke)


def test_fully_free_reducer_can_start_from_coincident_points():
    spec = _brief(((50, 50),) * 4, ratio=15, stroke=0.2)
    for point in spec["points"].values():
        point["mode"] = "free"
    req = PointBrief.model_validate(spec)
    best = search(req)["candidates"][0]
    assert best["failed"] == []
    assert len({(p["x"], p["y"]) for p in best["points"].values()}) == 4
    _solution(best, req.axis, req.stroke)


def test_rejects_fixed_layout_when_only_the_rendered_platform_meets_keepout():
    req = PointBrief.model_validate(
        _brief(
            keepouts=[{"x": 60, "y": 49, "width": 2, "height": 2}],
        )
    )
    result = search(req)
    assert result["candidates"] == []
    assert "outline or an interface meets a keep-out" in " ".join(result["notes"])


def test_preserves_mounting_holes_and_rejects_platform_conflicts():
    valid = PointBrief.model_validate(_brief(holes=[{"x": 5, "y": 7, "diameter": 3.2}]))
    c = _solution(search(valid)["candidates"][0], "y", valid.stroke)
    assert [(h.x_mm, h.y_mm, h.diameter_mm) for h in c.mounting_holes] == [(5, 7, 3.2)]

    blocked = PointBrief.model_validate(_brief(holes=[{"x": 60, "y": 50, "diameter": 3.2}]))
    result = search(blocked)
    assert result["candidates"] == []
    assert "meets a mounting hole" in " ".join(result["notes"])


def test_reports_fixed_interface_and_performance_failures_separately():
    misplaced = PointBrief.model_validate(_brief((*_GUIDE[:2], (45, 51), _GUIDE[-1])))
    result = search(misplaced)
    assert result["candidates"] == []
    assert "perpendicular bisector" in " ".join(result["notes"])

    too_stiff = PointBrief.model_validate(_brief(min_z=1e8))
    result = search(too_stiff)
    assert "Z / Y stiffness" in result["candidates"][0]["failed"]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"dx": -0.01}, "points.a.dx"),
        ({"x": 101}, "Mount A must lie within"),
        ({"mode": "tolerant"}, "points.a.mode"),
        ({"y": float("inf")}, "points.a.y"),
    ],
)
def test_point_validation(change, match):
    spec = _brief()
    spec["points"]["a"].update(change)
    with pytest.raises(ValidationError, match=match):
        PointBrief.model_validate(spec)


def test_keepouts_must_fit_the_specified_envelope():
    with pytest.raises(ValidationError, match="Keep-out 1 must fit"):
        PointBrief.model_validate(
            _brief(
                keepouts=[{"x": 90, "y": 5, "width": 11, "height": 10}],
            )
        )


def test_native_tuning_respects_transferred_keepouts():
    from flexure_designer_gen3.builder.freeform_tune import TuneRequest, tune

    req = PointBrief.model_validate(_brief())
    design = search(req)["candidates"][0]
    base = TuneRequest(
        composition=design["composition"],
        stroke=1,
        ratio=1,
        min_web=0.1,
        keepouts=[{"x": 40, "y": 30, "width": 40, "height": 40}],
    )
    with pytest.raises(ValueError, match="keep-out"):
        tune(base)


@pytest.mark.parametrize(
    "material,process,stress,floor", [("Al6061T6", "laser", 138, 0.6), ("pla", "fdm", 25, 0.8)]
)
def test_fixed_stock_survives_interface_search(material, process, stress, floor):
    spec = PointBrief(
        **_brief(material_id=material, process=process, stock_depth_mm=3, max_stress=stress)
    )
    results = search(spec)["candidates"]
    assert results
    for candidate in results:
        comp = _solution(candidate, "y", 1)
        for module in comp.modules:
            if module.module_id == "fixed_guided_blade":
                assert module.parameters["material"] == material
                assert module.parameters["out_of_plane_thickness_mm"] == 3
                assert module.parameters["thickness_mm"] >= floor
