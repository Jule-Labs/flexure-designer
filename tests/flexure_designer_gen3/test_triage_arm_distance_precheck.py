"""Tests for the Day 35 triage-stage lever arm-distance precheck.

Background
----------

Day 33/34 production search runs revealed a bookkeeping pattern: pymoo
parameter mutations to ``input_arm_mm`` / ``output_arm_mm`` occasionally
produce arm sums whose distance from source-body centroid to target-body
centroid falls outside the H1 nonlinear compiler's tolerance band. The
H1 compiler raises ``LeverGeometryMismatch``. Until Day 35, those
candidates passed the PRBM-style ``triage()`` check (which never
inspected arm distances), reached ``LINEAR_EVALUATED`` status by way of
linear FEA, then failed at the H1 verification step — wasting one full
linear FEA evaluation per defective candidate.

This file pins the contract: arm-distance mismatches are detected at
**triage** time, before any linear FEA, with a typed rejection_reason
the archive can audit. The tolerance formula MUST mirror
``nonlinear_compiler._compile_lever`` exactly:

    tolerance_mm = max(0.1, 0.01 * arm_total)
    reject if abs(geom_distance - arm_total) > tolerance_mm

so the precheck and the verifier agree on the gate.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3 import nonlinear_compiler
from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.nonlinear_compiler import LeverGeometryMismatch
from flexure_designer_gen3.search import GenomeBundle, decode_genome, encode_genome
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    ParasiticLimit,
    PassiveBodySpec,
    Region,
    RigidBodyLimit,
)
from flexure_designer_gen3.triage import (
    TriageVerdict,
    triage,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_PRECHECK_REASON_PREFIX = "LEVER_ARM_GEOMETRY_MISMATCH"
_PRECHECK_STAGE = "triage_lever_arm_geometry"


def _build_canonical_lever_spec_for_triage() -> FlexureProblemSpec:
    """Minimal spec with input/output passive bodies + 5:1 motion transform."""
    mount_band = Region(0.0, 0.0, 80.0, 5.0)
    input_pad = Region(15.0, 10.0, 25.0, 15.0)  # centroid (20, 12.5)
    output_pad = Region(45.0, 10.0, 55.0, 15.0)  # centroid (50, 12.5)
    return FlexureProblemSpec(
        name="canonical_lever_triage",
        domain_width_mm=80.0,
        domain_height_mm=30.0,
        plate_thickness_mm=5.0,
        material_name="Al6061T6",
        mounts=(mount_band,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_pad, "output"),
        ),
        load_cases=(LoadCaseSpec(name="probe", forces=(("input", "y", 0.75),)),),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.01, band_pct=20.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=0.2,  # 5:1 amplifier (output is 5x input)
                sign="opposite",
                tolerance_pct=20.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(port="output", intended_dof="y", forbidden_dof="x", max_ratio=0.1),
        ),
        rigid_body_limits=(
            RigidBodyLimit(port="output", max_tilt_to_stroke_rms=1.0),
        ),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
    )


def _build_lever_candidate_with_arms_and_layout(
    *,
    input_arm_mm: float,
    output_arm_mm: float,
    geometric_distance_mm: float,
    family_id: str = "lever_then_compound",
) -> ArchitectureCandidate:
    """Hand-craft an architecture whose lever endpoints sit a CHOSEN
    geometric distance apart (independent of the parameter arm sum).

    Layout is purely along the +x direction at y=12.5; the input pad
    centroid sits at (20, 12.5); the output pad centroid sits at
    (20 + ``geometric_distance_mm``, 12.5). The lever's ``input_arm_mm``
    and ``output_arm_mm`` are passed verbatim — the precheck must compare
    arm sum vs geometric distance and reject when they disagree beyond
    tolerance.
    """
    input_centroid_x = 20.0
    output_centroid_x = input_centroid_x + geometric_distance_mm
    input_region = Region(input_centroid_x - 5.0, 10.0, input_centroid_x + 5.0, 15.0)
    output_region = Region(output_centroid_x - 2.0, 10.0, output_centroid_x + 2.0, 15.0)
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="input", role="input", region_hint=input_region),
        RigidBodyNode(name="output", role="output", region_hint=output_region),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": input_arm_mm,
                "output_arm_mm": output_arm_mm,
                "pivot_thickness_mm": 0.5,
                "lever_thickness_mm": 5.0,
            },
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params={
                "blade_length_mm": 10.0,
                "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2,
                "blade_spacing_mm": 20.0,
            },
        ),
    )
    return ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )


def _compile_skipping_lever_check(spec, candidate):
    """Compile a candidate even when the precheck would now reject it.

    The precheck lives inside ``triage()``, NOT inside ``compile_candidate``,
    so ``compile_candidate`` always succeeds on geometry-mismatched inputs.
    This helper exists for symmetry with the way callers think about the
    pipeline (compile -> triage).
    """
    return compile_candidate(spec, candidate)


# ---------------------------------------------------------------------------
# (a) Stage-A mismatch — lever_then_compound
# ---------------------------------------------------------------------------


def test_triage_rejects_lever_arm_distance_mismatch_stage_a():
    """Stage-A pattern from Day 34 cand_0095 (32.3 mm geom vs 35.0 mm sum,
    ~7.7% mismatch — outside the max(0.1, 0.01*arm_total)=0.350 mm band).

    Triage must reject at the new stage with a rejection_reason that
    starts with the typed precheck prefix, AND the H1 compiler must
    independently raise ``LeverGeometryMismatch`` on the same candidate
    (so we know precheck + verifier agree on the gate).
    """
    spec = _build_canonical_lever_spec_for_triage()
    # Geometry fixed at 32.3 mm (matches Day 34 cand_0095); arm sum 35.0 mm.
    candidate = _build_lever_candidate_with_arms_and_layout(
        input_arm_mm=10.0,
        output_arm_mm=25.0,
        geometric_distance_mm=32.3,
    )
    compiled = compile_candidate(spec, candidate)

    result = triage(spec, compiled)

    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == _PRECHECK_STAGE, (
        f"expected rejection_stage={_PRECHECK_STAGE!r}, got {result.rejection_stage!r}"
    )
    assert _PRECHECK_REASON_PREFIX in result.reason, (
        f"reason should be tagged with {_PRECHECK_REASON_PREFIX!r}: {result.reason!r}"
    )
    # Cross-check: the H1 verifier rejects this same candidate.
    with pytest.raises(LeverGeometryMismatch):
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )


# ---------------------------------------------------------------------------
# (b) Stage-B mismatch — compound_then_lever
# ---------------------------------------------------------------------------


def test_triage_rejects_lever_arm_distance_mismatch_stage_b():
    """Stage-B pattern from Day 34 cand_0011 (37.5 mm geom vs 72.0 mm sum,
    ~92% mismatch). Use a stage-B family (``compound_then_lever``)."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_then_lever", spec=spec)

    # Mutate stage_b_lever arm parameters to a sum (~72 mm) far larger than
    # the carrier->output geometric distance the seed layout established.
    bundle = encode_genome(candidate)
    keys = bundle.parameter_keys
    values = list(bundle.parameter_values)
    # Read seed arm sum to confirm the mutation actually exits the tolerance.
    seed_in = None
    seed_out = None
    new_in = 35.0
    new_out = 37.0
    for i, (edge_name, param_name) in enumerate(keys):
        if edge_name == "stage_b_lever" and param_name == "input_arm_mm":
            seed_in = values[i]
            values[i] = new_in
        elif edge_name == "stage_b_lever" and param_name == "output_arm_mm":
            seed_out = values[i]
            values[i] = new_out
    assert seed_in is not None and seed_out is not None
    new_sum = new_in + new_out  # 72 mm
    assert abs(new_sum - (seed_in + seed_out)) > 5.0, (
        "test must actually mutate the arm sum away from seed"
    )

    mutated_bundle = GenomeBundle(
        family_id=bundle.family_id,
        parameter_keys=bundle.parameter_keys,
        parameter_values=tuple(values),
        bodies=bundle.bodies,
        flexure_skeleton=bundle.flexure_skeleton,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
        frozen_params=bundle.frozen_params,
        genome_active_params_by_edge=bundle.genome_active_params_by_edge,
    )
    mutated = decode_genome(mutated_bundle)
    compiled = compile_candidate(spec, mutated)

    # The seed-time carrier hint is preserved (stage-B carrier hint is set
    # by the family factory in compound_then_lever and is NOT regenerated
    # by ``_regenerate_lever_dependent_region_hints`` which currently
    # targets only stage-A levers); so the geometric distance stays at
    # the seed value while the arm sum has jumped to 72 mm. Triage MUST
    # reject this with the new precheck.
    result = triage(spec, compiled)

    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == _PRECHECK_STAGE
    assert _PRECHECK_REASON_PREFIX in result.reason
    # Identify the offending edge name in the rejection reason.
    assert "stage_b_lever" in result.reason

    # Cross-check: the H1 verifier rejects the same candidate.
    with pytest.raises(LeverGeometryMismatch):
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )


