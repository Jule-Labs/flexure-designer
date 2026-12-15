"""Tests for the Phase H stage-B lever grammar (task #214).

Stage-A lever grammar (``lever_then_compound``) was fixed by the H2
reviewer packet so its carrier sits perpendicular to the load axis and
its pivot has a real moment arm. Stage-B lever families
(``compound_then_lever``, ``lever_then_lever``) had no analogous layout
and so failed nonlinear compilation under ``wli_v0_spec()`` — the
geometric distance from the carrier to the WLI fixed output platform
disagreed with the default arm sum.

Task #214 ports the family-specific layout treatment to stage-B levers:

- ``compound_then_lever``: carrier (= stage-B lever source) is placed
  off-axis from the spec output platform such that the geometric
  source→target distance matches ``input_arm_b + output_arm_b``.
- ``lever_then_lever``: an extra intermediate body
  (``stage_b_output``) is introduced. Stage-A places ``carrier`` off-axis
  from ``input``; stage-B places ``stage_b_output`` off-axis from
  ``carrier``. A rigid coupler (parallel_blade) connects
  ``stage_b_output`` to the spec output platform.

This test file freezes the contracts the implementation must satisfy.
"""
from __future__ import annotations

import math
import random

import pytest

from flexure_designer_gen3 import nonlinear_compiler
from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    LeverDegenerateError,
    LeverGeometryMismatch,
    compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.schemas import LEVER_SCHEMA
from flexure_designer_gen3.search import GenomeBundle, decode_genome, encode_genome
from flexure_designer_gen3.spec import Region
from flexure_designer_gen3.wli_v0 import wli_v0_spec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_compound_then_lever_seed() -> tuple:
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_then_lever", spec=spec)
    return spec, candidate


def _build_lever_then_lever_seed() -> tuple:
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    return spec, candidate


def _set_param(values: list[float], keys, edge_name: str, param_name: str, value: float) -> None:
    for i, (en, pn) in enumerate(keys):
        if en == edge_name and pn == param_name:
            values[i] = value
            return
    raise KeyError(f"({edge_name}, {param_name}) not in keys")


# ---------------------------------------------------------------------------
# Test (a): compound_then_lever compiles with real moment arms
# ---------------------------------------------------------------------------


def test_compound_then_lever_compiles_with_real_moment_arms():
    """The default ``compound_then_lever`` seed under ``wli_v0_spec()`` must
    compile to a NonlinearModel without ``LeverGeometryMismatch`` or
    ``LeverDegenerateError``. The stage-B lever provenance must report
    nonzero moment arms and a non-1:1 geometric ratio.
    """
    spec, candidate = _build_compound_then_lever_seed()
    compiled = compile_candidate(spec, candidate)
    # H1 nonlinear compile must not raise:
    compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    md = compiled.metadata
    assert "lever_provenance" in md, (
        f"compound_then_lever must publish lever_provenance; keys={sorted(md)}"
    )
    # Stage-B lever is the only lever in compound_then_lever.
    prov = md["lever_provenance"]
    assert len(prov) == 1
    stage_b = prov[0]
    assert stage_b["lever_input_moment_arm_mm"] > 0.5
    assert stage_b["lever_output_moment_arm_mm"] > 0.5
    ratio = stage_b["lever_geometric_ratio"]
    assert abs(ratio - 1.0) > 0.05, (
        f"compound_then_lever stage-B ratio {ratio} should not be 1:1"
    )


# ---------------------------------------------------------------------------
# Test (b): lever_then_lever compiles with real moment arms on BOTH stages
# ---------------------------------------------------------------------------


