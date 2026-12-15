"""Regression: the beam-model burial discriminator must NEVER clamp a tangential
pivot, at ANY blade length, while still clamping genuine end-on welds.

Background (reviewer P1, 2026-06-17).  The original burial discriminator used a
LENGTH-DEPENDENT buried-FRACTION test (``buried_fraction <= 0.5``).  A tangential
pivot blade running along a FIXED-SIZE hub edge has a FIXED ABSOLUTE buried run
(bell_crank pivots overlap the hub for ~7.0 mm regardless of blade length), so its
fraction drops below 0.5 as the blade lengthens and SLIPS PAST the filter:
``build_bell_crank({"blade_len_mm": 16})`` clamped 12 formerly-compliant blade
elements (18/20/24 → 8) when a tangential pivot must NEVER be clamped (clamping it
collapses the compliant rotary bearing toward a solid link).

The hardened discriminator (``lowering._stiffen_buried_blade_elements``) is
LENGTH-INDEPENDENT: a blade is END-ON only if (A) it transversely penetrates a
body's interior past a non-parallel ("crossed") edge, OR (B) it is a shallow
edge-abutting tip weld whose ABSOLUTE buried run is within the weld reach.  A
tangential pivot fails both — zero transverse penetration AND a hub-edge run that
exceeds the weld reach at EVERY length.

This test pins:
  * tangential pivots (bell_crank at every length, rotary_stage) → 0 stiffened
    blade elements AND a composed signed ratio identical to the no-burial-pass
    baseline (so the burial pass is provably a no-op on them);
  * end-on welds (parallel_guide / xy_stage / compound_parallelogram) → still
    stiffen their buried blades (the burial fix's benefit is preserved).
"""
from __future__ import annotations

from dataclasses import replace

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — module registration
from flexure_designer_gen3.builder import lowering
from flexure_designer_gen3.builder.bell_crank import build_bell_crank
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.lowering import (
    _fragment_for,
    _find,
    _stiffen_buried_blade_elements,
    _union,
    lower_composition_to_model,
)
from flexure_designer_gen3.builder.rotary_stage import build_rotary_stage
from flexure_designer_gen3.builder.xy_stage import build_xy_stage
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

_SNAP = 0.05


def _merged_elems_no_burial(comp):
    """Re-derive the merged element tuple WITHOUT the burial pass (the pre-pass
    baseline), mirroring the survivor-remap that ``lower_composition_to_model``
    applies before Step-5b."""
    frags = [_fragment_for(m) for m in comp.modules]
    term_world: dict[str, tuple[float, float]] = {}
    for f in frags:
        for t in f.port_terminals:
            term_world[t.node_name] = (t.world_x_mm, t.world_y_mm)
    names = sorted(term_world)
    parent = {n: n for n in names}
    tol2 = _SNAP ** 2
    for i in range(len(names)):
        xi, yi = term_world[names[i]]
        for j in range(i + 1, len(names)):
            xj, yj = term_world[names[j]]
            if (xi - xj) ** 2 + (yi - yj) ** 2 <= tol2:
                _union(parent, names[i], names[j])
    surv = {n: _find(parent, n) for n in names}

    def rm(n):
        return surv.get(n, n)

    all_nodes = [n for f in frags for n in f.nodes]
    dropped = frozenset(n for n in names if surv[n] != n)
    merged_nodes = tuple(n for n in all_nodes if n.name not in dropped)
    elems = tuple(
        replace(e, node_a=rm(e.node_a), node_b=rm(e.node_b))
        for f in frags for e in f.elements
    )
    node_world = {n.name: (n.x_mm, n.y_mm) for n in merged_nodes}
    return elems, node_world


def _n_stiffened(comp) -> int:
    """How many ``family='blade'`` elements the burial pass flips to rigid_stub."""
    elems_no, node_world = _merged_elems_no_burial(comp)
    elems_yes = _stiffen_buried_blade_elements(comp, elems_no, node_world)
    before = {e.name: e for e in elems_no}
    n = 0
    for e in elems_yes:
        o = before.get(e.name)
        if o is not None and o.family == "blade" and e.family == "rigid_stub":
            n += 1
    return n


