"""Family-aware witness sign semantics.

Phase H follow-up (2026-05-08 H6 corrected reviewer packet, Finding 1):
``_emit_witness_transforms()`` previously copied the top-level transform
sign into every per-stage witness. Composite families whose stages
legitimately invert direction (lever stages flip; compound stages in
some compositions flip too) were therefore mis-recorded as ``sign_ok =
False`` even when each stage behaved physically correctly.

This test module pins per-edge expected signs for every composite family
the architecture library registers. The expected signs are the family's
canonical kinematics — not the top-level transform sign and not the
edge-primitive's intrinsic sign.

Per-family/per-edge expected signs (canonical):

* ``compound_only`` — single edge, no witnesses emitted.
* ``lever_then_compound`` — input→carrier opposite, carrier→output opposite
  (top-level same: two flips compose).
* ``stacked_compound`` — input→carrier same, carrier→output same.
* ``compound_then_lever`` — input→carrier same, carrier→output opposite
  (top-level opposite: single net flip).
* ``lever_then_lever`` — input→carrier opposite, carrier→stage_b_output
  opposite, stage_b_output→output same (top-level same).

The compound-stage-flips-in-lever_then_compound observation is the
empirical fingerprint from Day 33 H6 (see
``docs/experiments/2026-05-08-gen3-v1-day33-phase-h-bounded-negative.md``).
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.wli_v0 import wli_v0_spec


# Canonical per-family per-witness-edge expected sign table. Keyed by
# family_id, then by the FlexureEdge.name the family factory generates.
# Values are MotionTransform.sign labels: "same" or "opposite".
EXPECTED_WITNESS_SIGNS: dict[str, dict[str, str]] = {
    "compound_only": {},  # no witnesses
    "lever_then_compound": {
        "stage_a_lever": "opposite",
        "stage_b_compound_parallelogram": "opposite",
    },
    "stacked_compound": {
        "stage_a_compound_parallelogram": "same",
        "stage_b_compound_parallelogram": "same",
    },
    "compound_then_lever": {
        "stage_a_compound_parallelogram": "same",
        "stage_b_lever": "opposite",
    },
    "lever_then_lever": {
        "stage_a_lever": "opposite",
        "stage_b_lever": "opposite",
        "stage_b_coupler": "same",
    },
    "parallel_guide": {},  # Day 81 Q49 (b); single-stage compound translation
}


def _compile_family(family_id: str):
    spec = wli_v0_spec()
    candidate = build_composite_candidate(family_id, spec=spec)
    return spec, candidate, compile_candidate(spec, candidate)


@pytest.mark.parametrize("family_id", sorted(EXPECTED_WITNESS_SIGNS.keys()))
def test_witness_signs_per_family(family_id: str):
    """For each composite family, the compiler emits witness MotionTransforms
    whose ``sign`` field matches the family's canonical kinematics, NOT the
    top-level transform sign.

    Coverage:

    * Each generated witness must map back to a known edge in the family's
      flexure list.
    * Each generated witness must carry the expected sign.
    * If the family declares zero witness entries (``compound_only``), the
      compiler must emit zero witness motion_transforms.
    """
    expected = EXPECTED_WITNESS_SIGNS[family_id]
    spec, candidate, compiled = _compile_family(family_id)

    if not expected:
        assert compiled.witness_motion_transforms == (), (
            f"family {family_id!r} expected zero witnesses, got "
            f"{[(w.input_port, w.output_port) for w in compiled.witness_motion_transforms]}"
        )
        return

    # Map edge name -> (source, target) for endpoint lookup.
    edge_endpoints = {e.name: (e.source, e.target) for e in candidate.flexures}

    # Build the witness lookup keyed by (input_port, output_port).
    witness_by_endpoints = {
        (w.input_port, w.output_port): w for w in compiled.witness_motion_transforms
    }

    for edge_name, expected_sign in expected.items():
        if edge_name not in edge_endpoints:
            pytest.fail(
                f"family {family_id!r}: declared witness sign for edge "
                f"{edge_name!r} but the family produced no such edge "
                f"(edges: {sorted(edge_endpoints)})"
            )
        src, tgt = edge_endpoints[edge_name]
        key = (src, tgt)
        if key not in witness_by_endpoints:
            pytest.fail(
                f"family {family_id!r}: edge {edge_name!r} ({src} -> {tgt}) "
                f"did not produce a witness MotionTransform "
                f"(witness endpoints: {sorted(witness_by_endpoints)})"
            )
        got = witness_by_endpoints[key].sign
        assert got == expected_sign, (
            f"family {family_id!r}: witness {edge_name!r} ({src} -> {tgt}) "
            f"sign {got!r} != expected {expected_sign!r} "
            f"(family-aware witness-sign metadata)"
        )

    # Sanity: every emitted witness has a row in the expected table.
    declared_endpoints = {edge_endpoints[name] for name in expected}
    for key in witness_by_endpoints:
        assert key in declared_endpoints, (
            f"family {family_id!r}: compiler emitted unexpected witness "
            f"{key!r} not declared in EXPECTED_WITNESS_SIGNS"
        )


def test_witness_signs_for_lever_then_compound_match_h6_fingerprint():
    """Day 33 H6 fingerprint regression.

    The corrected H6 archive (see
    ``docs/experiments/2026-05-08-gen3-v1-day33-phase-h-bounded-negative.md``)
    records lever_then_compound with each stage opposite-signed:

        input → carrier signed_ratio ≈ -2.0  (lever stage)
        carrier → output signed_ratio ≈ -0.5 (compound stage in this composition)

    With family-aware witness signs, both witnesses must declare
    ``sign="opposite"`` so the H5 sign_ok check passes against the
    physically-correct stage behavior. (Pre-fix the witnesses inherited
    the top-level "same" sign and recorded sign_ok=False.)
    """
    spec, candidate, compiled = _compile_family("lever_then_compound")
    by_endpoints = {
        (w.input_port, w.output_port): w for w in compiled.witness_motion_transforms
    }
    assert ("input", "carrier") in by_endpoints
    assert ("carrier", "output") in by_endpoints
    assert by_endpoints[("input", "carrier")].sign == "opposite"
    assert by_endpoints[("carrier", "output")].sign == "opposite"
    # Top-level transform sign is preserved separately on spec.motion_transforms;
    # the witnesses do NOT inherit it.
    top = spec.motion_transforms[0]
    assert top.sign == "same"