def test_lever_then_lever_compiles_with_real_moment_arms():
    """The default ``lever_then_lever`` seed under ``wli_v0_spec()`` must
    compile cleanly. BOTH stage-A and stage-B levers must have nonzero
    perpendicular moment arms.
    """
    spec, candidate = _build_lever_then_lever_seed()
    compiled = compile_candidate(spec, candidate)
    compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    md = compiled.metadata
    prov = md["lever_provenance"]
    assert len(prov) == 2, (
        f"lever_then_lever must publish two lever provenance entries; got {len(prov)}"
    )
    for stage in prov:
        assert stage["lever_input_moment_arm_mm"] > 0.5, (
            f"stage {stage['edge']} input arm degenerate: {stage}"
        )
        assert stage["lever_output_moment_arm_mm"] > 0.5
        # ratio not exactly 1:1
        assert abs(stage["lever_geometric_ratio"] - 1.0) > 0.05


# ---------------------------------------------------------------------------
# Test (c): stage-B lever H2 magnitude is real class-1 lever
# ---------------------------------------------------------------------------


def test_stage_b_lever_h2_magnitude_is_real_class_1_lever():
    """For a hand-picked ``compound_then_lever`` genome, the stage-B lever's
    contribution to the linear frame solution must be a non-1:1 motion
    scaling — within an order of magnitude of the geometric arm ratio.

    We probe by applying a small load at the stage-B source body
    (``carrier``) and reading the displacement at the stage-B target
    (``output``). The amplification ``|out_uy / carrier_uy|`` should
    track the stage-B geometric ratio.
    """
    spec, candidate = _build_compound_then_lever_seed()
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    # Read stage-B provenance for ratio expectation.
    md = compiled.metadata
    stage_b_prov = next(p for p in md["lever_provenance"] if "stage_b" in p["edge"])
    geom_ratio = stage_b_prov["lever_geometric_ratio"]

    # Probe the lever in isolation: apply +y load at carrier (the lever's
    # source), measure |output_uy / carrier_uy|. Pivot translation grounded.
    fixed_dofs = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs.extend(nonlinear_compiler.get_pivot_grounded_dofs(model))
    springs = nonlinear_compiler.get_pivot_moment_springs(model)

    loads = {"carrier": (0.0, 0.5, 0.0)}
    result = solve_linear_frame(
        model, loads=loads, fixed_dofs=fixed_dofs, moment_springs=springs
    )
    carrier_uy = result.displacements_mm[result.dof_map["carrier"][1]]
    output_uy = result.displacements_mm[result.dof_map["output"][1]]
    assert abs(carrier_uy) > 1e-12, "carrier did not displace under +y load"

    amplification = abs(output_uy / carrier_uy)
    # H2 magnitude gate (mirror lever_grammar test): nondegenerate either way.
    assert amplification > 1.5 or amplification < (1.0 / 1.5), (
        f"stage-B lever amplification {amplification:.4f} is 1:1-like; "
        f"expected geometric ratio {geom_ratio:.3f}"
    )
    # Within an order of magnitude of geometric ratio.
    lo = geom_ratio / 10.0
    hi = geom_ratio * 10.0
    assert lo <= amplification <= hi, (
        f"stage-B amplification {amplification:.4f} not within factor 10 of "
        f"geometric ratio {geom_ratio:.3f}"
    )


# ---------------------------------------------------------------------------
# Test (d): stage-B lever provenance fields present
# ---------------------------------------------------------------------------


def test_stage_b_lever_provenance_fields_present():
    """Compiled metadata for stage-B lever families must include per-stage
    provenance fields (``lever_b_input_moment_arm_mm``,
    ``lever_b_output_moment_arm_mm``, ``lever_b_geometric_ratio``) and a
    ``composite_geometric_ratio``.
    """
    spec, candidate = _build_lever_then_lever_seed()
    compiled = compile_candidate(spec, candidate)
    compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    md = compiled.metadata
    assert "lever_b_input_moment_arm_mm" in md, (
        f"stage-B input moment arm missing from metadata; keys={sorted(md)}"
    )
    assert "lever_b_output_moment_arm_mm" in md
    assert "lever_b_geometric_ratio" in md
    assert "composite_geometric_ratio" in md
    # Composite ratio should be product of stage ratios for lever_then_lever.
    prov = md["lever_provenance"]
    a_ratio = prov[0]["lever_geometric_ratio"]
    b_ratio = prov[1]["lever_geometric_ratio"]
    expected = a_ratio * b_ratio
    assert md["composite_geometric_ratio"] == pytest.approx(expected, rel=1e-6)


