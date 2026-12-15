"""Contract tests for the contour search, its decisions and drawing handoff."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder import stage_check, stage_fea
from flexure_designer_gen3.builder.stage_drawing import drawing_bytes
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_optimize import StockVariant, optimize
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted, world_polygon
from flexure_designer_gen3.server import app

SPEC = StageSpec(
    height=60,
    family="inclined",
    drive="piezo",
    stack_length=30,
    stroke=0.02,
    ratio=1 / 3,
    max_force=100,
    max_spread=25,
    max_stack_side=2,
    max_seat_skew=1,
    pair_path="crank",
    crank_direction="auto",
    pair_seats="guided",
    orientation="explore",
    min_rotation=1500,
)
SOURCE = Pattern(
    "crank",
    45,
    0.967,
    split=6.481,
    reach=3,
    hinge=0.35,
    link=0.2,
    coupler=0.2,
    stack_angle=60,
    seat_span=7,
    output_web=0.2,
    output_arm=20.61,
    outward=True,
)


def _fake_solve(spec, pattern, profile, screen_only):
    # Thicker necks help rotation and spread but require more actuator force.
    width = max(0.2, profile.waist_floor)
    return {
        "converged": not screen_only,
        "failed": [],
        "plate": {
            "rotation": 10000 * width,
            "force": width * 30 + 1 / profile.neck_fraction,
            "spread": 3 / width,
            "cross": 30,
            "ratio": spec.ratio,
            "neck_stress": 160,
            "drift": 0,
            "tilt": 0,
            "bow": 0.4,
            "seat_skew": 0.2,
        },
    }


def _result(solve, objective="rotation", kerf=0.25):
    events = list(optimize(SPEC, SOURCE, kerf, objective, solve=solve))
    assert all("progress" in e for e in events[:-1])
    return events[-1]["result"]


@pytest.mark.parametrize("objective", ["rotation", "spread", "force"])
def test_profile_objectives_and_refinement(objective):
    calls = []

    def solve(spec, pattern, profile, screen_only):
        calls.append((pattern, profile, screen_only))
        return _fake_solve(spec, pattern, profile, screen_only)

    result = _result(solve, objective)
    assert result["tried"] == 10
    assert result["screened"] == sum(quick for _, _, quick in calls)
    assert any(p.stack_angle != SOURCE.stack_angle for p, _, _ in calls)
    assert len(result["options"]) == 3
    assert all(option["check"]["converged"] for option in result["options"])
    assert result["recommended"] in (1, 2)
    best = result["options"][result["recommended"]]
    variant = StockVariant.model_validate(best["variant"])
    assert (variant.apply(SPEC, SOURCE), variant.profile, False) in calls
    assert best["min_web"] == (0.2 if objective == "force" else 0.495)
    if objective == "rotation":
        assert (
            result["options"][2]["check"]["plate"]["force"] <= 0.8 * best["check"]["plate"]["force"]
        )


def test_inconclusive_and_failed_finalists_cannot_displace_standard():
    def solve(spec, pattern, profile, screen_only):
        report = _fake_solve(spec, pattern, profile, screen_only)
        if not screen_only and profile != StockProfile():
            if profile.waist_floor > 0.47:
                report["converged"] = False
            else:
                report["failed"] = ["neck stress"]
        return report

    result = _result(solve)
    assert result["recommended"] == 0
    assert result["options"][1]["check"]["converged"] is False
    assert result["options"][2]["check"]["failed"] == ["neck stress"]


def test_unavailable_plate_never_substitutes_screening_result():
    def solve(spec, pattern, profile, screen_only):
        if screen_only:
            return _fake_solve(spec, pattern, profile, True)
        raise RuntimeError("mesh failed")

    result = _result(solve)
    assert result["recommended"] is None
    assert len(result["options"]) == 1
    assert result["options"][0]["error"] == "mesh failed"
    assert result["options"][0]["check"] is None


def test_wire_rejection_excludes_even_a_passing_solve():
    result = _result(_fake_solve, kerf=2)
    assert not result["options"][0]["eligible"]
    assert result["recommended"] is None
    assert result["screened"] == 0


def test_variants_validate_angle_constraints_and_parameters():
    variant = StockVariant(angle_delta=-2)
    assert variant.apply(SPEC, SOURCE).stack_angle == 58
    assert variant.apply(SPEC, Pattern("mirror", 30, 0.3, input_angle=5)).input_angle == 3
    for changes in ({"orientation": "fixed"}, {"orientation": "standard"}):
        with pytest.raises(ValueError):
            variant.apply(SPEC.model_copy(update=changes), SOURCE)
    with pytest.raises(ValueError):
        variant.apply(SPEC, replace(SOURCE, stack_angle=1))
    with pytest.raises(ValueError):
        variant.apply(SPEC, Pattern("guide", 30, 0.3))
    for payload in (
        {"angle_delta": 9},
        {"profile": {"gap": float("inf")}},
        {"polygon": []},
        {"angle_delta": "2"},
        {"profile": {"waist_floor": 0.9}},
    ):
        with pytest.raises(ValidationError):
            StockVariant.model_validate(payload)


def test_api_keeps_selected_shape_for_preview_export_analysis_and_edit(monkeypatch):
    client = TestClient(app)
    spec = SPEC.model_copy(update={"fixed": "right", "width": 60, "height": 130})
    monkeypatch.setitem(studio_routes._stage_patterns, (spec, "source"), SOURCE)
    calls = []

    def solve(spec, pattern, profile, screen_only=False):
        calls.append((pattern, profile, screen_only))
        return _fake_solve(spec, pattern, profile, screen_only)

    monkeypatch.setattr(studio_routes, "_stock_solve", solve)
    body = {"spec": spec.model_dump(), "id": "source"}
    url = "/api/stage/stock"
    response = client.post(url + "/optimize", json=dict(body, objective="rotation", kerf=0.25))
    assert response.headers["content-type"].startswith("application/x-ndjson")
    result = json.loads(response.text.splitlines()[-1])["result"]
    assert result["recommended"] == 1
    variant = StockVariant(
        profile=StockProfile(
            waist_floor=0.4, radius=0.18, gap=0.58, neck_fraction=0.12, center_width=3.7
        ),
        angle_delta=-2,
    )
    selected = dict(body, variant=variant.model_dump())
    preview = client.post(url, json=selected).json()
    base = client.post(url, json=body).json()
    assert preview["stacks"] != base["stacks"]
    assert preview["path"] != base["path"]
    assert preview["angle"] == 58 and preview["min_web"] == 0.4
    pattern = variant.apply(spec, SOURCE)
    layout = slotted(spec, build(spec, pattern), variant.profile)
    shape = world_polygon(spec, layout.polygon)
    assert client.post(url + "/svg", json=selected).content == drawing_bytes(shape, 0.25, "svg")
    assert client.post(url + "/check", json=dict(selected, kerf=0.25)).status_code == 200
    assert calls[-1] == (pattern, variant.profile, False)
    modules = client.post("/api/stage/primitives", json=dict(selected, stock=True)).json()[
        "composition"
    ]["modules"]
    blades = [
        module["parameters"]["thickness_mm"]
        for module in modules
        if module["module_id"] == "fixed_guided_blade"
    ]
    assert min(blades) == 0.4
    for endpoint in ("/check", "/svg", "/dxf", ""):
        assert (
            client.post(url + endpoint, json=dict(selected, variant={"radius": 0.1})).status_code
            == 422
        )
    assert client.post(url + "/optimize", json=dict(body, objective="bogus")).status_code == 422
    assert client.post(url + "/optimize", json=dict(body, id="unknown")).status_code == 409
    assert client.post("/api/stage/check", json=selected).status_code == 422


def test_neck_limit_uses_both_meshes_and_world_coordinates(monkeypatch):
    def analyze(*args, **kwargs):
        assert kwargs["web_profiles"]

        def level(stress):
            return {
                "travel": 0.06,
                "neck_stress": stress,
                "stress_xy": [3.0, 5.0],
                "input_mm": 0.02,
                "stacks": [{"force": 4, "face_side_um": 0.2}],
                "force": 4,
                "ratio": 1 / 3,
                "cross": 30,
                "rotation": 2000,
                "bow": 0.5,
                "tilt": 0,
                "drift": 0,
                "seat_skew": 0.3,
                "loads": [{"spread_um": 9}],
            }

        return dict(level(180), convergence={"coarse": level(205)}, converged=True)

    monkeypatch.setattr(stage_fea, "analyze", analyze)
    result = stage_check.check(
        SPEC.model_copy(update={"fixed": "top", "max_stress": 200}), SOURCE, stock=True
    )
    assert result["plate"]["stress_xy"] == [3, 55]
    assert set(result["failed"]) == {"neck stress", "neck stress mesh agreement"}


def test_single_stack_scales_stress_to_achieved_motion():
    report = {
        "compliance": 1 / SPEC.stack_k,
        "neck_stress": 300,
        "travel": 0.1,
        "force": 2,
        "tilt": 3,
        "bow": 0.1,
        "samples": [],
    }
    stage_check._stack_scale(report, SPEC)
    assert report["neck_stress"] == 150


def test_refined_threefold_profile_includes_neck_and_contact_checks():
    profile = StockProfile(
        waist_floor=0.4, radius=0.18, gap=0.58, neck_fraction=0.12, center_width=3.7
    )
    result = stage_check.isolated_check(SPEC, SOURCE, stock=True, profile=profile, timeout=240)
    assert result["converged"] and not result["failed"]
    plate = result["plate"]
    assert plate["rotation"] == pytest.approx(5976, rel=0.04)
    assert plate["travel_mm"] == pytest.approx(0.05884, rel=0.02)
    assert plate["neck_stress"] == pytest.approx(177, rel=0.10)
    assert plate["convergence"]["neck_stress_change"] <= 0.10
    assert 0 < plate["reverse_compression"] < 5


def test_stress_only_disagreement_uses_extra_mesh_when_enabled(monkeypatch):
    from shapely import box

    resolutions = []

    def solve_level(_polygon, spec, _anchors, _drive, _reaction, positions, *_args):
        across = spec.elements_across
        resolutions.append(across)
        return {
            "ratio": 1.0,
            "force": 1.0,
            "cross": 1.0,
            "travel": 0.1,
            "compliance": 0.1,
            "response_xx": 0.1,
            "response_yy": 0.1,
            "neck_stress": {4: 160, 7: 200, 10: 202}[across],
            "samples": [{"dx": 0, "dy": 0.1} for _ in positions],
            "mesh": {"triangles": int(across * 100), "boundary_split": True},
            "loads": [{"x": float(positions[1]), "spread_um": 0.5}],
        }

    monkeypatch.setattr(stage_fea, "_solve_level", solve_level)
    plate = stage_fea.analyze(
        box(0, 0, 10, 8),
        width=10,
        height=8,
        depth=3,
        drive=(5, 4),
        stroke=0.1,
        young=200_000,
        min_web=0.5,
        refine_on_disagreement=True,
        web_profiles=(((3, 4), (7, 4), 0.5, 0.5, 0),),
    )
    assert resolutions == [4, 7, 10]
    assert plate["convergence"]["coarse"]["neck_stress"] == 200
    assert plate["neck_stress"] == 202


def test_runner_up_replaces_tradeoff_on_refinement_failure():
    def solve(spec, pattern, profile, screen_only):
        report = _fake_solve(spec, pattern, profile, screen_only)
        if not screen_only and profile.waist_floor > 0.47:
            report["failed"] = ["neck stress"]
        return report

    result = _result(solve)
    assert result["recommended"] == 2
    assert result["options"][2]["min_web"] == 0.46
