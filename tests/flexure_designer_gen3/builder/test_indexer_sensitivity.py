import json

import pytest

from flexure_designer_gen3.builder import indexer
from flexure_designer_gen3.builder.indexer_sensitivity import sensitivity


def test_uniform_width_error_resolves_new_force_stress_and_hold(monkeypatch):
    nominal = indexer.size(indexer.Request())
    request = indexer.Request(geometry=nominal)
    solved = []
    solve = indexer.solve

    def observe(geometry, brief, segments):
        solved.append((geometry, brief, segments))
        return solve(geometry, brief, segments)

    monkeypatch.setattr(indexer, "solve", observe)
    result = sensitivity(request, 0.015)
    json.dumps(result, allow_nan=False)
    thin, thick = result["rows"]
    assert [thin["delta_mm"], thick["delta_mm"]] == [-0.015, 0.015]
    assert thin["blade_t_mm"] == pytest.approx(nominal.blade_t_mm - 0.015)
    assert thick["blade_t_mm"] == pytest.approx(nominal.blade_t_mm + 0.015)
    assert solved == [
        (nominal.model_copy(update={"blade_t_mm": row["blade_t_mm"]}), request.brief, 16)
        for row in result["rows"]
    ]
    assert thin["effort_n"] == pytest.approx(7.05, abs=0.1)
    assert thick["effort_n"] == pytest.approx(9.06, abs=0.1)
    assert thin["hold_n"] < thick["hold_n"]
    assert thin["pitch_mm"] > thick["pitch_mm"]
    assert thin["stress_mpa"] < request.brief.stress_mpa < thick["stress_mpa"]
    assert thin["passed"] and not thick["passed"] and not result["passed"]
    assert "stress exceeds the limit" in thick["reason"]


def test_retains_solved_metrics_for_stock_width_and_clearance_misses():
    nominal = indexer.size(indexer.Request())
    request = indexer.Request(
        geometry=nominal,
        brief=indexer.Brief(
            min_leaf_mm=nominal.blade_t_mm,
            width_mm=100.0,
            clearance_mm=2.0,
        ),
    )
    result = sensitivity(request, 0.001)
    assert not result["passed"]
    for row in result["rows"]:
        assert row["effort_n"] > 0
        assert "mm of sheet" in row["reason"]
        assert "within the required gap" in row["reason"]
    assert "below the requested minimum" in result["rows"][0]["reason"]


def test_unsupported_leaf_width_keeps_one_unresolved_row():
    nominal = indexer.size(indexer.Request()).model_copy(update={"blade_t_mm": 0.16})
    result = sensitivity(indexer.Request(geometry=nominal), 0.1)
    thin, thick = result["rows"]
    assert thin["blade_t_mm"] == pytest.approx(0.06)
    assert not thin["passed"]
    assert "outside the reduced beam model's range" in thin["reason"]
    assert all(thin[key] is None for key in ("pitch_mm", "effort_n", "hold_n", "stress_mpa"))
    assert thick["effort_n"] > 0
    assert not result["passed"]


@pytest.mark.parametrize("error", [-0.015, 0.0, 0.0009, 0.1001, float("inf"), float("nan")])
def test_rejects_width_errors_outside_the_supported_interval(error):
    with pytest.raises(ValueError, match="between 0.001 and 0.100 mm"):
        sensitivity(indexer.Request(), error)
