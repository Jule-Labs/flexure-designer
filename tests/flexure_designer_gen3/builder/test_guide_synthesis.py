import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder import guide_synthesis as gs
from flexure_designer_gen3.builder.composition import composition_from_dict

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/guide-linear.target.json"


def target(**changes):
    return gs.ForceTarget.model_validate({**json.loads(EXAMPLE.read_text()), **changes})


def test_recover_non_nominal_guide_and_report_disagreement():
    result = gs.search(target(), widths_mm=[0.6, 0.5])
    json.dumps(result, allow_nan=False)
    first, best = result["attempts"]
    assert first["width_mm"] == 0.5
    assert "tolerance" in first["score"]["unmet"][0]
    assert result["closest_miss"] is None
    assert result["ranked_widths_mm"] == [0.6]
    assert gs.widths(composition_from_dict(result["selected"])) == {
        "left_blade": 0.6,
        "right_blade": 0.6,
    }
    check = result["verification"]
    assert check["finer"]["n_points"] == 2 * best["n_points"]
    assert check["branch_changed"] is False
    assert check["eligibility_changed"] is False
    assert abs(check["peak_delta_n"]) < 0.001
    ref = check["linear_reference"]
    assert ref["force_n"] == pytest.approx(7.68)
    assert ref["within_band"] is False
    assert ref["max_error_input_mm"] == pytest.approx(0.1)
    assert ref["tightest_margin"]["margin_n"] == pytest.approx(-0.01)
    assert ref["fine_minus_linear_n"] == pytest.approx(-0.033, abs=0.005)


@pytest.mark.parametrize("delta, expected", [(0, 0.05), (1e-10, 0.1)])
def test_first_extremum_survives_subtraction_roundoff(delta, expected):
    curve = target(points=[
        {"input_mm": 0, "force_n": 0, "tolerance_n": 0.03},
        {"input_mm": 0.05, "force_n": 3.821, "tolerance_n": 0.03},
        {"input_mm": 0.1, "force_n": 7.661 - delta, "tolerance_n": 0.03},
    ])
    ref = gs.search(curve, widths_mm=[0.6])["verification"]["linear_reference"]
    assert ref["max_error_input_mm"] == expected
    assert ref["tightest_margin"]["input_mm"] == expected
    assert ref["tightest_margin"]["margin_n"] == pytest.approx(0.011 - delta)
    assert ref["within_band"] is True


def test_variable_band_has_different_error_and_margin_locations():
    # The 0.6 mm blades give 76.8 N/mm. Clip the last segment in half.
    comp = gs.resized(gs.get_example("parallel_guide"), {"left_blade": 0.6, "right_blade": 0.6})
    curve = target(
        interval_mm=[0, 0.075],
        points=[
            {"input_mm": 0, "force_n": 0, "tolerance_n": 0.1},
            {"input_mm": 0.05, "force_n": 3.74, "tolerance_n": 0.05},
            {"input_mm": 0.1, "force_n": 7.28, "tolerance_n": 0.8},
        ],
    )
    ref = gs._reference_band(comp, curve)
    assert ref["max_error_input_mm"] == 0.075
    assert ref["max_error_n"] == pytest.approx(0.25)
    assert ref["within_band"] is False
    assert ref["tightest_margin"] == pytest.approx({
        "input_mm": 0.05,
        "reference_force_n": 3.84,
        "target_force_n": 3.74,
        "tolerance_n": 0.05,
        "margin_n": -0.05,
    })


def test_reference_reports_only_error_without_a_band():
    curve = target(points=[{"input_mm": 0, "force_n": 0}, {"input_mm": 0.1, "force_n": 0}])
    ref = gs._reference_band(gs.get_example("parallel_guide"), curve)
    assert ref["max_error_input_mm"] == 0.1
    assert ref["tightest_margin"] is ref["within_band"] is None


def test_locked_width_cannot_reach_target():
    result = gs.search(target(), widths_mm=[0.5])
    assert result["selected"] is result["verification"] is None
    assert result["alternatives"] == []
    assert result["bounds_mm"] == [0.5, 0.5]
    assert "1 passed it but missed" in result["failure"]
    miss = result["closest_miss"]
    assert miss["width_mm"] == 0.5
    assert miss["input_mm"] == pytest.approx(0.1)
    assert miss["force_n"] == pytest.approx(4.429, abs=0.005)
    assert miss["excess_n"] == pytest.approx(7.63 - miss["force_n"])


def test_replay_budget_and_reject_short_interval(monkeypatch):
    def short(*args, **kwargs):
        return {
            "ok": True,
            "ended": "stroke",
            "direction": 1,
            "step_check": {"status": "ok"},
            "points": [{"input_mm": 0, "force_n": 0}, {"input_mm": 0.05, "force_n": 3.825}],
        }

    monkeypatch.setattr(gs, "force_displacement_curve", short)
    result = gs.search(target(), budget=2, seed=3)
    assert result == gs.search(target(), budget=2, seed=3)
    assert len(result["attempts"]) == 2
    assert result["closest_miss"] is None
    assert "3 widths remain untried" in result["failure"]
    assert "cover" in result["attempts"][0]["score"]["unmet"][0]


