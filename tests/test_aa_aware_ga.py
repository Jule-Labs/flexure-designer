"""Tests for AA-aware GA: actuator-pad position is a search variable when
``spec.regions.actuator_allowed_area`` is set and
``optimizer.search_actuator_position`` is True.

* Helpers (``_sample_point_in_polygon``, ``_spec_with_ap_centre``) are
  exercised cheaply so no FEA needed.
* End-to-end tiny GA run (slow): with AA + flag on, the run-log carries a
  populated ``best_actuator_pad_center`` whose coordinates lie inside AA
  bounds. With AA absent or flag off, the run-log key is None.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from flexure_designer.geometry import region_polygon
from flexure_designer.optimizer import (
    _sample_point_in_polygon,
    _spec_with_ap_centre,
    run_ga,
)
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Cheap helper tests (no GA, no FEA)
# ---------------------------------------------------------------------------


def test_sample_point_in_polygon_stays_inside_bounds():
    """``_sample_point_in_polygon`` must return points inside the polygon."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    aa = region_polygon(spec, "actuator_allowed_area")
    rng = random.Random(0)
    for _ in range(50):
        x, y = _sample_point_in_polygon(aa, rng)
        from shapely.geometry import Point
        assert aa.covers(Point(x, y)), (x, y, aa.bounds)


def test_spec_with_ap_centre_circle_translates_only():
    """For a circle pad the centre moves but the radius is preserved."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    # Toy fixture has a circle AP.
    assert spec.regions.actuator_pad.shape == "circle"
    original_radius = spec.regions.actuator_pad.radius
    new_spec = _spec_with_ap_centre(spec, (35.0, 33.0))
    assert new_spec.regions.actuator_pad.center == (35.0, 33.0)
    assert new_spec.regions.actuator_pad.radius == original_radius
    # Original spec untouched (deep copy).
    assert spec.regions.actuator_pad.center != (35.0, 33.0)


def test_spec_with_ap_centre_rectangle_preserves_size():
    """For a rectangle pad the size is preserved and xy is recomputed so the
    requested centre lands at the rectangle's centre."""
    from flexure_designer.spec import ActuatorPad
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    # Swap the circle AP for a rectangle to exercise the rectangle branch.
    spec.regions.actuator_pad = ActuatorPad(
        shape="rectangle", xy=(36, 64), size=(8, 8)
    )
    new_spec = _spec_with_ap_centre(spec, (40.0, 34.0))
    new_pad = new_spec.regions.actuator_pad
    assert new_pad.size == (8, 8)
    cx = new_pad.xy[0] + new_pad.size[0] / 2
    cy = new_pad.xy[1] + new_pad.size[1] / 2
    assert abs(cx - 40.0) < 1e-9 and abs(cy - 34.0) < 1e-9


# ---------------------------------------------------------------------------
# Spec defaults
# ---------------------------------------------------------------------------


def test_search_actuator_position_default_is_true():
    """Default for ``search_actuator_position`` is True (no-op when AA absent)."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    assert spec.optimizer.search_actuator_position is True


# ---------------------------------------------------------------------------
# End-to-end (slow): tiny GA run with / without AA
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_run_log_contains_best_ap_centre_inside_aa():
    """With AA set and flag on, run-log carries a populated
    ``best_actuator_pad_center`` whose coords lie inside AA bounds."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 8
    spec.optimizer.generations = 2
    # Disable polish to keep the run cheap.
    spec.optimizer.polish_with_cmaes = False
    # AP-search activates whenever AA is set — the GA samples AP inside AA every
    # evaluation regardless of where the explicit AP starts.
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    centre = log.get("best_actuator_pad_center")
    assert centre is not None, log
    assert isinstance(centre, tuple) and len(centre) == 2
    aa = region_polygon(spec, "actuator_allowed_area")
    minx, miny, maxx, maxy = aa.bounds
    x, y = centre
    assert minx <= x <= maxx, (centre, aa.bounds)
    assert miny <= y <= maxy, (centre, aa.bounds)


@pytest.mark.slow
def test_run_log_centre_is_none_when_disabled():
    """With ``search_actuator_position=False`` the run-log has
    ``best_actuator_pad_center == None`` even if AA is set."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 8
    spec.optimizer.generations = 2
    spec.optimizer.polish_with_cmaes = False
    spec.optimizer.search_actuator_position = False

    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert log.get("best_actuator_pad_center") is None


@pytest.mark.slow
def test_run_log_centre_is_none_when_aa_absent():
    """With AA absent the run-log ``best_actuator_pad_center`` is None
    regardless of the flag."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.regions.actuator_allowed_area = None
    spec.optimizer.population = 8
    spec.optimizer.generations = 2
    spec.optimizer.polish_with_cmaes = False

    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert log.get("best_actuator_pad_center") is None
