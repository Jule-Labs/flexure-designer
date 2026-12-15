"""M4.1 validation: compound_parallelogram_v0 spec module tests.

Tests confirm:
1. The spec instantiates without errors.
2. physical_blade_spacing is set to True (M4 v0 path).
3. The enabled-composites constant points to the right family.
4. The spec's motion contract derives the correct ratio band via
   derive_family_ratio_band.
5. The spec compiles cleanly through the architecture-level compiler
   with the default-genome composite candidate (smoke test only;
   refined-fidelity gate clearance is Task B's responsibility).

M4.1 scope: first-class compound_parallelogram validation spec, distinct
from M5's future bridge_compound_v0 amplification family. Tests are
architecture-level: they confirm spec instantiation, family-level
dispatch, and basic compiler round-trip. They do NOT run refined-fidelity
gates or promote a canonical pool.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.compound_parallelogram_v0 import (
    COMPOUND_PARALLELOGRAM_V0_ENABLED_COMPOSITES,
    compound_parallelogram_v0_spec,
)
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.spec import FlexureProblemSpec


def test_spec_instantiates():
    """The spec module produces a well-formed FlexureProblemSpec."""
    spec = compound_parallelogram_v0_spec()
    assert isinstance(spec, FlexureProblemSpec)
    assert spec.name == "compound_parallelogram_v0"
    assert len(spec.motion_targets) == 1
    assert len(spec.motion_transforms) == 1
    mt = spec.motion_transforms[0]
    assert mt.ratio_input_to_output == 1.0
    assert mt.sign == "same"
    target = spec.motion_targets[0]
    assert target.port == "output"
    assert target.dof == "y"
    assert target.target_mm == pytest.approx(0.500)


def test_physical_blade_spacing_is_true():
    """M4 v0 requires physical_blade_spacing=True so blade_spacing_mm is
    physically meaningful in FEA. The spec must set this explicitly."""
    spec = compound_parallelogram_v0_spec()
    assert spec.physical_blade_spacing is True, (
        "compound_parallelogram_v0 must set physical_blade_spacing=True "
        "for M4 v0 compiler path"
    )


def test_enabled_composites_constant():
    """The enabled-composites constant must point to the compound_parallelogram
    family, matching the family-dispatch requirements."""
    assert COMPOUND_PARALLELOGRAM_V0_ENABLED_COMPOSITES == ("compound_parallelogram",), (
        f"Expected ('compound_parallelogram',), got {COMPOUND_PARALLELOGRAM_V0_ENABLED_COMPOSITES}"
    )


def test_derive_family_ratio_band_returns_correct_band():
    """M4.1 validates that the spec's ratio band is correctly derived via
    derive_family_ratio_band. compound_parallelogram is a 1:1 device with
    target_ratio=1.0 and multiplier (0.95, 1.05), so the band should be
    [0.95, 1.05]."""
    spec = compound_parallelogram_v0_spec()
    lo, hi = derive_family_ratio_band("compound_parallelogram", spec)
    assert lo == pytest.approx(0.95), f"Expected lo=0.95, got {lo}"
    assert hi == pytest.approx(1.05), f"Expected hi=1.05, got {hi}"


def test_spec_compiles_with_default_genome_candidate():
    """Smoke test: the spec must compile cleanly through the architecture-level
    compiler with the default-genome composite candidate. This confirms
    the spec's body layout, motion contract, and load case are wired
    correctly into the compiler's dispatch logic. No refined-fidelity
    gates are evaluated here; Task B of M4.1 (commit be06f2e) wired the
    factory dispatch; this test now asserts it unconditionally.

    If build_composite_candidate("compound_parallelogram", ...) raises
    ValueError (unknown family), that is a REAL REGRESSION — do not skip.
    """
    from flexure_designer_gen3.architecture import ArchitectureCandidate

    spec = compound_parallelogram_v0_spec()
    # M4.1 Task B (commit be06f2e) wired the dispatch; this must not raise.
    candidate = build_composite_candidate("compound_parallelogram", spec=spec)
    assert isinstance(candidate, ArchitectureCandidate), (
        f"build_composite_candidate must return an ArchitectureCandidate, "
        f"got {type(candidate)!r}"
    )
    assert candidate.family_id == "compound_parallelogram"
    # Compile through the architecture-level compiler — must not raise
    # CompilationError.
    compiled = compile_candidate(spec, candidate)
    assert compiled is not None