# ---------------------------------------------------------------------------
# Test (e): lever_then_lever composite geometric ratio is product
# ---------------------------------------------------------------------------


def test_lever_then_lever_composite_geometric_ratio_is_product():
    """For a hand-picked ``lever_then_lever`` genome with stage-A 5:1 and
    stage-B 5:1 (or equivalent reducer*amplifier), the composite ratio
    must equal the product of the two stage ratios.

    We mutate the seed's lever arm parameters to specific values that
    produce known geometric ratios.
    """
    spec, candidate = _build_lever_then_lever_seed()
    bundle = encode_genome(candidate)
    keys = list(bundle.parameter_keys)
    values = list(bundle.parameter_values)

    # Stage-A: input_arm=5, output_arm=25 -> ratio 5.
    _set_param(values, keys, "stage_a_lever", "input_arm_mm", 5.0)
    _set_param(values, keys, "stage_a_lever", "output_arm_mm", 25.0)
    # Stage-B: input_arm=20, output_arm=4 -> ratio 0.2.
    _set_param(values, keys, "stage_b_lever", "input_arm_mm", 20.0)
    _set_param(values, keys, "stage_b_lever", "output_arm_mm", 4.0)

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
    compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    md = compiled.metadata
    expected = 5.0 * 0.2  # = 1.0
    assert md["composite_geometric_ratio"] == pytest.approx(expected, rel=0.01)


# ---------------------------------------------------------------------------
# Test (f): compound_then_lever search smoke
# ---------------------------------------------------------------------------


def test_compound_then_lever_search_smoke():
    """Sample N=10 random compound_then_lever genomes; ≥80% must compile.

    Tolerated reject: ``LeverDegenerateError``. Not tolerated:
    ``LeverGeometryMismatch`` for in-domain arm sums.
    """
    spec, seed = _build_compound_then_lever_seed()
    bundle = encode_genome(seed)
    keys = bundle.parameter_keys

    rng = random.Random(214)
    n_total = 10
    n_compiled = 0
    n_geom_mismatch = 0
    n_degenerate = 0
    n_other = 0
    other_msgs: list[str] = []
    for _ in range(n_total):
        values = list(bundle.parameter_values)
        # Sample stage-B arm sum within a feasible band so the layout fits
        # comfortably above the WLI output platform without exceeding the
        # domain.
        input_arm = rng.uniform(LEVER_SCHEMA["input_arm_mm"].lo, 25.0)
        max_out = min(LEVER_SCHEMA["output_arm_mm"].hi, 30.0 - input_arm)
        max_out = max(max_out, LEVER_SCHEMA["output_arm_mm"].lo + 0.1)
        output_arm = rng.uniform(LEVER_SCHEMA["output_arm_mm"].lo, max_out)
        for i, (edge_name, param_name) in enumerate(keys):
            if edge_name == "stage_b_lever" and param_name == "input_arm_mm":
                values[i] = input_arm
            elif edge_name == "stage_b_lever" and param_name == "output_arm_mm":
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
            compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
            n_compiled += 1
        except LeverGeometryMismatch:
            n_geom_mismatch += 1
        except LeverDegenerateError:
            n_degenerate += 1
        except Exception as e:
            n_other += 1
            other_msgs.append(f"{type(e).__name__}: {e}")

    assert n_geom_mismatch == 0, (
        f"compound_then_lever search smoke: got {n_geom_mismatch} "
        f"LeverGeometryMismatch out of {n_total} (should be 0 in band)"
    )
    assert n_compiled >= 8, (
        f"compound_then_lever search smoke: compiled={n_compiled}/10 "
        f"(mismatch={n_geom_mismatch}, degenerate={n_degenerate}, other={n_other}); "
        f"other messages: {other_msgs[:3]}"
    )