def _signed_ratio(comp, *, with_burial: bool) -> float:
    """Composed finite-stroke signed ratio, optionally with the burial pass
    monkeypatched OFF (a true no-burial baseline)."""
    orig = lowering._stiffen_buried_blade_elements
    if not with_burial:
        lowering._stiffen_buried_blade_elements = lambda c, e, n: e
    try:
        lm = lower_composition_to_model(comp, allow_output_fallback=True)
        in_node, in_dof = lm.input_dof
        out_node, out_dof = lm.output_dof
        res = verify_finite_stroke(
            lm.model,
            input_dof=(in_node, in_dof),
            output_dof=(out_node, out_dof),
            target_output_stroke_mm=0.05,
            base_loads=lm.base_loads,
            fixed_dofs=lm.fixed_dofs,
        )
        return float(res.finite_transform_signed_ratio)
    finally:
        lowering._stiffen_buried_blade_elements = orig


# ---------------------------------------------------------------------------
# (1) TANGENTIAL must be 0 at ALL lengths — the P1 pin.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("blade_len_mm", [12, 14, 16, 18, 20, 24])
def test_tangential_bell_crank_never_stiffened_any_length(blade_len_mm):
    """A tangential pivot must NEVER be clamped — at no blade length.  Before the
    P1 fix L=16 stiffened 12 and L=18/20/24 stiffened 8; now all are 0."""
    comp = build_bell_crank({"blade_len_mm": blade_len_mm})
    assert _n_stiffened(comp) == 0, (
        f"bell_crank(blade_len_mm={blade_len_mm}) stiffened "
        f"{_n_stiffened(comp)} tangential-pivot blade elements — a tangential "
        f"pivot must never be clamped (reviewer P1 over-clamp regression)."
    )


@pytest.mark.parametrize("blade_len_mm", [16, 20])
def test_tangential_bell_crank_ratio_unchanged_by_burial(blade_len_mm):
    """The burial pass must be a provable NO-OP on a tangential bell_crank: the
    composed signed ratio is identical with and without the pass."""
    comp = build_bell_crank({"blade_len_mm": blade_len_mm})
    no_pass = _signed_ratio(comp, with_burial=False)
    with_pass = _signed_ratio(comp, with_burial=True)
    assert with_pass == pytest.approx(no_pass, rel=1e-9, abs=1e-9), (
        f"bell_crank(blade_len_mm={blade_len_mm}) composed signed ratio changed "
        f"{no_pass} -> {with_pass} under the burial pass; a tangential pivot must "
        f"be untouched."
    )


def test_tangential_rotary_stage_never_stiffened():
    comp = build_rotary_stage({})
    assert _n_stiffened(comp) == 0
    no_pass = _signed_ratio(comp, with_burial=False)
    with_pass = _signed_ratio(comp, with_burial=True)
    assert with_pass == pytest.approx(no_pass, rel=1e-9, abs=1e-9)


# ---------------------------------------------------------------------------
# (2) END-ON welds must STILL stiffen — the fix's benefit is preserved.
# ---------------------------------------------------------------------------

def test_end_on_parallel_guide_still_stiffens():
    # Symmetric 1:1 guide: both blades' buried tips are clamped (4 total).
    assert _n_stiffened(get_example("parallel_guide")) == 4


def test_end_on_xy_stage_still_stiffens():
    comp = build_xy_stage({})
    assert _n_stiffened(comp) == 2
    # And the burial pass still shifts the asymmetric composed ratio.
    no_pass = _signed_ratio(comp, with_burial=False)
    with_pass = _signed_ratio(comp, with_burial=True)
    assert with_pass != pytest.approx(no_pass, rel=1e-6), (
        "xy_stage burial pass must still move the composed ratio (end-on blades "
        "stiffened); got no change."
    )


def test_end_on_compound_parallelogram_still_stiffens():
    assert _n_stiffened(get_example("compound_parallelogram")) == 10
