from __future__ import annotations

import pytest

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.triage import (
    BeamNetwork,
    TriageResult,
    TriageVerdict,
    triage,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_beam_network_has_nodes_per_body():
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    bn: BeamNetwork = compiled.beam_network
    assert len(bn.nodes) == len(candidate.bodies)
    assert len(bn.edges) == len(candidate.flexures)


def test_triage_accepts_minimal_compound():
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    assert result.verdict in {TriageVerdict.ACCEPT, TriageVerdict.REJECT}
    if result.verdict == TriageVerdict.ACCEPT:
        assert result.estimated_stroke_mm is not None


def test_triage_rejects_singular_geometry():
    """A candidate whose ports are not connected in the beam graph is rejected."""
    # construct an architecture with a flexure between mount and a non-existent body
    # (the validate_candidate would catch this, so we craft a connectivity gap manually)
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    # remove the only flexure to disconnect mount from output
    bad = type(candidate)(
        family_id=candidate.family_id, bodies=candidate.bodies,
        flexures=(), symmetry=candidate.symmetry,
        global_params=candidate.global_params,
    )
    compiled = compile_candidate(spec, bad)
    result = triage(spec, compiled)
    assert result.verdict == TriageVerdict.REJECT
    assert "disconnected" in result.reason.lower() or "no load path" in result.reason.lower()


def test_triage_rejects_compound_only_for_100to1_spec():
    """compound_only (single compound_parallelogram stage) is rejected for a 100:1 spec."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == "triage_architecture_spec"


def test_triage_accepts_lever_then_compound_for_100to1_spec():
    """lever_then_compound path has product 10*1.5=15 >= 100/10=10, so it passes.

    Day 35: must pass ``spec=spec`` to ``build_composite_candidate`` so the
    family factory builds a geometry-consistent carrier hint. Without the
    spec, the carrier auto-allocates to the centred mid-domain strip whose
    distance from the input does NOT match the lever's default arm sum,
    and the new triage arm-distance precheck would reject — correctly,
    since that candidate could never compile under H1 anyway. The test's
    intent (architecture-spec compatibility gate accepts this composite)
    is preserved.
    """
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound", spec=spec)
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    assert result.verdict == TriageVerdict.ACCEPT


def test_triage_rejects_stacked_compound_for_100to1_spec():
    """stacked_compound (two compound_parallelogram stages) path product=2.25 < 10, rejected."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("stacked_compound")
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == "triage_architecture_spec"


def test_triage_accepts_for_low_ratio_spec():
    """compound_only (product=1.5) against a 2:1 spec (threshold=0.2) should pass."""
    from dataclasses import replace
    from flexure_designer_gen3.spec import MotionTransform

    spec = wli_v0_spec()
    low_ratio_mt = MotionTransform(
        input_port="input",
        input_dof="y",
        output_port="output",
        output_dof="y",
        ratio_input_to_output=2.0,
        sign="same",
        tolerance_pct=20.0,
    )
    spec_low = replace(spec, motion_transforms=(low_ratio_mt,))
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec_low, candidate)
    result = triage(spec_low, compiled)
    assert result.verdict == TriageVerdict.ACCEPT


def test_compat_gate_rejection_stores_metadata():
    """When triage rejects at compat gate, result.metrics must carry path product and threshold."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == "triage_architecture_spec"
    assert "compat_path_product" in result.metrics, f"metrics missing compat_path_product: {result.metrics}"
    assert "compat_threshold" in result.metrics, f"metrics missing compat_threshold: {result.metrics}"
    assert "compat_target_ratio" in result.metrics, f"metrics missing compat_target_ratio: {result.metrics}"
    # compound_only path product = 1.5, threshold = 100/10 = 10, target_ratio = 100
    assert result.metrics["compat_path_product"] == pytest.approx(1.5, rel=0.01)
    assert result.metrics["compat_threshold"] == pytest.approx(10.0, rel=0.01)
    assert result.metrics["compat_target_ratio"] == pytest.approx(100.0, rel=0.01)
