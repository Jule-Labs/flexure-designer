"""Tests for the Phase H H2 lever-grammar fix.

The Phase H H2 reviewer packet
(``docs/reviewer/2026-05-07-phase-h-h2-kinematic-degeneracy-reviewer-packet.md``)
identified that the existing ``lever_then_compound`` family compiled to a
colinear axial train with zero perpendicular moment arm, producing an H2
transform ratio of exactly 1.0:1 — i.e., a kinematic degenerate ``lever``
that cannot amplify or reduce motion.

This test file freezes three guarantees added by the lever-grammar fix:

1. **Canonical nondegenerate smoke**: a hand-crafted minimal lever
   architecture — input port off-axis from carrier, pivot proportionally
   placed by ``input_arm_mm`` / ``output_arm_mm``, pivot translationally
   grounded — produces an H2 amplification ratio that is meaningfully
   different from 1.0 and within an order of magnitude of the geometric
   arm ratio.

2. **Compile-time arm-distance assertion**: lever frame elements must
   satisfy ``abs(geometric_distance(node_a, node_b) - elem.length_mm) <
   tolerance`` so the architecture parameter (``input_arm_mm`` /
   ``output_arm_mm``) cannot silently disagree with the geometry the H2
   solver actually uses.

3. **Degeneracy rejection**: a lever whose perpendicular moment arm falls
   below the spec's fabrication ``min_feature_mm`` is rejected with a
   typed exception so the search cannot rediscover the colinear pathology.

Layout choice (documented per the reviewer's "How I Would Fix The Grammar"):

- ``input`` body sits at WLI v0's spec position (centroid x = 40, y = 11
  for the production case) or at a hand-chosen position for primitive
  fixtures.
- ``pivot`` lives at ``(input_x + input_arm_mm, input_y)`` — purely
  perpendicular to the +y load direction so the load creates a real
  moment arm.
- ``carrier`` lives at ``(input_x + input_arm_mm + output_arm_mm,
  input_y)``, i.e., on the opposite side of the pivot from the input.
  This convention picks the SIGN-FLIPPING (force-amplifying) lever
  geometry: a +y input load drives the input arm down at the input port
  and up at the output port (or vice versa). The implied geometric
  amplification is ``output_arm_mm / input_arm_mm``.
- The pivot's translational DOFs (ux, uy) are grounded via the H1
  side-channel ``get_pivot_grounded_dofs``; only the rotational DOF
  (theta) participates in the lever's kinematic ratio, restrained by
  ``K_theta = E * I_pivot / L_pivot``.

Note on H2 ratio convention used in this file:

    h2_amplification = abs(output_uy / input_uy)

is the natural quantity for a lever (output displacement per unit input
displacement). The day-31 sign tests in ``test_nonlinear_h2.py`` use the
inverse convention (``input_uy / output_uy``); both are valid and the
canonical lever fixture below makes the distinction explicit.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3 import nonlinear, nonlinear_compiler
from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    LeverGeometryMismatch,
    LeverDegenerateError,
)
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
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


# ---------------------------------------------------------------------------
# Canonical nondegenerate lever fixture
# ---------------------------------------------------------------------------
#
# The canonical 5:1 lever helpers used to live here. They were extracted
# to ``tests.flexure_designer_gen3._fixtures`` during the H3 code-quality
# pass so H3 tests no longer have to cross-import from this file. We
# re-export here so H2 tests (which import these names from this module)
# keep working unchanged.

from tests.flexure_designer_gen3._fixtures import (  # noqa: E402
    CANONICAL_GEOMETRIC_RATIO,
    CANONICAL_INPUT_ARM_MM,
    CANONICAL_OUTPUT_ARM_MM,
    _build_canonical_lever_candidate,
    _build_canonical_lever_spec,
)


# ---------------------------------------------------------------------------
# Test 1: canonical nondegenerate smoke
# ---------------------------------------------------------------------------


def test_canonical_lever_h2_amplification_is_nondegenerate_and_geometric():
    """A hand-crafted lever with input_arm_mm=5, output_arm_mm=25 must
    produce an H2 amplification ratio that:

    1. is meaningfully different from 1.0 (proves nondegenerate),
    2. is within one order of magnitude of the geometric ratio (5.0),
    3. has a sign that flips between input and output (lever inverts).
    """
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Tiny load to stay in the small-displacement regime.
    F = 0.75
    loads = {"input": (0.0, F, 0.0)}

    fixed_dofs = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    # Pivot translational grounding side-channel.
    fixed_dofs.extend(nonlinear_compiler.get_pivot_grounded_dofs(model))

    springs = nonlinear_compiler.get_pivot_moment_springs(model)
    result = solve_linear_frame(
        model, loads=loads, fixed_dofs=fixed_dofs, moment_springs=springs
    )

    input_uy = result.displacements_mm[result.dof_map["input"][1]]
    output_uy = result.displacements_mm[result.dof_map["output"][1]]
    assert abs(input_uy) > 1e-12, "input port did not displace under +y load"

    # Amplification convention: |output / input|.
    amplification = abs(output_uy / input_uy) if abs(input_uy) > 0.0 else 0.0

    # (1) Nondegenerate: ratio meaningfully != 1.0.
    assert abs(amplification - 1.0) > 0.5, (
        f"canonical lever produced amplification {amplification:.4f} too close to "
        f"1.0; geometry is still degenerate"
    )
    # H2 magnitude exceeds 1.5 (or its reciprocal) — the H2 magnitude sanity
    # gate adopted from the reviewer's Finding 4.
    assert amplification > 1.5 or amplification < (1.0 / 1.5), (
        f"canonical lever amplification {amplification:.4f} should be > 1.5 "
        f"(amplifier) or < 0.667 (reducer); got 1:1-like response"
    )

    # (2) Within an order of magnitude of the geometric ratio.
    assert (CANONICAL_GEOMETRIC_RATIO / 10.0) <= amplification <= (CANONICAL_GEOMETRIC_RATIO * 10.0), (
        f"canonical lever amplification {amplification:.4f} not within factor of 10 "
        f"of geometric expectation {CANONICAL_GEOMETRIC_RATIO}"
    )

    # (3) Sign flip across the pivot — input and output move in opposite y.
    assert math.copysign(1.0, input_uy) != math.copysign(1.0, output_uy), (
        f"canonical lever: input and output moved in same y direction "
        f"(input={input_uy:.3e}, output={output_uy:.3e}); a true lever should flip"
    )


# ---------------------------------------------------------------------------
# Test 2: compiled candidate carries provenance fields
# ---------------------------------------------------------------------------


def test_canonical_lever_compiled_candidate_records_moment_arms_and_geometric_ratio():
    """The compiled candidate must report the perpendicular moment arms
    and the geometric ratio implied by the layout. Search/triage and the
    H2 magnitude gate consume these fields; they MUST be present on every
    compiled lever-containing candidate after the fix.
    """
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()
    compiled = compile_candidate(spec, candidate)

    md = compiled.metadata
    assert "lever_input_moment_arm_mm" in md, (
        f"compiled.metadata missing 'lever_input_moment_arm_mm'; keys={sorted(md)}"
    )
    assert "lever_output_moment_arm_mm" in md
    assert "lever_geometric_ratio" in md

    # The canonical layout puts input/pivot/carrier colinear in x, so the
    # PERPENDICULAR moment arms (perpendicular to the +y load) are exactly
    # the parameter values input_arm_mm and output_arm_mm.
    assert md["lever_input_moment_arm_mm"] == pytest.approx(CANONICAL_INPUT_ARM_MM, rel=0.05)
    assert md["lever_output_moment_arm_mm"] == pytest.approx(CANONICAL_OUTPUT_ARM_MM, rel=0.05)
    assert md["lever_geometric_ratio"] == pytest.approx(CANONICAL_GEOMETRIC_RATIO, rel=0.05)


# ---------------------------------------------------------------------------
# Test 3: arm-distance assertion (geometry vs parameter)
# ---------------------------------------------------------------------------


def test_lever_arm_distance_assertion_fires_when_geometry_disagrees_with_parameter():
    """If the body region_hints place the lever endpoints at distances that
    disagree with input_arm_mm + output_arm_mm, the H1 compiler must raise
    a typed LeverGeometryMismatch.

    We build a candidate whose carrier sits *too close* to the input, so
    the geometric arm is shorter than the parameter sum, and assert the
    typed exception is raised.
    """
    spec = _build_canonical_lever_spec()
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(
            name="input",
            role="input",
            region_hint=Region(15.0, 10.0, 25.0, 15.0),  # centroid (20, 12.5)
        ),
        RigidBodyNode(
            name="output",
            role="output",
            # centroid (28, 12.5): only 8 mm from input centroid, but
            # input_arm_mm + output_arm_mm = 30 mm. Geometry must mismatch.
            region_hint=Region(26.0, 10.0, 30.0, 15.0),
        ),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": 5.0,
                "output_arm_mm": 25.0,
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
    candidate = ArchitectureCandidate(
        family_id="lever_then_compound",
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    compiled = compile_candidate(spec, candidate)
    with pytest.raises(LeverGeometryMismatch):
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )


# ---------------------------------------------------------------------------
# Test 4: degeneracy rejection (zero perpendicular moment arm)
# ---------------------------------------------------------------------------


def test_lever_rejects_zero_input_arm():
    """A lever whose perpendicular INPUT moment arm < min_feature_mm but
    output arm is fine must be rejected with a typed LeverDegenerateError
    naming the input arm.

    Per P2 finding #3 of the 2026-05-07 latest reviewer packet: the
    degeneracy check should be OR (either arm degenerate) rather than AND
    (both arms degenerate). This test pins the OR semantics for the input
    arm side.
    """
    spec = _build_canonical_lever_spec()
    # input_arm = 0.05 mm < min_feature_mm = 0.3; output_arm fine.
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(
            name="input",
            role="input",
            region_hint=Region(19.975, 10.0, 20.025, 15.0),  # centroid (20, 12.5)
        ),
        RigidBodyNode(
            name="output",
            role="output",
            region_hint=Region(45.0, 10.0, 55.0, 15.0),  # centroid (50, 12.5)
        ),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": 0.05,    # tiny — below min_feature_mm
                "output_arm_mm": 29.95,  # rest of distance from 20 to 50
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
                "blade_length_mm": 5.0,
                "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2,
                "blade_spacing_mm": 20.0,
            },
        ),
    )
    candidate = ArchitectureCandidate(
        family_id="lever_then_compound",
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    compiled = compile_candidate(spec, candidate)
    with pytest.raises(LeverDegenerateError) as excinfo:
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )
    assert "input" in str(excinfo.value).lower(), (
        f"degeneracy error must name 'input' arm; got: {excinfo.value}"
    )


def test_lever_rejects_zero_output_arm():
    """A lever whose perpendicular OUTPUT moment arm < min_feature_mm but
    input arm is fine must be rejected with a typed LeverDegenerateError
    naming the output arm.
    """
    spec = _build_canonical_lever_spec()
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(
            name="input",
            role="input",
            region_hint=Region(15.0, 10.0, 25.0, 15.0),  # centroid (20, 12.5)
        ),
        RigidBodyNode(
            name="output",
            role="output",
            region_hint=Region(49.975, 10.0, 50.025, 15.0),  # centroid (50, 12.5)
        ),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": 29.95,   # almost all of the 30mm distance
                "output_arm_mm": 0.05,   # tiny — below min_feature_mm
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
                "blade_length_mm": 5.0,
                "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2,
                "blade_spacing_mm": 20.0,
            },
        ),
    )
    candidate = ArchitectureCandidate(
        family_id="lever_then_compound",
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    compiled = compile_candidate(spec, candidate)
    with pytest.raises(LeverDegenerateError) as excinfo:
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )
    assert "output" in str(excinfo.value).lower(), (
        f"degeneracy error must name 'output' arm; got: {excinfo.value}"
    )


def test_lever_degeneracy_check_rejects_zero_moment_arm():
    """A lever whose input port and pivot are colinear with the load axis —
    i.e., zero perpendicular moment arm — must be rejected by the H1
    compiler with a typed LeverDegenerateError.

    We force the degenerate case by placing input and output at the same x
    so the H1 pivot ends up directly above the input. With +y load, the
    perpendicular (x) moment arm is zero.
    """
    spec = _build_canonical_lever_spec()
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(
            name="input",
            role="input",
            region_hint=Region(35.0, 8.0, 45.0, 14.0),  # centroid (40, 11)
        ),
        RigidBodyNode(
            name="output",
            role="output",
            region_hint=Region(35.0, 16.0, 45.0, 22.0),  # centroid (40, 19) -- same x
        ),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": 4.0,
                "output_arm_mm": 4.0,  # geometry is colinear in y; sum = 8 ~ |Δy|=8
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
                "blade_length_mm": 5.0,
                "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2,
                "blade_spacing_mm": 20.0,
            },
        ),
    )
    candidate = ArchitectureCandidate(
        family_id="lever_then_compound",
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    compiled = compile_candidate(spec, candidate)
    with pytest.raises(LeverDegenerateError):
        nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )


# ---------------------------------------------------------------------------
# P1 #1 — per-genome layout regeneration tests
# ---------------------------------------------------------------------------


def test_mutated_lever_arms_compile_without_geometry_mismatch():
    """When `input_arm_mm` and `output_arm_mm` are mutated away from the
    seed, `compile_candidate()` must derive a fresh carrier `region_hint`
    from the CURRENT params so the H1 compiler does not raise
    `LeverGeometryMismatch`.

    Prior to the P1 #1 fix, search mutated arm parameters while reusing a
    seed-time `region_hint`, so the carrier centroid stayed at the seed
    distance and most mutated lever candidates compiled to a geometry
    mismatch. This test pins the post-fix contract: mutate arms by ±1 mm,
    compile from scratch, expect success and updated provenance.
    """
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import decode_genome, encode_genome
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    seed = build_composite_candidate("lever_then_compound", spec=spec)

    # Encode -> mutate `input_arm_mm` and `output_arm_mm` -> decode.
    bundle = encode_genome(seed)
    keys = list(bundle.parameter_keys)
    values = list(bundle.parameter_values)
    seed_input = None
    seed_output = None
    # Pin the mutated values to a fitting band that DEFINITELY differs from
    # the seed in arm SUM (not just ratio). Seed sum is ~32.3 mm; we drop
    # the sum to 25 mm. Without the P1 #1 fix, the seed-time carrier hint
    # would still place the carrier 32.3 mm from the input, so the H1
    # compiler would raise `LeverGeometryMismatch` (32.3 vs 25 mm).
    new_input = 15.0
    new_output = 10.0
    new_arm_sum = new_input + new_output  # 25.0 mm
    for i, (edge_name, param_name) in enumerate(keys):
        if param_name == "input_arm_mm":
            seed_input = values[i]
            values[i] = new_input
        elif param_name == "output_arm_mm":
            seed_output = values[i]
            values[i] = new_output
    assert seed_input is not None and seed_output is not None
    # Sanity: the seed sum must differ from the mutated sum, otherwise the
    # test does not exercise the bookkeeping bug.
    assert abs((seed_input + seed_output) - new_arm_sum) > 1.0

    # Build a fresh GenomeBundle with mutated values
    from flexure_designer_gen3.search import GenomeBundle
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
    mutated_candidate = decode_genome(mutated_bundle)

    # Compile — must NOT raise `LeverGeometryMismatch`.
    compiled = compile_candidate(spec, mutated_candidate)

    # Provenance must reflect new arm values within tolerance.
    md = compiled.metadata
    assert "lever_input_moment_arm_mm" in md
    assert "lever_output_moment_arm_mm" in md

    arm_in = md["lever_input_moment_arm_mm"]
    arm_out = md["lever_output_moment_arm_mm"]
    # The H1 layout places the pivot at fraction input_arm/(input+output) along
    # the input -> carrier line, and the perpendicular moment arms equal the
    # parameter arm values (since the layout is purely along x). Each arm must
    # therefore match the mutated parameters within the layout tolerance.
    assert arm_in == pytest.approx(new_input, rel=0.05), (
        f"input moment arm {arm_in} should match new param {new_input}"
    )
    assert arm_out == pytest.approx(new_output, rel=0.05), (
        f"output moment arm {arm_out} should match new param {new_output}"
    )
    # And the geometric ratio also reflects the mutated values.
    assert md["lever_geometric_ratio"] == pytest.approx(
        new_output / new_input, rel=0.05
    )

    # And the H1 nonlinear compiler also accepts this candidate without raising.
    nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )


def test_search_smoke_lever_then_compound_population_compiles():
    """Sample N=10 random `lever_then_compound` genomes via parameter
    mutation; at least 80% must compile to a geometry-consistent
    NonlinearModel.

    Tolerated failure: `LeverDegenerateError` (a real architectural reject).
    NOT tolerated: `LeverGeometryMismatch` (a bookkeeping failure that the
    P1 #1 fix is meant to eliminate).
    """
    import random

    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.schemas import LEVER_SCHEMA
    from flexure_designer_gen3.search import GenomeBundle, decode_genome, encode_genome
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    seed = build_composite_candidate("lever_then_compound", spec=spec)
    bundle = encode_genome(seed)
    keys = bundle.parameter_keys

    rng = random.Random(42)
    n_total = 10
    n_compiled = 0
    n_geom_mismatch = 0
    n_degenerate = 0
    n_other = 0
    # Sample within a domain-feasible band: WLI v0 input is at x=40 with the
    # spec passing 80 mm wide; the off-axis carrier has ~34 mm of room in
    # either direction. Restrict the arm sum to <= 32 mm so the layout
    # ALMOST always fits (small margin for floating point). Outside this
    # band a LeverGeometryMismatch is a legitimate domain-overflow reject,
    # not the seed-stale-hint bookkeeping failure that P1 #1 targets.
    for trial in range(n_total):
        values = list(bundle.parameter_values)
        # Sample input arm uniformly, then sample output arm so the SUM
        # stays within the feasible band.
        input_arm = rng.uniform(LEVER_SCHEMA["input_arm_mm"].lo, 25.0)
        max_out = min(LEVER_SCHEMA["output_arm_mm"].hi, 32.0 - input_arm)
        max_out = max(max_out, LEVER_SCHEMA["output_arm_mm"].lo + 0.1)
        output_arm = rng.uniform(LEVER_SCHEMA["output_arm_mm"].lo, max_out)
        for i, (edge_name, param_name) in enumerate(keys):
            if param_name == "input_arm_mm":
                values[i] = input_arm
            elif param_name == "output_arm_mm":
                values[i] = output_arm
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
        candidate = decode_genome(mutated_bundle)
        try:
            compiled = compile_candidate(spec, candidate)
            nonlinear_compiler.compile_nonlinear_model(
                compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
            )
            n_compiled += 1
        except LeverGeometryMismatch:
            n_geom_mismatch += 1
        except LeverDegenerateError:
            n_degenerate += 1
        except Exception:
            n_other += 1

    assert n_geom_mismatch == 0, (
        f"P1 #1 fix should eliminate LeverGeometryMismatch: got {n_geom_mismatch}/{n_total}"
    )
    assert n_compiled >= 8, (
        f"sampled lever_then_compound population should compile at >= 8/10 rate; "
        f"got compiled={n_compiled}, mismatch={n_geom_mismatch}, "
        f"degenerate={n_degenerate}, other={n_other}"
    )


# ---------------------------------------------------------------------------
# 2026-05-07 follow-up reviewer packet (Finding 1, P1):
# search.py artifact-truth regression — the persisted architecture.json must
# reflect compiled.candidate (post-regeneration), not the pre-regeneration
# local genome. Without this fix the saved bodies block can show one carrier
# layout while the metadata records a different lever provenance.
# ---------------------------------------------------------------------------


def test_search_persists_regenerated_lever_geometry(tmp_path):
    """Mutating the lever arms must produce an architecture.json whose
    saved carrier centroid is consistent with the regenerated geometry —
    i.e., it matches the input centroid plus/minus the mutated arm sum,
    AND matches compiler_metadata.lever_input_moment_arm_mm +
    lever_output_moment_arm_mm.

    Before the search.py fix, the persisted bodies block came from the
    pre-compile local candidate (seed-time region_hint), so the saved
    carrier centroid would still reflect the SEED arm sum — a stale
    artifact contradicting the metadata.

    The test reproduces the exact code path search._evaluate uses to
    write architecture.json, so a regression in the persistence path
    is caught regardless of how the rest of pymoo invokes it.
    """
    import json

    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import GenomeBundle, encode_genome
    from flexure_designer_gen3.spec import Region as _Region
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    seed = build_composite_candidate("lever_then_compound", spec=spec)
    bundle = encode_genome(seed)
    keys = list(bundle.parameter_keys)
    values = list(bundle.parameter_values)

    new_input = 15.0
    new_output = 10.0
    new_arm_sum = new_input + new_output  # 25.0 mm

    seed_input = None
    seed_output = None
    for i, (_edge_name, param_name) in enumerate(keys):
        if param_name == "input_arm_mm":
            seed_input = values[i]
            values[i] = new_input
        elif param_name == "output_arm_mm":
            seed_output = values[i]
            values[i] = new_output
    assert seed_input is not None and seed_output is not None
    seed_arm_sum = seed_input + seed_output
    # The mutation must materially change the arm sum, otherwise the
    # test could pass even with a stale-hint bug.
    assert abs(seed_arm_sum - new_arm_sum) > 1.0

    mutated_bundle = GenomeBundle(
        family_id=bundle.family_id,
        parameter_keys=bundle.parameter_keys,
        parameter_values=tuple(values),
        bodies=bundle.bodies,
        flexure_skeleton=bundle.flexure_skeleton,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
    )

    # Run the actual search._evaluate path on the mutated genome so a
    # regression in search.py's payload-build is caught (NOT a hand-built
    # payload here). We instantiate _FamilyProblem and call _evaluate with
    # a 1-row design matrix that already encodes the mutated values.
    import numpy as np

    from flexure_designer_gen3.search import _FamilyProblem

    problem = _FamilyProblem(
        spec=spec,
        family_id="lever_then_compound",
        base_bundle=mutated_bundle,
        run_dir=tmp_path,
    )
    X = np.array([list(values)], dtype=float)
    out: dict = {}
    problem._evaluate(X, out)
    # The single evaluation must have produced exactly one archive entry
    # with a non-empty candidate_dir.
    assert len(problem.evaluations) == 1
    entry = problem.evaluations[0]
    assert entry.candidate_dir, (
        f"search._evaluate did not persist artifacts; entry verdict={entry.verdict}, "
        f"reason={entry.reason}"
    )

    arch_json = tmp_path / entry.candidate_dir / "architecture.json"
    assert arch_json.exists()
    saved = json.loads(arch_json.read_text())

    # Locate the carrier body in the persisted artifact.
    carrier_dict = next(b for b in saved["bodies"] if b["name"] == "carrier")
    rh = carrier_dict.get("region_hint")
    assert rh is not None, (
        "carrier region_hint should be persisted as a Region dict; "
        "without the fix this is None (seed-time placeholder)"
    )
    saved_carrier = _Region(**rh)
    saved_cx = 0.5 * (saved_carrier.x0 + saved_carrier.x1)

    # Spec input centroid (WLI v0 input is at Region(35, 8, 45, 14)).
    input_region = next(b.region for b in spec.passive_bodies if b.role == "input")
    input_cx = 0.5 * (input_region.x0 + input_region.x1)

    # The carrier centroid is at input_cx + sign * (input_arm + output_arm).
    # _lever_carrier_region_hint tries +x first; with WLI v0 (input_cx=40,
    # arm_sum=25, domain=80) +x lands at cx=65, which fits, so direction=+1.
    expected_cx = input_cx + new_arm_sum

    # Primary assertion: saved centroid matches the mutated arm sum, NOT
    # the seed arm sum. Tolerance is generous (0.5 mm) because the
    # carrier region is sized to a body pad with ~1 mm half-width.
    assert abs(saved_cx - expected_cx) < 0.5, (
        f"persisted carrier centroid x={saved_cx} disagrees with mutated "
        f"arm-sum-derived expected={expected_cx} (input_cx={input_cx}, "
        f"new_arm_sum={new_arm_sum}). Seed arm sum was {seed_arm_sum}, "
        f"so a stale-hint bug would land at "
        f"cx~{input_cx + seed_arm_sum} instead."
    )

    # Secondary assertion: the persisted carrier centroid is consistent
    # with the compiler_metadata moment arms. This is the reviewer's
    # "saved carrier centroid is consistent with
    # lever_input_moment_arm_mm + lever_output_moment_arm_mm" check.
    md = saved["compiler_metadata"]
    assert "lever_input_moment_arm_mm" in md
    assert "lever_output_moment_arm_mm" in md
    metadata_arm_sum = (
        md["lever_input_moment_arm_mm"] + md["lever_output_moment_arm_mm"]
    )
    metadata_expected_cx = input_cx + metadata_arm_sum
    assert abs(saved_cx - metadata_expected_cx) < 0.5, (
        f"persisted carrier centroid x={saved_cx} disagrees with "
        f"metadata-derived expected={metadata_expected_cx} "
        f"(metadata arm sum={metadata_arm_sum}); the saved geometry and "
        f"the saved metadata must describe the same lever."
    )

    # Stash the diagnostic numbers for the agent's report.
    print(
        f"\n[artifact-truth] saved_carrier_cx={saved_cx} "
        f"expected_cx={expected_cx} metadata_expected_cx={metadata_expected_cx} "
        f"seed_arm_sum={seed_arm_sum} new_arm_sum={new_arm_sum} "
        f"input_arm={md['lever_input_moment_arm_mm']} "
        f"output_arm={md['lever_output_moment_arm_mm']}"
    )
