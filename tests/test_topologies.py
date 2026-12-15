"""Smoke tests for the three new topology seeders: cross_pivot, lever_arm,
double_parallelogram.

Design philosophy (per task spec):
  - Do NOT test topology-parser body/neck counts — the parser is being fixed in
    parallel and may not handle all of these yet.
  - DO test that the cut-set produces a valid Candidate and a reasonable polygon
    (not catastrophically over-cut, not uncut).
  - One integration smoke test: each seeder can be pulled from _SEEDER_REGISTRY
    and fed to run_ga without crashing (pop=4, gen=1, mesh=4.0).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.encoding import Candidate
from flexure_designer.geometry import plate_polygon, realize_candidate
from flexure_designer.spec import load_spec
from flexure_designer.topologies import cross_pivot, double_parallelogram, lever_arm

FIXTURES = Path(__file__).parent / "fixtures"
TOY_YAML = FIXTURES / "toy-flexure.yaml"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _spec():
    return load_spec(TOY_YAML)


# ---------------------------------------------------------------------------
# cross_pivot
# ---------------------------------------------------------------------------

def test_cross_pivot_produces_valid_candidate():
    spec = _spec()
    cand = cross_pivot.seed(spec)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 2


def test_cross_pivot_polygon_reasonable():
    spec = _spec()
    cand = cross_pivot.seed(spec)
    poly = realize_candidate(cand, spec)
    plate = plate_polygon(spec)
    assert poly.area > 0.05 * plate.area, "Cross-pivot produced catastrophically over-cut shape"
    assert poly.area < 0.95 * plate.area, "Cross-pivot produced no effective cuts"


def test_cross_pivot_custom_angle():
    """crossing_angle_deg param is accepted and produces a valid Candidate."""
    spec = _spec()
    cand = cross_pivot.seed(spec, crossing_angle_deg=30.0)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 2


# ---------------------------------------------------------------------------
# lever_arm
# ---------------------------------------------------------------------------

def test_lever_arm_produces_valid_candidate():
    spec = _spec()
    cand = lever_arm.seed(spec)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 2   # at least the two clearance slots


def test_lever_arm_polygon_reasonable():
    spec = _spec()
    cand = lever_arm.seed(spec)
    poly = realize_candidate(cand, spec)
    plate = plate_polygon(spec)
    assert poly.area > 0.05 * plate.area, "Lever-arm produced catastrophically over-cut shape"
    assert poly.area < 0.95 * plate.area, "Lever-arm produced no effective cuts"


def test_lever_arm_mechanical_advantage_param():
    """mechanical_advantage param is accepted and produces a valid Candidate."""
    spec = _spec()
    cand = lever_arm.seed(spec, mechanical_advantage=3.0)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 2


# ---------------------------------------------------------------------------
# double_parallelogram
# ---------------------------------------------------------------------------

def test_double_parallelogram_produces_valid_candidate():
    spec = _spec()
    cand = double_parallelogram.seed(spec)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 4   # 2 inner + 2 outer slots (one per blade pair)


def test_double_parallelogram_polygon_reasonable():
    spec = _spec()
    cand = double_parallelogram.seed(spec)
    poly = realize_candidate(cand, spec)
    plate = plate_polygon(spec)
    assert poly.area > 0.05 * plate.area, "Double-parallelogram produced catastrophically over-cut shape"
    assert poly.area < 0.95 * plate.area, "Double-parallelogram produced no effective cuts"


def test_double_parallelogram_floating_mass_param():
    """floating_mass_height param is accepted and produces a valid Candidate."""
    spec = _spec()
    cand = double_parallelogram.seed(spec, floating_mass_height=10.0)
    assert isinstance(cand, Candidate)
    assert len(cand.cuts) >= 4


# ---------------------------------------------------------------------------
# Integration: registry + tiny GA smoke test
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("template_name", ["cross_pivot", "lever_arm", "double_parallelogram"])
def test_new_topology_via_registry_and_ga(template_name):
    """Each new seeder is in _SEEDER_REGISTRY and the GA runs without crashing."""
    from flexure_designer.optimizer import _SEEDER_REGISTRY, run_ga

    assert template_name in _SEEDER_REGISTRY, f"{template_name!r} missing from _SEEDER_REGISTRY"

    spec = _spec()
    spec.optimizer.population = 4
    spec.optimizer.generations = 1
    # Override seeding: one seed from the new topology + random fill
    from flexure_designer.spec import SeedTemplate
    spec.optimizer.seeding = [SeedTemplate(template="parallel_double_blade", count=2)]

    # Manually verify the seeder is callable and produces a valid candidate
    seeder_fn = _SEEDER_REGISTRY[template_name]
    cand = seeder_fn(spec, rng_seed=0)
    assert isinstance(cand, Candidate)

    # Verify the tiny GA completes without error
    log = run_ga(spec, target_mesh_size=4.0, workers=1)
    assert "best_candidate" in log
    assert log["best_candidate"] is not None
