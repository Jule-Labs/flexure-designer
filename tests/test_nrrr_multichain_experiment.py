"""Focused test for the coupled N-chain (TRIO / QUADRI) stage experiment.

Pins the load-bearing findings of scripts/experiments/nrrr_multichain_stage.py:

1. The mirror motif GENERALISES from 2 rows to 3 and 4 rows: each symmetric
   build is audit-valid at coupled-FE with a clean 1:1 ratio and
   machine-precision parasitic (mirror cancellation survives more chains).
2. Adding rows raises ABSOLUTE support (lateral) stiffness monotonically — the
   point of the n-RRR family.
3. The cancellation is REAL, not a zeroed field: breaking left/right symmetry
   (thicker right blades) makes parasitic jump by many orders of magnitude.

If a future primitive/solver change regresses any of these, this test catches it.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from experiments.nrrr_multichain_stage import (  # noqa: E402
    DEFAULT_PARAMS,
    build_nrrr_stage,
    stiffness_proxies,
)
from flexure_designer_gen3.builder.audit import audit_composition  # noqa: E402
from flexure_designer_gen3.builder.connectivity import (  # noqa: E402
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: E402
    gate_cheap_geometry,
)


@pytest.mark.parametrize("n", [2, 3, 4])
def test_connected_and_grounded(n):
    comp = build_nrrr_stage(dict(DEFAULT_PARAMS, n_chains=n))
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    issues, _ = check_port_connectivity(comp, graph)
    assert issues == [], issues
    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    assert fails == [], [(f.check_id, f.message) for f in fails]


@pytest.mark.parametrize("n", [2, 3, 4])
def test_symmetric_is_audit_valid_guide(n):
    comp = build_nrrr_stage(dict(DEFAULT_PARAMS, n_chains=n))
    r = audit_composition(comp)
    assert r.badge == "audit-valid", (r.badge, r.composition_issues)
    assert r.coupled_converged is True
    assert abs(r.coupled_signed_ratio - 1.0) < 1e-3
    # Mirror cancellation -> parasitic at machine precision regardless of N.
    assert abs(r.coupled_parasitic_mm) < 1e-9


def test_support_stiffness_grows_with_more_chains():
    """Absolute lateral support stiffness must rise monotonically 2 -> 3 -> 4."""
    k = {}
    for n in (2, 3, 4):
        comp = build_nrrr_stage(dict(DEFAULT_PARAMS, n_chains=n))
        k[n] = stiffness_proxies(comp)["k_support_n_per_mm"]
    assert k[3] > k[2] * 1.10, k
    assert k[4] > k[3] * 1.10, k


@pytest.mark.parametrize("n", [3, 4])
def test_symmetry_break_reveals_real_cancellation(n):
    """Thicker right-side blades break the mirror -> parasitic must grow >>."""
    comp = build_nrrr_stage(dict(DEFAULT_PARAMS, n_chains=n))
    sym_paras = abs(audit_composition(comp).coupled_parasitic_mm)

    mods = []
    for m in comp.modules:
        if m.instance_id.startswith("bR"):
            p = dict(m.parameters)
            p["thickness_mm"] = 0.8
            mods.append(replace(m, parameters=p))
        else:
            mods.append(m)
    asym = replace(comp, modules=tuple(mods))
    asym_paras = abs(audit_composition(asym).coupled_parasitic_mm)

    assert asym_paras > 1e-5
    assert asym_paras > sym_paras * 1e4
