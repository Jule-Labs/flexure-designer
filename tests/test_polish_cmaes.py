"""Unit tests for the CMA-ES polish phase.

We use a synthetic quadratic fitness function rather than running the full
GA pipeline, to keep these tests fast.
"""

from __future__ import annotations

import math

import pytest

from flexure_designer.encoding import Candidate
from flexure_designer.parametric import BridgeAmplifierParams, ParallelBladeParams
from flexure_designer.polish_cmaes import (
    _flatten_params,
    _unflatten_params,
    polish_one,
    polish_top_k,
)
from flexure_designer.spec import load_spec


@pytest.fixture(scope="module")
def spec():
    return load_spec("tests/fixtures/toy-flexure.yaml")


def test_flatten_unflatten_round_trip_parallel_blade():
    p = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.6)
    x, names = _flatten_params(p)
    p2 = _unflatten_params(x, names, p)

    log_fields = type(p)._LOG_FIELDS
    for n in names:
        a = getattr(p, n)
        b = getattr(p2, n)
        tol = 1e-6 if n in log_fields else 1e-9
        assert math.isclose(a, b, rel_tol=tol, abs_tol=tol), (
            f"Round-trip mismatch for {n}: {a!r} vs {b!r}"
        )


def test_flatten_unflatten_round_trip_bridge():
    p = BridgeAmplifierParams(
        v_angle_deg=30.0,
        arm_width_mm=5.0,
        hinge_width_mm=1.0,
        beam_length_frac=0.6,
        output_offset_frac=0.5,
    )
    x, names = _flatten_params(p)
    p2 = _unflatten_params(x, names, p)
    log_fields = type(p)._LOG_FIELDS
    for n in names:
        a = getattr(p, n)
        b = getattr(p2, n)
        tol = 1e-6 if n in log_fields else 1e-9
        assert math.isclose(a, b, rel_tol=tol, abs_tol=tol)


def test_polish_one_improves_or_ties(spec):
    """Polish a deliberately-bad starting point.  The CMA-ES result must
    score at least as well as the start (modulo numerical noise)."""

    target = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.7)

    def quadratic_fitness(c: Candidate) -> float:
        # Higher is better.  Maximised when topology params equal `target`.
        if c.topology is None or not isinstance(c.topology, ParallelBladeParams):
            return -1e6
        dx = c.topology.blade_x_frac - target.blade_x_frac
        dw = math.log(c.topology.blade_width_mm) - math.log(target.blade_width_mm)
        return -(dx * dx + dw * dw)

    start = ParallelBladeParams(blade_width_mm=4.5, blade_x_frac=0.32)
    initial_score = quadratic_fitness(start.to_candidate(spec))

    polished, polished_score = polish_one(
        start, spec, quadratic_fitness, max_evals=80
    )

    assert isinstance(polished, ParallelBladeParams)
    assert polished_score >= initial_score - 1e-6
    # The polish should noticeably improve a far-from-optimal start.
    assert polished_score > initial_score + 1e-3


def test_polish_top_k_groups_by_class(spec):
    """A mix of two topology classes must produce one polished candidate
    per class (not per input candidate)."""

    a = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.6).to_candidate(spec)
    b = ParallelBladeParams(blade_width_mm=2.5, blade_x_frac=0.7).to_candidate(spec)
    c = BridgeAmplifierParams(
        v_angle_deg=30.0,
        arm_width_mm=5.0,
        hinge_width_mm=1.0,
        beam_length_frac=0.6,
        output_offset_frac=0.5,
    ).to_candidate(spec)
    d = BridgeAmplifierParams(
        v_angle_deg=40.0,
        arm_width_mm=4.0,
        hinge_width_mm=1.2,
        beam_length_frac=0.5,
        output_offset_frac=0.4,
    ).to_candidate(spec)

    seen: dict[type, int] = {}

    def constant_fitness(cand: Candidate) -> float:
        # Track per-class evaluation counts indirectly via assertion later.
        if cand.topology is not None:
            seen[type(cand.topology)] = seen.get(type(cand.topology), 0) + 1
        return 0.0

    polished = polish_top_k(
        [a, b, c, d], spec, constant_fitness, max_evals_per_class=20
    )

    classes = {type(p.topology) for p in polished if p.topology is not None}
    assert ParallelBladeParams in classes
    assert BridgeAmplifierParams in classes
    assert len(polished) == 2  # one per topology class
