"""Regression for blade-native ground-structure mechanism SYNTHESIS.

``mechanism_synthesis.synthesize_mechanism`` INVENTS a displacement-inverter blade
topology from scratch (Sigmund MPE + adjoint + OC/SIMP) and verifies it at realized
continuum fidelity. The realized verification is a 109k-node continuum solve (~25 s),
so the verified path is ``slow``-marked. The fast tests (fail-closed contract,
determinism, beam-fidelity convergence) run without the realized solve.

Honest tier asserted here: the method is NARROW (inverter target only; fails closed
on ratio/guide/redirector targets) and ``verified`` is True ONLY when the comp
gate-passes AND inverts at realized fidelity. Bands are loose by design.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.mechanism_synthesis import (
    MechanismSynthesisResult,
    build_synth_inverter,
    synthesize_mechanism,
)

INVERTER = {"kind": "inverter", "input_axis": "x", "output_axis": "x"}


# ---------------------------------------------------------------------------
# Fast tests (no realized-FEA solve)
# ---------------------------------------------------------------------------

def test_inverter_converges_at_beam_fidelity():
    """The search converges to a connected, strongly-inverting, NON-trivial blade
    topology at beam fidelity (verify=False keeps it fast)."""
    r = synthesize_mechanism(INVERTER, seed=0, verify=False)
    assert isinstance(r, MechanismSynthesisResult)
    assert r.converged is True
    assert isinstance(r.composition, Composition)
    # NON-trivial topology: more than a single column/strut, but a sparse mechanism
    # (not a dense blob). The proven result is 8 blades.
    assert 3 <= r.n_blades <= 20
    # beam-fidelity inversion: output opposite-signed to input, near 1:1 (loose band)
    assert r.beam_advantage is not None
    assert r.beam_advantage > 0.5
    # verify=False ⇒ NOT verified (fail-closed: no realized evidence)
    assert r.verified is False
    # every module is a manufacturable straight blade
    assert all(m.module_id == "fixed_guided_blade" for m in r.composition.modules)
    # input + output + at least one mount anchor present
    roles = [a.role for a in r.composition.anchors]
    assert roles.count("input") == 1 and roles.count("output") == 1
    assert roles.count("mount") >= 1


def test_determinism_for_fixed_seed():
    """A fixed seed (+ fixed grid knobs) gives an identical invented topology."""
    r1 = synthesize_mechanism(INVERTER, seed=3, verify=False)
    r2 = synthesize_mechanism(INVERTER, seed=3, verify=False)
    assert r1.n_blades == r2.n_blades
    assert r1.beam_advantage == pytest.approx(r2.beam_advantage, rel=1e-9, abs=1e-12)
    # the exact blade list (node pairs + positions) matches
    mods1 = [(m.module_id, round(m.x_mm, 6), round(m.y_mm, 6), round(m.rotation_deg, 4))
             for m in r1.composition.modules]
    mods2 = [(m.module_id, round(m.x_mm, 6), round(m.y_mm, 6), round(m.rotation_deg, 4))
             for m in r2.composition.modules]
    assert mods1 == mods2


def test_fail_closed_unsupported_target_does_not_raise():
    """Captured-negative target classes (ratio / guide / redirector) FAIL CLOSED:
    a result with converged=False, verified=False, composition=None — NOT a raise,
    NOT an unverified mechanism dressed as success."""
    for bad in (
        {"kind": "ratio", "target_ratio": 5.0},          # amplifier — gray-loss
        {"kind": "guide", "input_axis": "y", "output_axis": "y"},  # guide — no constraint
        {"kind": "redirector", "input_axis": "x", "output_axis": "y"},  # redirect collapse
        {"kind": "inverter", "input_axis": "y", "output_axis": "y"},  # unvalidated axes
    ):
        r = synthesize_mechanism(bad, seed=0)
        assert r.converged is False
        assert r.verified is False
        assert r.composition is None
        assert "no-go" in r.notes or "unsupported" in r.notes


def test_verified_only_when_gate_and_inversion_hold():
    """The fail-closed CONTRACT (cheap, structural): on ANY result, verified ⇒
    gate_passed AND realized inversion (opposite sign, |advantage| >= 0.5). This
    holds for verify=False (verified stays False) without the slow solve."""
    r = synthesize_mechanism(INVERTER, seed=0, verify=False)
    if r.verified:
        assert r.gate_passed and r.realized_inverts
        assert r.realized_signed_advantage is not None
        assert abs(r.realized_signed_advantage) >= 0.5
    else:
        # verify=False path: no realized claim was made
        assert r.gate_passed is False and r.realized_inverts is False


def test_registry_builder_pinned_to_validated_config():
    """Registry trap guard (Codex High, 2026-06-18): the ``synth_inverter`` registry
    adapter is PINNED to its single validated config. Default/no-op/identical params
    build the validated geometry; ANY deviating param RAISES rather than serving an
    unverified variant under 'validated architecture' metadata."""
    # default + explicit-identical params build the validated geometry
    c_default = build_synth_inverter(None)
    c_identical = build_synth_inverter({"seed": 0, "nx": 4, "ny": 5, "spacing": 30.0})
    assert all(m.module_id == "fixed_guided_blade" for m in c_default.modules)
    assert len(c_default.modules) == len(c_identical.modules)
    # any deviating param is refused (would be an unverified variant)
    for bad in ({"seed": 1}, {"nx": 5}, {"ny": 4}, {"spacing": 25.0}):
        with pytest.raises(ValueError, match="pinned to its single validated"):
            build_synth_inverter(bad)


# ---------------------------------------------------------------------------
# Slow test (the decisive realized-FEA verification)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_inverter_verified_at_realized_fidelity():
    """DECISIVE: the invented inverter gate-passes AND inverts at realized continuum
    fidelity, so verified=True. The fail-closed contract holds (verified ⇒
    gate+inversion)."""
    r = synthesize_mechanism(INVERTER, seed=0, verify=True)
    assert r.converged is True
    assert r.verified is True
    # the contract: verified implies gate-pass + realized inversion
    assert r.gate_passed is True
    assert r.realized_inverts is True
    assert r.realized_signed_advantage is not None
    # inverts strongly at realized fidelity (proven ~0.995; loose floor)
    assert r.realized_signed_advantage > 0.5
    # the realized signed solve confirms opposite-signed output-x
    rs = r.detail["realized_signed"]
    assert rs["input_x_mm"] * rs["output_x_mm"] < 0.0
    # non-trivial invented topology, manufacturable blades
    assert 3 <= r.n_blades <= 20
    assert all(m.module_id == "fixed_guided_blade" for m in r.composition.modules)