# ---------------------------------------------------------------------------
# (c) Inside-tolerance accept
# ---------------------------------------------------------------------------


def test_triage_accepts_lever_within_tolerance():
    """A lever whose arm-sum is within the 1%-or-0.1mm band must pass the
    arm-distance precheck. Construct one candidate at exactly 0.99 *
    tolerance and a second exactly at 0 mismatch; both must reach the
    downstream architecture-spec gate without arm-precheck rejection.
    """
    spec = _build_canonical_lever_spec_for_triage()
    arm_sum = 30.0
    tolerance = max(0.1, 0.01 * arm_sum)  # mirror the verifier formula
    inside = 0.99 * tolerance
    # On-the-line case: distance == arm_sum exactly.
    on_line = _build_lever_candidate_with_arms_and_layout(
        input_arm_mm=5.0,
        output_arm_mm=25.0,
        geometric_distance_mm=arm_sum,
    )
    compiled_on_line = compile_candidate(spec, on_line)
    res_on_line = triage(spec, compiled_on_line)
    # Accept (or reject for some other downstream reason — but NOT for arm).
    assert res_on_line.rejection_stage != _PRECHECK_STAGE, (
        f"on-line candidate must not be arm-precheck rejected: {res_on_line.reason}"
    )
    # Just-inside case: distance differs from arm_sum by 0.99 * tolerance.
    just_inside = _build_lever_candidate_with_arms_and_layout(
        input_arm_mm=5.0,
        output_arm_mm=25.0,
        geometric_distance_mm=arm_sum + inside,
    )
    compiled_just_inside = compile_candidate(spec, just_inside)
    res_just_inside = triage(spec, compiled_just_inside)
    assert res_just_inside.rejection_stage != _PRECHECK_STAGE, (
        f"just-inside-tolerance candidate must not be arm-precheck rejected: "
        f"{res_just_inside.reason}"
    )

    # And the H1 verifier also accepts both (no LeverGeometryMismatch).
    nonlinear_compiler.compile_nonlinear_model(
        compiled_on_line, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )
    nonlinear_compiler.compile_nonlinear_model(
        compiled_just_inside, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )


