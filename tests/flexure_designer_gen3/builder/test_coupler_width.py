"""Issue #6: the reducer coupler width is a search variable with a manual lock.

The folded 15:1 Point design example (the Studio preset) is the reference case. The
values are beam-model predictions from the search's stroke-matched check, not measurements.
"""

import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.point_layout import COUPLER_WIDTHS_MM, default_coupler_mm
from flexure_designer_gen3.builder.studio import Brief, Selection, coupler_choices, restore, search

FOLDED_15 = {
    "kind": "auto", "axis": "y", "width": 130.0, "height": 52.0, "stroke": 1.0, "ratio": 15.0,
    "tolerance": 10.0, "max_force": 5.0, "min_cross": 5.0, "min_z": 0.5, "max_drift": 5.0,
    "max_stress": 750.0,
    "points": {"a": {"x": 109.0, "y": 13.0}, "b": {"x": 69.0, "y": 38.0},
               "input": {"x": 39.0, "y": 19.0}, "output": {"x": 13.0, "y": 34.0}},
}


def _coupler_t(selection: Selection) -> float:
    (coupler,) = (m for m in selection.build().modules if m.instance_id == "coupler")
    return coupler.parameters["thickness_mm"]


def _check(candidate, key):
    return next(row for row in candidate["checks"] if row["key"] == key)


def _selection(candidate, spec):
    return Selection(spec=spec, **{k: candidate[k] for k in ("thickness", "depth", "arm",
                                                             "coupler")})


@pytest.fixture(scope="module")
def optimized():
    spec = Brief(**FOLDED_15)
    return spec, search(spec)


def test_search_sizes_the_coupler_and_checks_it_against_the_process(optimized):
    spec, result = optimized
    assert coupler_choices(spec) == COUPLER_WIDTHS_MM
    candidates = result["candidates"]
    assert candidates and candidates[0]["status"] == "candidate"
    for candidate in candidates:
        assert candidate["coupler"] in COUPLER_WIDTHS_MM
        assert _coupler_t(_selection(candidate, spec)) == candidate["coupler"]
        row = _check(candidate, "coupler")
        assert (row["value"], row["op"], row["limit"], row["unit"], row["ok"]) == (
            candidate["coupler"], ">=", 0.35, "mm", True)
    # The search considered more than one coupler width (both appear in the shortlist).
    assert len({c["coupler"] for c in candidates}) > 1


def test_locked_coupler_is_used_for_every_candidate():
    spec = Brief(**FOLDED_15, coupler_mm=0.8)
    assert coupler_choices(spec) == (0.8,)
    candidates = search(spec)["candidates"]
    assert candidates
    for candidate in candidates:
        assert candidate["coupler"] == 0.8
        assert _coupler_t(_selection(candidate, spec)) == 0.8


def test_locked_coupler_below_the_process_minimum_fails():
    spec = Brief(**FOLDED_15, coupler_mm=0.3)
    best = search(spec)["candidates"][0]
    row = _check(best, "coupler")
    assert row["value"] == 0.3 and row["limit"] == 0.35 and row["ok"] is False
    assert best["status"] == "fails"
    assert any("Coupler width is 0.3 mm, below the 0.35 mm Wire EDM floor." in n
               for n in best["notes"])


def test_laser_search_never_offers_a_coupler_below_its_floor():
    spec = Brief(**FOLDED_15, process="laser")
    assert coupler_choices(spec) == (0.6, 0.8, 1.0)
    for candidate in search(spec)["candidates"]:
        assert candidate["coupler"] >= 0.6
        assert _check(candidate, "coupler")["limit"] == 0.6


@pytest.mark.parametrize("process, thickness, expected", [
    ("wire_edm", 0.5, 0.4), ("laser", 0.6, 0.6), ("laser", 0.8, 0.8),
])
def test_saved_size_without_a_coupler_restores_the_earlier_width(process, thickness, expected):
    spec = Brief(**FOLDED_15, process=process)
    old = Selection(spec=spec, thickness=thickness, depth=3.0, arm=3.82)
    assert default_coupler_mm(thickness, process == "laser") == expected
    assert old.coupler_width == expected and _coupler_t(old) == expected
    (candidate,) = restore(old)["candidates"]
    assert candidate["coupler"] == expected
    explicit = Selection(spec=spec, thickness=thickness, depth=3.0, arm=3.82, coupler=expected)
    assert candidate["path"] == restore(explicit)["candidates"][0]["path"]


def test_guide_has_no_coupler():
    guide = dict(FOLDED_15, ratio=1.0, width=100.0, height=100.0, points={
        "a": {"x": 45.0, "y": 65.0}, "b": {"x": 45.0, "y": 35.0},
        "input": {"x": 45.0, "y": 50.0}, "output": {"x": 71.0, "y": 50.0}})
    with pytest.raises(ValidationError, match="A guide has no coupler"):
        Brief(**guide, coupler_mm=0.5)
    spec = Brief(**guide)
    with pytest.raises(ValidationError, match="A guide has no coupler"):
        Selection(spec=spec, thickness=0.5, depth=3.0, coupler=0.5)
    assert Selection(spec=spec, thickness=0.5, depth=3.0).coupler_width is None


def test_selected_coupler_must_match_the_lock():
    spec = Brief(**FOLDED_15, coupler_mm=0.6)
    with pytest.raises(ValidationError, match="differs from the locked coupler width"):
        Selection(spec=spec, thickness=0.5, depth=3.0, arm=3.82, coupler=0.8)
    assert Selection(spec=spec, thickness=0.5, depth=3.0, arm=3.82).coupler_width == 0.6
    with pytest.raises(ValidationError):
        Brief(**FOLDED_15, coupler_mm=0.1)


def test_printed_reducer_uses_fdm_coupler_floor_unless_locked():
    spec = Brief(**dict(FOLDED_15, material_id="petg", process="fdm", max_stress=23))
    assert coupler_choices(spec) == (0.8, 1.0)
    size = Selection(spec=spec, thickness=0.8, depth=3, arm=8)
    assert _coupler_t(size) == 0.8
    locked = size.model_copy(update={"spec": spec.model_copy(update={"coupler_mm": 0.5})})
    assert _coupler_t(locked) == 0.5
    candidate = restore(locked)["candidates"][0]
    assert not _check(candidate, "coupler")["ok"]
