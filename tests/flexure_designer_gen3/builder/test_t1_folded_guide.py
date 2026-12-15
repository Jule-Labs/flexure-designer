"""Tests for the productionized T1 compact folded guide (the printed-design motif).

Pins the load-bearing findings of src/.../builder/t1_folded_guide.py:

1. The default build is grounded, manufacturable, and audit-valid at coupled-FE
   with a clean 1:1 ratio, machine-precision parasitic (mirror cancellation), and
   a COMPACT bbox aspect ≤ 1.5.
2. A seeded 30-sample sweep over PARAM_BOUNDS stays ≥80% audit-valid AND a healthy
   fraction (≥40%) land aspect ≤ 1.7 — proving the compact-basin PARAM_BOUNDS keep
   random sampling compact (the source experiment's loose blade_len/pad_w bounds
   skewed wide; see the bounds comment + docs/experiments/2026-06-15-t1-printed-motif.md).
3. PARAM_BOUNDS / PARAM_KEYS are coherent and DEFAULT_PARAMS lies inside them.
4. motion_axis is guarded to "y" only.
"""
from __future__ import annotations

import random

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.manufacturability_gate import (
    gate_cheap_geometry,
    gate_manufacturability,
)
from flexure_designer_gen3.builder.reference_likeness import reference_likeness
from flexure_designer_gen3.builder.t1_folded_guide import (
    DEFAULT_PARAMS,
    PARAM_BOUNDS,
    PARAM_KEYS,
    build_t1_folded_guide,
)

import pytest


def test_connected_and_grounded():
    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    issues, _ = check_port_connectivity(comp, graph)
    assert issues == [], issues
    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    assert fails == [], [(f.check_id, f.message) for f in fails]


def test_default_is_audit_valid_compact_one_to_one_guide():
    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    assert gate_manufacturability(comp, make_overlay=False).passed is True
    r = audit_composition(comp)
    assert r.badge == "audit-valid", r.badge
    assert r.coupled_converged is True
    # Clean 1:1 y-guide.
    assert abs(r.coupled_signed_ratio - 1.0) < 1e-3, r.coupled_signed_ratio
    # Mirror cancellation -> parasitic at machine precision.
    assert abs(r.coupled_parasitic_mm) < 1e-9, r.coupled_parasitic_mm
    # Compact: the default operating point sits in the compact basin.
    aspect = reference_likeness(comp)["bbox_aspect"]
    assert aspect <= 1.5, aspect


def test_seeded_sweep_stays_valid_and_compact():
    """Compact-basin PARAM_BOUNDS keep a random sweep valid AND mostly compact.

    Seeded (deterministic). The bounds restrict blade_len AND the co-dominant
    pad_w/row_span so uniform sampling does not skew wide the way the source
    experiment's loose bounds did.
    """
    rng = random.Random(5)
    n = 30
    valid = 0
    compact = 0
    for _ in range(n):
        p = {k: rng.uniform(*PARAM_BOUNDS[k]) for k in PARAM_KEYS}
        try:
            comp = build_t1_folded_guide(p)
        except ValueError:
            continue
        if audit_composition(comp).badge != "audit-valid":
            continue
        valid += 1
        if reference_likeness(comp)["bbox_aspect"] <= 1.7:
            compact += 1

    # ≥80% audit-valid across the sweep.
    assert valid >= int(0.80 * n), f"only {valid}/{n} audit-valid"
    # ≥40% of the whole sweep land compact (aspect ≤ 1.7).
    assert compact >= int(0.40 * n), f"only {compact}/{n} aspect ≤ 1.7"


def test_motion_axis_guard():
    with pytest.raises(ValueError):
        build_t1_folded_guide(DEFAULT_PARAMS, motion_axis="x")


def test_degenerate_geometry_raises():
    """row_span too small for island_h leaves no positive spine link -> ValueError."""
    p = dict(DEFAULT_PARAMS)
    p["row_span_mm"] = p["island_h_mm"] + 0.5
    with pytest.raises(ValueError):
        build_t1_folded_guide(p)


def test_param_bounds_sane_and_default_inside():
    assert set(PARAM_KEYS) == set(PARAM_BOUNDS)
    assert set(DEFAULT_PARAMS) == set(PARAM_KEYS)
    for key, (lo, hi) in PARAM_BOUNDS.items():
        assert lo < hi, (key, lo, hi)
        assert lo <= DEFAULT_PARAMS[key] <= hi, (key, DEFAULT_PARAMS[key], lo, hi)