# ---------------------------------------------------------------------------
# (d) Precheck must use post-regeneration centroids
# ---------------------------------------------------------------------------


def test_triage_precheck_uses_post_regeneration_centroids():
    """``_regenerate_lever_dependent_region_hints`` rebuilds the carrier
    hint from CURRENT genome arm parameters. The arm-distance precheck
    must read centroids AFTER that regeneration, not before — otherwise
    every mutated stage-A candidate would falsely fail the precheck.

    Procedure: take the canonical lever_then_compound seed, mutate the
    arm parameters by a moderate amount that the regeneration absorbs
    (so geom_distance == arm_sum after regen, well within tolerance),
    and assert triage does NOT reject on arm grounds.
    """
    spec = wli_v0_spec()
    seed = build_composite_candidate("lever_then_compound", spec=spec)
    bundle = encode_genome(seed)
    keys = bundle.parameter_keys
    values = list(bundle.parameter_values)
    # Mutate arm params well within the schema range AND well within
    # what the regen layout can host.
    new_in = 12.0
    new_out = 13.0
    for i, (edge_name, param_name) in enumerate(keys):
        if param_name == "input_arm_mm":
            values[i] = new_in
        elif param_name == "output_arm_mm":
            values[i] = new_out
    mutated_bundle = GenomeBundle(
        family_id=bundle.family_id,
        parameter_keys=bundle.parameter_keys,
        parameter_values=tuple(values),
        bodies=bundle.bodies,
        flexure_skeleton=bundle.flexure_skeleton,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
        frozen_params=bundle.frozen_params,
        genome_active_params_by_edge=bundle.genome_active_params_by_edge,
    )
    mutated = decode_genome(mutated_bundle)
    compiled = compile_candidate(spec, mutated)

    result = triage(spec, compiled)

    # Must NOT be arm-precheck rejected (regeneration kept geometry honest).
    assert result.rejection_stage != _PRECHECK_STAGE, (
        f"post-regeneration mutation should pass arm precheck; instead got "
        f"{result.rejection_stage!r}: {result.reason!r}"
    )
    # And the H1 verifier confirms.
    nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )


# ---------------------------------------------------------------------------
# (e) Lever-free families are not false-rejected
# ---------------------------------------------------------------------------


def test_triage_precheck_does_not_reject_compound_only_or_stacked_compound():
    """Compound-only and stacked-compound families have no lever edges, so
    the precheck must be a no-op and never produce a lever-arm rejection.
    """
    spec = wli_v0_spec()
    for family_id in ("compound_only", "stacked_compound"):
        candidate = build_composite_candidate(family_id, spec=spec)
        compiled = compile_candidate(spec, candidate)
        result = triage(spec, compiled)
        assert result.rejection_stage != _PRECHECK_STAGE, (
            f"family {family_id!r} has no lever edges and must never be "
            f"arm-precheck-rejected; got reason={result.reason!r}"
        )


# ---------------------------------------------------------------------------
# (f) Day 34 verify_top_n picks: regression — would now reject at triage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_id,family,input_arm,output_arm,geometric_distance",
    [
        # cand_0095 (Day 34): stage_a 32.300 mm geom vs 35.009 mm arm sum
        ("cand_0095", "lever_then_compound", 10.0, 25.009, 32.300),
        # cand_0011 (Day 34): stage_b 37.549 mm geom vs 72.052 mm arm sum
        # We model this as a stage-A pattern in the canonical spec since the
        # mismatch geometry is the load-bearing signal. The precheck cares
        # about arm sum vs source-target distance regardless of stage.
        ("cand_0011_pattern", "lever_then_compound", 35.0, 37.052, 37.549),
        # POLISH_REJECTED reverify failure: 51.220 mm vs ~ 65 mm arm sum
        ("polish_reject_a", "lever_then_compound", 32.0, 33.0, 51.220),
        # POLISH_REJECTED reverify failure: 55.776 mm vs ~ 75 mm arm sum
        ("polish_reject_b", "lever_then_compound", 37.0, 38.0, 55.776),
    ],
)
def test_triage_rejects_day34_verify_top_n_picks(
    case_id, family, input_arm, output_arm, geometric_distance
):
    """All four Day 34 verify_top_n picks (or representative reproductions
    thereof) must now be rejected at TRIAGE — not LINEAR_EVALUATED — so
    they never consume FEA cycles.
    """
    spec = _build_canonical_lever_spec_for_triage()
    # Sanity: arm-sum vs geom_distance mismatch must exceed the verifier's
    # tolerance, otherwise the test does not exercise the precheck.
    arm_sum = input_arm + output_arm
    tolerance = max(0.1, 0.01 * arm_sum)
    assert abs(geometric_distance - arm_sum) > tolerance, (
        f"{case_id}: test fixture does not actually exceed the tolerance"
    )

    candidate = _build_lever_candidate_with_arms_and_layout(
        input_arm_mm=input_arm,
        output_arm_mm=output_arm,
        geometric_distance_mm=geometric_distance,
        family_id=family,
    )
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)

    assert result.verdict == TriageVerdict.REJECT
    assert result.rejection_stage == _PRECHECK_STAGE, (
        f"{case_id}: expected stage {_PRECHECK_STAGE!r}, got "
        f"{result.rejection_stage!r}"
    )
    assert _PRECHECK_REASON_PREFIX in result.reason
