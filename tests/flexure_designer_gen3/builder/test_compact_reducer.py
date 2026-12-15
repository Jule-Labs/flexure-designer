"""Tests for the compact folded two-stage lever reducer template.

Coupled-FE budget is kept modest (shared CPU): the default + a 3-ratio sweep +
a fold/unfold pair, each running one audit_composition (coupled solve). Numbers
are MEASURED at coupled-FE fidelity — the same verify_finite_stroke +
manufacturability gate the audit badge uses.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.compact_reducer import (
    DEFAULT_PARAMS,
    PARAM_BOUNDS,
    PARAM_KEYS,
    build_compact_reducer,
    stage_ratios,
)
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.reference_likeness import reference_likeness


def _audit(params):
    comp = build_compact_reducer(params)
    return comp, audit_composition(comp)


# --------------------------------------------------------------------------- #
# Default build (controller-verified 100:1)
# --------------------------------------------------------------------------- #
def test_default_build_audit_valid_and_manufacturable():
    comp, r = _audit(DEFAULT_PARAMS)
    assert r.badge == "audit-valid", (r.badge, r.composition_issues)
    assert r.coupled_converged is True
    # ratio within 5% of 100.
    assert abs(abs(r.coupled_signed_ratio) - 100.0) / 100.0 <= 0.05
    # compact: aspect <= ~2.0 (printable UNFOLDED default is bigger than the old
    # sub-printable folded build).
    rl = reference_likeness(comp)
    assert rl["bbox_aspect"] is not None
    assert rl["bbox_aspect"] <= 2.0
    # wire-EDM manufacturable at the 0.4mm default min-feature (incl. the new
    # min_feature_thickness check — flexures clear the wire-EDM floor).
    assert gate_manufacturability(comp, process="wire_edm", make_overlay=False).passed


# --------------------------------------------------------------------------- #
# Ratio sweep: each target builds audit-valid within 10% of target.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("target_ratio", [10.0, 50.0, 100.0])
def test_ratio_sweep_audit_valid_within_tolerance(target_ratio):
    params = {"target_ratio": target_ratio, "split_frac": 0.5,
              "output_arm_mm": 1.0, "fold": 0.0, "min_feature_mm": 0.4}
    _comp, r = _audit(params)
    assert r.badge == "audit-valid", (target_ratio, r.badge, r.composition_issues)
    assert r.coupled_converged is True
    measured = abs(r.coupled_signed_ratio)
    assert abs(measured - target_ratio) / target_ratio <= 0.1, (target_ratio, measured)


# --------------------------------------------------------------------------- #
# Printable reducer is UNFOLDED. With flexures >= the process floor (printable),
# the 180-deg fold collides/breaks the audit, so unfolded is the valid choice.
# Folding was only viable with the old sub-printable 0.2mm coupler.
# --------------------------------------------------------------------------- #
def test_unfolded_printable_reducer_is_audit_valid():
    base = {"target_ratio": 100.0, "split_frac": 0.5, "output_arm_mm": 1.0,
            "min_feature_mm": 0.4, "fold": 0.0}
    comp_u, r_u = _audit(base)
    assert r_u.badge == "audit-valid", (r_u.badge, r_u.composition_issues)
    assert reference_likeness(comp_u)["bbox_aspect"] <= 2.0


# --------------------------------------------------------------------------- #
# fold threshold + stage-ratio split math
# --------------------------------------------------------------------------- #
def test_fold_threshold_dispatch_changes_geometry():
    # fold >= 0.5 folds; fold < 0.5 stays straight. Distinct geometry → distinct bbox.
    base = {"target_ratio": 100.0, "split_frac": 0.5, "output_arm_mm": 1.0}
    comp_on = build_compact_reducer({**base, "fold": 0.5})
    comp_off = build_compact_reducer({**base, "fold": 0.49})
    on = reference_likeness(comp_on)["bbox_aspect"]
    off = reference_likeness(comp_off)["bbox_aspect"]
    assert on < off  # folded is more compact at the threshold boundary


def test_stage_ratios_log_split():
    r1, r2 = stage_ratios(100.0, 0.5)
    assert math.isclose(r1, 10.0, rel_tol=1e-9)
    assert math.isclose(r2, 10.0, rel_tol=1e-9)
    assert math.isclose(r1 * r2, 100.0, rel_tol=1e-9)
    # asymmetric split still multiplies back to the target.
    a1, a2 = stage_ratios(100.0, 0.35)
    assert math.isclose(a1 * a2, 100.0, rel_tol=1e-9)
    assert a1 < a2


def test_input_arm_relation():
    # ia = stage_ratio * output_arm_mm — verify the built lever carries it.
    comp = build_compact_reducer(
        {"target_ratio": 100.0, "split_frac": 0.5, "output_arm_mm": 1.0, "fold": 0.0})
    levers = [m for m in comp.modules if m.module_id == "lever"]
    assert len(levers) == 2
    r1, r2 = stage_ratios(100.0, 0.5)
    input_arms = sorted(m.parameters["input_arm_mm"] for m in levers)
    assert math.isclose(input_arms[0], min(r1, r2) * 1.0, rel_tol=1e-6)
    assert math.isclose(input_arms[1], max(r1, r2) * 1.0, rel_tol=1e-6)


# --------------------------------------------------------------------------- #
# Bad input guards
# --------------------------------------------------------------------------- #
def test_target_ratio_must_exceed_one():
    with pytest.raises(ValueError):
        build_compact_reducer(
            {"target_ratio": 1.0, "split_frac": 0.5, "output_arm_mm": 1.0, "fold": 1.0})


def test_output_arm_must_be_positive():
    with pytest.raises(ValueError):
        build_compact_reducer(
            {"target_ratio": 100.0, "split_frac": 0.5, "output_arm_mm": 0.0, "fold": 1.0})


# --------------------------------------------------------------------------- #
# PARAM_BOUNDS / DEFAULT_PARAMS sanity
# --------------------------------------------------------------------------- #
def test_param_keys_and_bounds_sanity():
    # target_ratio is injected by the engine; it must NOT be a search param.
    assert "target_ratio" not in PARAM_KEYS
    assert "target_ratio" not in PARAM_BOUNDS
    assert set(PARAM_KEYS) == set(PARAM_BOUNDS)
    for k, (lo, hi) in PARAM_BOUNDS.items():
        assert lo < hi, k


def test_default_params_within_bounds():
    # Every searchable default sits inside its bound.
    for k in PARAM_KEYS:
        lo, hi = PARAM_BOUNDS[k]
        assert lo <= DEFAULT_PARAMS[k] <= hi, k
    # target_ratio default present (engine-injected key) but not bounded.
    assert DEFAULT_PARAMS["target_ratio"] == 100.0


def test_guided_reducer_is_WITHDRAWN_from_generation():
    """guided_reducer is WITHDRAWN (Q-GUIDE-GROUNDING): nest(mode='chained')
    re-grounds the guide's mounts onto lever-2's MOVING body, so the guide is
    carried rigidly and never articulates — its 'parasitic cancellation' was an
    idealized-FE artifact (user caught the rigid mount on the rendered part). It
    must NOT be offered by the generator."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.template_generate import list_templates, generate_compact
    assert "guided_reducer" not in list_templates()
    cands = generate_compact(target_ratio=100.0, budget=24, seed=1, refine=0)
    assert all(c.template != "guided_reducer" for c in cands)
