"""Experimental guided toggle studies, including real forward replays."""

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.server import app

client = TestClient(app)
URL = "/api/builder/force-design"
LATCH = {"kind": "latch", "spacing_mm": 6, "spacing_tol_mm": 0.3, "force_n": 100, "tolerance_n": 5}
CLAMP = {"kind": "clamp", "start_mm": 1, "end_mm": 2, "force_n": 100, "tolerance_n": 5}
REFERENCE = {"span_mm": 60, "rise_mm": 4, "blade_t_mm": 0.5, "spring_n_mm": 0}


def solve(goal, geometry=None):
    response = client.post(URL, json={"goal": goal, "geometry": geometry})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(scope="module")
def clamp():
    return solve(CLAMP)


@pytest.fixture(scope="module")
def latch():
    return solve(LATCH)


def test_latch_lands_at_zero_load_after_first_limit(latch):
    assert latch["passed"] and latch["refinement"]["passed"]
    assert latch["evaluated"] > 1
    assert len(latch["shapes"]) == 2
    for m in (latch["metrics"], latch["refinement"]["metrics"]):
        assert m["stable_rest"] and m["stable_second"] and m["reachable"]
        assert m["spacing_mm"] == pytest.approx(6, abs=0.03)
        assert m["peak_n"] == pytest.approx(100, abs=0.5)
    assert abs(latch["curve"][-1][1]) < 1e-5
    assert min(f for x, f in latch["curve"]) < -1
    assert max(f for x, f in latch["curve"]) == latch["metrics"]["peak_n"]


def test_clamp_band_includes_interior_extrema_and_bare_toggle(clamp):
    assert clamp["passed"] and clamp["refinement"]["passed"]
    assert clamp["refinement"]["segments"] == 32
    assert clamp["metrics"]["baseline_worst_n"] > 80
    k = clamp["geometry"]["spring_n_mm"]
    assert 40 < k < 42
    for (x, f), (u, bare) in zip(clamp["curve"], clamp["baseline"], strict=True):
        assert x == u and f == pytest.approx(bare + k * x)
    # Both endpoints would meet a 1 N band. The actual interior peak fails.
    by_x = dict(clamp["curve"])
    assert all(abs(by_x[x] - 100) < 1 for x in (1, 2))
    tight = solve({**CLAMP, "tolerance_n": 1}, clamp["geometry"])
    assert not tight["passed"]
    assert 1 < tight["metrics"]["worst_mm"] < 2
    assert tight["metrics"]["worst_n"] == pytest.approx(1.37, abs=0.01)
    assert "band" in tight["reason"]


def test_refinement_can_overturn_a_coarse_pass(clamp):
    result = solve({**CLAMP, "tolerance_n": 1.5}, clamp["geometry"])
    assert result["metrics"]["worst_n"] < 1.5 < result["refinement"]["metrics"]["worst_n"]
    assert not result["passed"] and "mesh" in result["reason"]


def test_replay_does_not_optimize_or_refit(latch, clamp):
    for result in (latch, clamp):
        assert result["evaluated"] > 1
        replay = solve(result["goal"], result["geometry"])
        assert replay["evaluated"] == 1
        for key in ("curve", "baseline", "geometry", "passed", "refinement", "shapes"):
            assert replay[key] == result[key]
    changed = solve({**CLAMP, "force_n": 200}, clamp["geometry"])
    assert not changed["passed"] and changed["curve"] == clamp["curve"]


@pytest.mark.parametrize("rise", [4, 7])
def test_guided_second_state_alone_is_insufficient(rise):
    result = solve(LATCH, {**REFERENCE, "rise_mm": rise})
    m = result["metrics"]
    assert m["stable_rest"] and m["stable_second"]
    assert not m["reachable"] and not result["passed"]
    assert "before the force peak" in result["reason"]


def test_held_instability_prevents_a_clamp_pass_even_inside_a_wide_band():
    result = solve({**CLAMP, "tolerance_n": 100}, REFERENCE)
    assert result["metrics"]["worst_n"] < 100
    assert not result["passed"] and not result["metrics"]["reachable"]


def test_unmet_targets_keep_their_evidence():
    latch = solve({**LATCH, "spacing_mm": 29})
    assert not latch["passed"] and latch["metrics"]["spacing_error_mm"] > 10
    clamp = solve({**CLAMP, "start_mm": 0})
    assert not clamp["passed"] and clamp["metrics"]["worst_n"] >= 100
    assert clamp["curve"][0] == pytest.approx([0, 0])


@pytest.mark.parametrize(
    "body",
    [
        {"goal": {**CLAMP, "start_mm": 2}},
        {"goal": {**LATCH, "spacing_tol_mm": 0}},
        {"goal": {**LATCH, "force_n": "100"}},
        {"goal": LATCH, "geometry": {**REFERENCE, "spring_n_mm": 4}},
        {"goal": CLAMP, "geometry": {**REFERENCE, "rise_mm": 0.25}},
        {"goal": CLAMP, "geometry": {**REFERENCE, "span_mm": 0}},
        {"goal": LATCH, "passed": True},
    ],
)
def test_invalid_requests_never_pass(body):
    response = client.post(URL, json=body)
    assert response.status_code == 422
    assert response.json()["detail"]
