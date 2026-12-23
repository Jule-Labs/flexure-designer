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
    assert ref["fine_minus_linear_n"] == pytest.approx(-0.033, abs=0.005)


def test_locked_width_cannot_reach_target():
    result = gs.search(target(), widths_mm=[0.5])
    assert result["selected"] is result["verification"] is None
    assert result["alternatives"] == []
    assert result["bounds_mm"] == [0.5, 0.5]
    assert "1 passed it but missed" in result["failure"]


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
