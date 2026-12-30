"""Target force-curve requirements and score traces (issue #74)."""

import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.force_target import ForceTarget, score_trace


def make_target(points=None, **kwargs):
    return ForceTarget(
        direction=kwargs.pop("direction", 1),
        interval_mm=kwargs.pop("interval_mm", (0.0, 2.0)),
        points=points or [
            {"input_mm": 0.0, "force_n": 1.0},
            {"input_mm": 2.0, "force_n": 5.0},
        ],
        **kwargs,
    )


def make_trace(points, *, direction=1, **kwargs):
    return {"ok": True, "direction": direction, "points": points,
            "ended": "stroke", "step_check": {"status": "ok"}, **kwargs}


def points(*pairs):
    return [{"input_mm": x, "force_n": force} for x, force in pairs]


def test_exact_trace_is_eligible_with_zero_error():
    result = score_trace(make_target(), make_trace(points((0, 1), (1, 3), (2, 5))))
    assert result["eligible"] is True
    assert result["rms_error_n"] == pytest.approx(0)
    assert result["max_error_n"] == pytest.approx(0)
    assert result["covered_mm"] == pytest.approx((0, 2))
    assert result["unmet"] == []


def test_signed_force_is_preserved_and_wrong_sign_fails():
    target = make_target([{"input_mm": 0, "force_n": -1, "tolerance_n": 0.1},
                          {"input_mm": 2, "force_n": -5, "tolerance_n": 0.1}])
    good = score_trace(target, make_trace(points((0, -1), (2, -5))))
    bad = score_trace(target, make_trace(points((0, 1), (2, 5))))
    assert good["eligible"] is True
    assert bad["eligible"] is False
    assert bad["max_error_n"] == pytest.approx(10)


def test_direction_metadata_mismatch_is_unscored():
    result = score_trace(make_target(), make_trace(points((0, 1), (2, 5)), direction=-1))
    assert result["eligible"] is False
    assert result["rms_error_n"] is None
    assert result["max_error_n"] is None
    assert any("direction" in message.lower() for message in result["unmet"])


def test_offset_trace_reports_rms_and_maximum_error():
    result = score_trace(make_target(), make_trace(points((0, 2), (2, 6))))
    assert result["eligible"] is True  # No hard tolerance, so rank by error.
    assert result["rms_error_n"] == pytest.approx(1)
    assert result["max_error_n"] == pytest.approx(1)


def test_tolerance_is_checked_across_the_whole_interval():
    target = make_target([
        {"input_mm": 0, "force_n": 1, "tolerance_n": 0.25},
        {"input_mm": 2, "force_n": 5, "tolerance_n": 0.25},
    ])
    inside = score_trace(target, make_trace(points((0, 1.2), (2, 5.2))))
    outside = score_trace(target, make_trace(points((0, 1), (1, 4), (2, 5))))
    assert inside["eligible"] is True
    assert outside["eligible"] is False
    assert outside["max_error_n"] == pytest.approx(1)


def test_missing_or_truncated_interval_cannot_score_as_eligible():
    for trace_points in (points((0.5, 2), (1.5, 4)), points((0, 1), (1, 3))):
        result = score_trace(make_target(), make_trace(trace_points))
        assert result["eligible"] is False
        assert result["rms_error_n"] is None
        assert result["covered_mm"] is not None
        assert any("cover" in message.lower() or "interval" in message.lower()
                   for message in result["unmet"])


def test_folded_trace_requires_explicit_branch_and_reports_selection():
    folded = make_trace(points((0, 0), (1, 2), (2, 4), (1, 6), (0, 8)))
    ambiguous = score_trace(make_target(), folded)
    assert ambiguous["eligible"] is False
    assert any("branch" in message.lower() for message in ambiguous["unmet"])

    descending_target = make_target(
        [{"input_mm": 0, "force_n": 8}, {"input_mm": 2, "force_n": 4}],
        branch=1,
    )
    selected = score_trace(descending_target, folded)
    assert selected["branch"] == 1
    assert selected["eligible"] is True


def test_target_round_trips_json_with_units_and_branch():
    original = make_target(branch=0, displacement_unit="mm", force_unit="N")
    restored = ForceTarget.model_validate_json(original.model_dump_json())
    assert restored == original


@pytest.mark.parametrize("changes", [
    {"direction": 0},
    {"interval_mm": (1, 1)},
    {"interval_mm": (-1, 1)},
    {"points": [{"input_mm": 1, "force_n": 1}]},
    {"points": [{"input_mm": 0, "force_n": 1}, {"input_mm": 0, "force_n": 2}]},
    {"points": [{"input_mm": 1, "force_n": 1}, {"input_mm": 0, "force_n": 2}]},
    {"points": [{"input_mm": 0, "force_n": 1, "tolerance_n": 0},
                 {"input_mm": 2, "force_n": 2}]},
    {"points": [{"input_mm": 0, "force_n": 1, "tolerance_n": -1},
                 {"input_mm": 2, "force_n": 2, "tolerance_n": -1}]},
    {"points": [{"input_mm": 0, "force_n": float("nan")},
                 {"input_mm": 2, "force_n": 2}]},
    {"interval_mm": (0, 3)},
    {"branch": -1},
])
def test_invalid_target_definitions_are_rejected(changes):
    data = make_target().model_dump()
    data.update(changes)
    with pytest.raises(ValidationError):
        ForceTarget.model_validate(data)