def test_finer_failure_does_not_replace_search_result(monkeypatch):
    def trace(*args, n_points, **kwargs):
        if n_points == 20:
            return {"ok": False, "reason": "solver stopped"}
        return {
            "ok": True,
            "ended": "stroke",
            "direction": 1,
            "step_check": {"status": "ok"},
            "peak_force_n": 7.65,
            "points": [{"input_mm": 0, "force_n": 0}, {"input_mm": 0.1, "force_n": 7.65}],
        }

    monkeypatch.setattr(gs, "force_displacement_curve", trace)
    result = gs.search(target(), widths_mm=[0.6])
    assert result["closest_miss"] is None
    assert result["ranked_widths_mm"] == [0.6]
    check = result["verification"]
    assert check["eligibility_changed"]
    assert check["reference_unavailable"]
    assert check["peak_delta_n"] is check["branch_changed"] is None
    assert check["finer"]["score"]["unmet"] == ["solver stopped"]
    blocked = gs.search(target(), widths_mm=[0.1])
    assert blocked["attempts"][0]["score"]["eligible"]
    assert not blocked["ranked_widths_mm"]


@pytest.mark.parametrize(
    "options",
    [
        {"verify_top": 0},
        {"verify_top": True},
        {"verify_top": 1.5},
        {"budget": 0},
        {"widths_mm": []},
        {"widths_mm": [float("nan")]},
    ],
)
def test_bad_options(options):
    with pytest.raises(ValueError):
        gs.search(target(), **options)


def test_shortlist_keeps_search_winner_despite_reference_disagreement():
    result = gs.search(target(), widths_mm=[0.6, 0.5997, 0.5], verify_top=5)
    assert result["ranked_widths_mm"] == [0.6, 0.5997]
    assert len(result["attempts"]) == 3
    assert result["verification"]["linear_reference"]["within_band"] is False
    assert set(gs.widths(composition_from_dict(result["selected"])).values()) == {0.6}
    (other,) = result["alternatives"]
    assert other["rank"] == 2 and other["width_mm"] == 0.5997
    assert set(gs.widths(composition_from_dict(other["composition"])).values()) == {0.5997}
    assert other["verification"]["linear_reference"]["within_band"] is True
    assert other["verification"]["finer"]["eligible"]
    json.dumps(result, allow_nan=False)


def test_failed_finer_trace_does_not_stop_or_reorder_shortlist(monkeypatch):
    def trace(comp, *, n_points, **kwargs):
        width = gs.widths(comp)["left_blade"]
        if n_points == 20 and width == 0.5:
            return {"ok": False, "reason": "solver stopped"}
        return {
            "ok": True,
            "ended": "stroke",
            "direction": 1,
            "step_check": {"status": "ok"},
            "peak_force_n": 7.65,
            "points": [{"input_mm": 0, "force_n": 0}, {"input_mm": 0.1, "force_n": 7.65}],
        }

    monkeypatch.setattr(gs, "force_displacement_curve", trace)
    widths = [0.5, 0.55, 0.6]
    default = gs.search(target(), widths_mm=widths)
    result = gs.search(target(), widths_mm=widths, verify_top=2)
    assert default["alternatives"] == []
    for key in ("attempts", "selected", "verification", "ranked_widths_mm"):
        assert default[key] == result[key]
    assert result["verification"]["reference_unavailable"]
    assert result["ranked_widths_mm"] == widths
    (other,) = result["alternatives"]
    assert other["width_mm"] == 0.55
    assert other["verification"]["linear_reference"] is not None


def test_closest_miss_requires_clean_trace_and_gate(monkeypatch):
    def trace(comp, **kwargs):
        width = gs.widths(comp)["left_blade"]
        return {
            "ok": True,
            "direction": 1,
            "ended": "stroke",
            "step_check": {"status": "inconclusive" if width == 0.5 else "ok"},
            "points": [
                {"input_mm": 0, "force_n": 0},
                {"input_mm": 0.1, "force_n": 7.7 if width <= 0.5 else 8.0},
            ],
        }

    monkeypatch.setattr(gs, "force_displacement_curve", trace)
    result = gs.search(target(), widths_mm=[0.1, 0.5, 0.55, 0.6])
    attempts = {a["width_mm"]: a for a in result["attempts"]}
    assert not attempts[0.1]["gate"]["passed"]
    assert len(attempts[0.5]["score"]["unmet"]) == 2
    assert result["closest_miss"]["width_mm"] == 0.55
    assert result["closest_miss"]["excess_n"] == pytest.approx(0.33)
    assert result["selected"] is result["verification"] is None
