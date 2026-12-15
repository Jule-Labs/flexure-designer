"""Focused test for the coupled mirror double-parallelogram experiment.

Pins the two load-bearing findings of scripts/experiments/coupled_chain_stage.py:

1. The symmetric build is audit-valid at coupled-FE with a clean 1:1 ratio and
   machine-precision parasitic (mirror cancellation).
2. The cancellation is REAL, not a zeroed field: breaking left/right symmetry
   (thicker right blades) makes parasitic jump by many orders of magnitude.

If a future primitive/solver change regresses either, this test catches it.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from experiments.coupled_chain_stage import (  # noqa: E402
    DEFAULT_PARAMS,
    build_coupled_chain_stage,
)
from flexure_designer_gen3.builder.audit import audit_composition  # noqa: E402
from flexure_designer_gen3.builder.connectivity import (  # noqa: E402
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: E402
    gate_cheap_geometry,
)


def test_connected_and_grounded():
    comp = build_coupled_chain_stage(DEFAULT_PARAMS)
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    issues, _ = check_port_connectivity(comp, graph)
    assert issues == [], issues
    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    assert fails == [], [(f.check_id, f.message) for f in fails]


def test_symmetric_is_audit_valid_guide():
    comp = build_coupled_chain_stage(DEFAULT_PARAMS)
    r = audit_composition(comp)
    assert r.badge == "audit-valid", r.badge
    assert r.coupled_converged is True
    assert abs(r.coupled_signed_ratio - 1.0) < 1e-3
    # Mirror cancellation -> parasitic at machine precision.
    assert abs(r.coupled_parasitic_mm) < 1e-9


def test_symmetry_break_reveals_real_cancellation():
    """Thicker right-side blades break the mirror -> parasitic must grow >>."""
    comp = build_coupled_chain_stage(DEFAULT_PARAMS)
    sym_paras = abs(audit_composition(comp).coupled_parasitic_mm)

    mods = []
    for m in comp.modules:
        if m.instance_id in ("bTR", "bBR"):
            p = dict(m.parameters)
            p["thickness_mm"] = 0.8
            mods.append(replace(m, parameters=p))
        else:
            mods.append(m)
    asym = replace(comp, modules=tuple(mods))
    asym_paras = abs(audit_composition(asym).coupled_parasitic_mm)

    assert asym_paras > 1e-5
    assert asym_paras > sym_paras * 1e4