def test_incomplete_solver_trace_is_ineligible_even_if_points_match():
    result = score_trace(make_target(), make_trace(points((0, 1), (2, 5)), ended="step_budget"))
    assert result["eligible"] is False
    assert any("complete" in message.lower() or "stroke" in message.lower()
               for message in result["unmet"])


def test_integrates_between_knots_and_clips_to_operating_interval():
    target = make_target(interval_mm=(0.5, 1.5))
    # Error varies linearly from -1 to +1 over the interval. Its mean square is 1/3.
    for samples in (points((0, -1), (2, 7)), points((0, -1), (1.25, 4), (2, 7))):
        score = score_trace(target, make_trace(samples))
        assert score["rms_error_n"] == pytest.approx((1 / 3) ** 0.5)
        assert score["max_error_n"] == pytest.approx(1)


def test_tolerance_interpolates_at_candidate_knots():
    target = make_target([{"input_mm": 0, "force_n": 1, "tolerance_n": 0},
                          {"input_mm": 2, "force_n": 5, "tolerance_n": 1}])
    for mid, accepted in [(3.5, True), (3.51, False)]:
        result = score_trace(target, make_trace(points((0, 1), (1, mid), (2, 5))))
        assert result["eligible"] is accepted


@pytest.mark.parametrize("status", ["changed", "inconclusive"])
def test_peak_uncertainty_prevents_ranking(status):
    trace = make_trace(points((0, 1), (2, 5)), step_check={"status": status})
    assert not score_trace(make_target(), trace)["eligible"]


@pytest.mark.parametrize("name", ["constant-force", "snap"])
def test_example_target_round_trip(name):
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "examples" / f"{name}.target.json"
    target = ForceTarget.model_validate_json(path.read_text())
    trace = make_trace(target.model_dump()["points"], direction=target.direction)
    assert score_trace(target, trace)["eligible"]


def test_freeform_route_scores_real_guide_and_rejects_bad_units():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.builder.examples import get_example
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    url = "/api/builder/force_curve"
    body = {"composition": composition_to_dict(get_example("parallel_guide")), "stroke_mm": 1,
            "n_points": 10}
    target = make_target(direction=-1, interval_mm=(0.1, 0.9)).model_dump()
    response = client.post(url, json={**body, "target": target})
    assert response.status_code == 200
    trace = response.json()
    assert trace["direction"] == -1
    assert trace["target_score"]["rms_error_n"] is not None
    target["force_unit"] = "lbf"
    assert client.post(url, json={**body, "target": target}).status_code == 422


def test_vertical_jump_does_not_silently_discard_starting_force():
    trace = make_trace(points((0, -3), (0, 1), (2, 5)))
    report = score_trace(make_target(), trace)
    assert report["branches_mm"] == [[0, 0], [0, 2]]
    assert not report["eligible"]
    assert not score_trace(make_target(branch=0), trace)["eligible"]
    assert score_trace(make_target(branch=1), trace)["eligible"]


@pytest.mark.parametrize("key", ["ended", "step_check", "direction", "ok"])
def test_missing_solver_metadata_cannot_qualify(key):
    trace = make_trace(points((0, 1), (2, 5)))
    del trace[key]
    assert not score_trace(make_target(), trace)["eligible"]


@pytest.mark.parametrize("invalid", [float("nan"), float("inf")])
def test_nonfinite_tolerance_is_rejected(invalid):
    with pytest.raises(ValidationError):
        make_target([{"input_mm": 0, "force_n": 1, "tolerance_n": invalid},
                     {"input_mm": 2, "force_n": 5, "tolerance_n": 0}])


def test_stroke_claim_must_match_last_sample_even_after_full_target_coverage():
    target = make_target(interval_mm=(0, 0.9))
    trace = make_trace(points((0, 1), (0.996025, 2.99205), (1, 3)), stroke_mm=1)
    assert score_trace(target, trace)["eligible"]
    trace["points"].pop()
    score = score_trace(target, trace)
    assert score["covered_mm"] == [0, 0.9]
    assert not score["eligible"]
    assert any("stroke" in reason for reason in score["unmet"])


@pytest.mark.parametrize("stroke", [True, None, "1", 0, -1, float("inf"), float("nan")])
def test_invalid_declared_stroke_cannot_confirm_completion(stroke):
    trace = make_trace(points((0, 1), (1, 3)), stroke_mm=stroke)
    assert not score_trace(make_target(interval_mm=(0, 1)), trace)["eligible"]


def test_tolerance_miss_uses_local_band_at_worst_violation():
    target = make_target([
        {"input_mm": 0, "force_n": 0, "tolerance_n": 1},
        {"input_mm": 1, "force_n": 2, "tolerance_n": 0.1},
        {"input_mm": 2, "force_n": 4, "tolerance_n": 1},
    ])
    result = score_trace(target, make_trace(points((0, 0), (2, 5.2))))
    assert result["max_error_n"] == pytest.approx(1.2)
    assert result["tolerance_miss"] == pytest.approx({
        "input_mm": 1, "force_n": 2.6, "target_n": 2, "tolerance_n": 0.1, "excess_n": 0.5,
    })
