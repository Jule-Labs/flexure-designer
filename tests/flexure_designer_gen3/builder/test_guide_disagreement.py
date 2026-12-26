"""Model disagreement over the selected interval of a synthetic guide trace."""

import math

import pytest

from flexure_designer_gen3.builder import guide_synthesis as gs


def _reference(monkeypatch, fine, *, branch=0):
    target = gs.ForceTarget(
        direction=1,
        branch=branch,
        interval_mm=(0.025, 0.075),
        points=({"input_mm": 0, "force_n": 0}, {"input_mm": 0.1, "force_n": 7.65}),
    )

    def trace(*args, n_points, **kwargs):
        # Each pair gives displacement and an offset from the independent linear model.
        samples = fine if n_points == 20 else [(0, 0), (0.09, 0), (0.01, 0), (0.1, 0)]
        return {
            "ok": True,
            "direction": 1,
            "ended": "stroke",
            "step_check": {"status": "ok"},
            "peak_force_n": max(76.8 * x + delta for x, delta in samples),
            "points": [{"input_mm": x, "force_n": 76.8 * x + delta} for x, delta in samples],
        }

    monkeypatch.setattr(gs, "force_displacement_curve", trace)
    report = gs.search(target, widths_mm=[0.6])
    assert report["ranked_widths_mm"] == [0.6]
    return report["verification"]["linear_reference"]


def test_endpoint_agreement_can_hide_interior_disagreement(monkeypatch):
    ref = _reference(monkeypatch, [(0, 0), (0.05, 1), (0.1, 0)])
    assert ref["fine_minus_linear_n"] == pytest.approx(0)
    diff = ref["curve_difference"]
    assert diff["covered_mm"] == [0.025, 0.075]
    assert diff["max_error_n"] == pytest.approx(1)
    # Clipping the triangular error leaves 0.5 N at both interval ends.
    assert diff["rms_error_n"] == pytest.approx(math.sqrt(7 / 12))
    assert not diff["unmet"]


def test_compare_only_the_requested_descending_branch(monkeypatch):
    ref = _reference(monkeypatch, [(0, 0), (0.09, 2), (0.01, 2), (0.1, 0)], branch=1)
    diff = ref["curve_difference"]
    assert diff["branch"] == 1
    assert diff["max_error_n"] == pytest.approx(2)
    assert diff["rms_error_n"] == pytest.approx(2)


def test_partial_fine_branch_cannot_supply_a_full_interval_error(monkeypatch):
    ref = _reference(monkeypatch, [(0, 0), (0.09, 0), (0.04, 0), (0.1, 0)], branch=1)
    diff = ref["curve_difference"]
    assert diff["covered_mm"] == [0.04, 0.075]
    assert diff["max_error_n"] is diff["rms_error_n"] is None
    assert any("cover" in note for note in diff["unmet"])
