"""Q-AUDIT-GAIN-MISMATCH (a): non-gating PRBM-vs-coupled-FE gain warning (> 25 %)."""
from __future__ import annotations

from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.examples import get_example

from .test_compound_parallelogram_composition import _single_blade_series


def _gain_warnings(r):
    return [w for w in r.composition_warnings if "PRBM chain gain" in w]


def test_mismatching_composition_warns_and_dict_carries_field():
    r = audit_composition(_single_blade_series())
    assert r.gain_mismatch_frac is not None and r.gain_mismatch_frac > 0.25
    assert len(_gain_warnings(r)) == 1
    d = audit_to_dict(r)
    assert d["gain_mismatch_frac"] == r.gain_mismatch_frac
    assert any("PRBM chain gain" in w for w in d["composition_warnings"])


def test_matching_composition_has_no_warning():
    r = audit_composition(get_example("parallel_guide"))
    assert r.gain_mismatch_frac is not None and r.gain_mismatch_frac <= 0.25
    assert _gain_warnings(r) == []


def test_warning_does_not_change_badge():
    # Census (2026-11-11): this fixture is audit-valid under the stroke-matched default
    # despite the 4.0 vs 1.0 gain disagreement; the warning must not flip it.
    r = audit_composition(_single_blade_series())
    assert _gain_warnings(r)
    assert r.badge == "audit-valid"
