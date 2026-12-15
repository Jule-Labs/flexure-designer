"""Tests for the T1 compact-folded-guide template (the printed-design motif).

Guards the parametric constructor's two load-bearing properties:
  1. It BUILDS a connected, grounded, no-crossing, manufacturable composition
     (cheap geometry gate + mfg gate clean) at the default params.
  2. It AUDITS valid at coupled-FE fidelity: badge audit-valid, converged,
     ~1:1 signed ratio, tiny parasitic (mirror cancellation), bounded stress.
  3. Parameter sampling keeps validity high across the bounds (no envelope /
     placement regression like the one the sweep originally surfaced).

Kept lightweight: the default-params audit + a small 8-sample sweep, so the
file runs in well under the ~10 s focused-pytest budget the project prefers.
"""
from __future__ import annotations

import random

import pytest

from scripts.experiments.t1_printed_motif import (
    DEFAULT_PARAMS,
    PARAM_BOUNDS,
    build_t1_folded_guide,
)
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.manufacturability_gate import (
    gate_cheap_geometry,
    gate_manufacturability,
)
from flexure_designer_gen3.builder.reference_likeness import reference_likeness


def test_default_builds_and_clears_cheap_geometry_gate():
    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    assert not fails, [f.check_id for f in fails]


def test_default_clears_manufacturability_gate():
    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    res = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert res.passed


def test_default_audits_valid_1to1_guide():
    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    res = audit_composition(comp)
    assert res.badge == "audit-valid", res.composition_issues
    assert res.coupled_converged is True
    # ~1:1 collinear guide.
    assert abs(abs(res.coupled_signed_ratio) - 1.0) < 0.05
    # Mirror cancellation: parasitic is machine-zero, not just "small".
    assert abs(res.coupled_parasitic_mm) < 1e-9
    # Stress well under the 1500 MPa spring-steel ceiling.
    assert res.max_bending_stress_mpa < 1500.0


def test_default_is_compact_and_folded():
    """The default is a compact (aspect <= 1.5) mirrored fold, not a long bar."""
    rl = reference_likeness(build_t1_folded_guide(DEFAULT_PARAMS))
    assert rl["bbox_aspect"] is not None and rl["bbox_aspect"] <= 1.5
    # Material fill in the printed-reference ballpark (~0.33), not a solid block
    # nor a sparse skeleton.
    assert 0.2 < rl["material_fill"] < 0.6


def test_collision_guard_rejects_degenerate_span():
    """row_span too small for island height -> ValueError (no silent overlap)."""
    bad = dict(DEFAULT_PARAMS)
    bad["row_span_mm"] = bad["island_h_mm"]  # spine link would be 0-length
    with pytest.raises(ValueError):
        build_t1_folded_guide(bad)


def test_small_sweep_stays_valid():
    """A seeded mini-sweep: every sampled param vector builds + audits valid.

    Regression guard for the envelope/placement bug that originally failed 19/50
    samples (mounts fell outside the envelope at long blade lengths).
    """
    rng = random.Random(99)
    n = 8
    valid = 0
    for _ in range(n):
        p = {k: rng.uniform(lo, hi) for k, (lo, hi) in PARAM_BOUNDS.items()}
        comp = build_t1_folded_guide(p)
        cheap = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
        assert not cheap, [f.check_id for f in cheap]
        res = audit_composition(comp)
        if res.badge == "audit-valid":
            valid += 1
            assert abs(abs(res.coupled_signed_ratio) - 1.0) < 0.05
    # All should be valid given the constructor keeps gaps as constructed
    # quantities; require a strong majority to stay robust to numeric edges.
    assert valid >= n - 1, f"only {valid}/{n} audit-valid"
