"""Tests for the productionized stacked mirror-row guide (n-RRR-INSPIRED; not the
paper's coupled n-RRR/QUADRISTAGE — see the module docstring, reviewer F6).

Pins the load-bearing findings of src/.../builder/nrrr_guide.py:

1. The default N=4 symmetric build is grounded and audit-valid at coupled-FE with
   a clean 1:1 ratio and machine-precision parasitic (mirror cancellation).
2. The cancellation is REAL, not a zeroed field: breaking left/right symmetry
   (thicker right blades) makes parasitic jump by many orders of magnitude.
3. PARAM_BOUNDS / PARAM_KEYS are coherent and DEFAULT_PARAMS lies inside them.
"""
from __future__ import annotations

from dataclasses import replace

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.manufacturability_gate import (
    gate_cheap_geometry,
    gate_manufacturability,
)
from flexure_designer_gen3.builder.nrrr_guide import (
    DEFAULT_PARAMS,
    PARAM_BOUNDS,
    PARAM_KEYS,
    build_nrrr_guide,
)

import pytest


def test_connected_and_grounded():
    comp = build_nrrr_guide(DEFAULT_PARAMS)
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    issues, _ = check_port_connectivity(comp, graph)
    assert issues == [], issues
    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    assert fails == [], [(f.check_id, f.message) for f in fails]


def test_default_n4_is_audit_valid_one_to_one_guide():
    comp = build_nrrr_guide(DEFAULT_PARAMS)
    assert gate_manufacturability(comp).passed is True
    r = audit_composition(comp)
    assert r.badge == "audit-valid", r.badge
    assert r.coupled_converged is True
    assert abs(r.coupled_signed_ratio - 1.0) < 1e-3
    # Mirror cancellation -> parasitic at machine precision.
    assert abs(r.coupled_parasitic_mm) < 1e-9


def test_default_uses_four_chains():
    """Default build is the recommended QUADRI (4-row) configuration."""
    assert DEFAULT_PARAMS["n_chains"] == 4
    comp = build_nrrr_guide(DEFAULT_PARAMS)
    # 4 islands + 3 spine segments + 8 blades = 15 modules.
    plates = [m for m in comp.modules if m.instance_id.startswith("plate_")]
    spines = [m for m in comp.modules if m.instance_id.startswith("spine")]
    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert len(plates) == 4
    assert len(spines) == 3  # ONE spine segment per adjacent-island gap.
    assert len(blades) == 8  # mirrored L/R pair per row.


def test_n_chains_defaults_when_absent():
    p = {k: DEFAULT_PARAMS[k] for k in PARAM_KEYS}  # no n_chains key
    comp = build_nrrr_guide(p)
    plates = [m for m in comp.modules if m.instance_id.startswith("plate_")]
    assert len(plates) == DEFAULT_PARAMS["n_chains"]


def test_symmetry_break_reveals_real_cancellation():
    """Thicker right-side blades break the mirror -> parasitic must grow >>."""
    comp = build_nrrr_guide(DEFAULT_PARAMS)
    sym_paras = abs(audit_composition(comp).coupled_parasitic_mm)

    mods = []
    for m in comp.modules:
        # All right-side blades in every row (bR0, bR1, ...).
        if m.module_id == "fixed_guided_blade" and m.instance_id.startswith("bR"):
            p = dict(m.parameters)
            p["thickness_mm"] = 0.8
            mods.append(replace(m, parameters=p))
        else:
            mods.append(m)
    asym = replace(comp, modules=tuple(mods))
    asym_paras = abs(audit_composition(asym).coupled_parasitic_mm)

    assert asym_paras > 1e-5
    assert asym_paras > sym_paras * 1e6


def test_motion_axis_guard():
    with pytest.raises(ValueError):
        build_nrrr_guide(DEFAULT_PARAMS, motion_axis="x")


def test_n_chains_minimum_guard():
    with pytest.raises(ValueError):
        build_nrrr_guide(dict(DEFAULT_PARAMS, n_chains=1))


def test_param_bounds_sane_and_default_inside():
    assert set(PARAM_KEYS) == set(PARAM_BOUNDS)
    # DEFAULT_PARAMS carries the 5 continuous keys PLUS n_chains.
    assert set(DEFAULT_PARAMS) == set(PARAM_KEYS) | {"n_chains"}
    for key, (lo, hi) in PARAM_BOUNDS.items():
        assert lo < hi, (key, lo, hi)
        assert lo <= DEFAULT_PARAMS[key] <= hi, (key, DEFAULT_PARAMS[key], lo, hi)