# ---------------------------------------------------------------------------
# Test (g): lever_then_lever search smoke
# ---------------------------------------------------------------------------


def test_lever_then_lever_search_smoke():
    """Sample N=10 random lever_then_lever genomes; ≥80% must compile."""
    spec, seed = _build_lever_then_lever_seed()
    bundle = encode_genome(seed)
    keys = bundle.parameter_keys

    rng = random.Random(2140)
    n_total = 10
    n_compiled = 0
    n_geom_mismatch = 0
    n_degenerate = 0
    n_other = 0
    other_msgs: list[str] = []
    for _ in range(n_total):
        values = list(bundle.parameter_values)
        for stage_edge in ("stage_a_lever", "stage_b_lever"):
            input_arm = rng.uniform(LEVER_SCHEMA["input_arm_mm"].lo, 20.0)
            max_out = min(LEVER_SCHEMA["output_arm_mm"].hi, 28.0 - input_arm)
            max_out = max(max_out, LEVER_SCHEMA["output_arm_mm"].lo + 0.1)
            output_arm = rng.uniform(LEVER_SCHEMA["output_arm_mm"].lo, max_out)
            for i, (edge_name, param_name) in enumerate(keys):
                if edge_name == stage_edge and param_name == "input_arm_mm":
                    values[i] = input_arm
                elif edge_name == stage_edge and param_name == "output_arm_mm":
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
            compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
            n_compiled += 1
        except LeverGeometryMismatch:
            n_geom_mismatch += 1
        except LeverDegenerateError:
            n_degenerate += 1
        except Exception as e:
            n_other += 1
            other_msgs.append(f"{type(e).__name__}: {e}")

    assert n_geom_mismatch == 0, (
        f"lever_then_lever search smoke: got {n_geom_mismatch} "
        f"LeverGeometryMismatch out of {n_total} (should be 0 in band)"
    )
    assert n_compiled >= 8, (
        f"lever_then_lever search smoke: compiled={n_compiled}/10 "
        f"(mismatch={n_geom_mismatch}, degenerate={n_degenerate}, other={n_other}); "
        f"other messages: {other_msgs[:3]}"
    )


# ---------------------------------------------------------------------------
# Test (h): stage-B degeneracy check rejects zero moment arm
# ---------------------------------------------------------------------------


def test_stage_b_degeneracy_check_rejects_zero_moment_arm():
    """A stage-B lever whose perpendicular moment arm collapses below
    min_feature_mm must be rejected with a typed LeverDegenerateError.
    """
    spec, candidate = _build_compound_then_lever_seed()
    bundle = encode_genome(candidate)
    keys = list(bundle.parameter_keys)
    values = list(bundle.parameter_values)

    # Drive stage-B input arm to nearly zero — below 0.3 mm fab floor.
    # Choose params so arm sum is achievable but input arm is tiny.
    _set_param(values, keys, "stage_b_lever", "input_arm_mm", 0.05)
    _set_param(values, keys, "stage_b_lever", "output_arm_mm", 29.95)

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
    # Note: input_arm_mm=0.05 violates LEVER_SCHEMA bounds (lo=5.0). The
    # decode path doesn't re-validate against schema, but the H1 compiler's
    # degeneracy check applies regardless. Build the candidate manually if
    # validate_params would refuse.
    compiled = compile_candidate(spec, mutated)
    with pytest.raises(LeverDegenerateError) as excinfo:
        compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    msg = str(excinfo.value).lower()
    # Error names "input" arm OR identifies as stage-B.
    assert "input" in msg or "stage_b" in msg, (
        f"degeneracy error should name input or stage_b: {excinfo.value}"
    )
