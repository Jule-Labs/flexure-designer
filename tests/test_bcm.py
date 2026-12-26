"""Tests for the Beam Constraint Model (BCM) — v1.6."""

from __future__ import annotations

import math

import numpy as np
import pytest

from flexure_designer.bcm import BcmBeam, bcm_fixed_guided_compliance


def test_bcm_fixed_guided_matches_analytical():
    """BCM fixed-guided compliance must match L³/(12·E·I) within 1%."""
    L = 60.0
    EI = 2000.0 * (5.0 * 1.0 ** 3 / 12)  # PETG, t=5 mm, w=1 mm
    C_bcm = bcm_fixed_guided_compliance(L, EI)
    C_analytical = L ** 3 / (12 * EI)
    err = abs(C_bcm - C_analytical) / C_analytical
    assert err < 0.01, f"BCM error {err:.2%} > 1%"


def test_bcm_compliance_matrix_shape():
    """Normalized and physical compliance matrices must be (3,3) and symmetric."""
    beam = BcmBeam(length_mm=50, EI_n_mm2=1000)
    Cn = beam.normalized_compliance_matrix()
    Cp = beam.physical_compliance_matrix()

    assert Cn.shape == (3, 3)
    assert Cp.shape == (3, 3)

    # Compliance matrices are symmetric for conservative systems
    assert np.allclose(Cn, Cn.T)

    # Cross-coupling between transverse force and tip rotation must be non-zero
    assert Cn[0, 2] > 0


@pytest.mark.parametrize("length, thickness", [(30.0, 0.5), (20.0, 0.3)])
def test_bcm_axial_compliance_is_bar_compliance(length, thickness):
    """The axial entry is L/(E·A), not the transverse L³/(12·EI) (issue #3)."""
    E, depth = 200_000.0, 3.0  # spring steel (MPa), out-of-plane depth (mm)
    EI = E * depth * thickness ** 3 / 12
    EA = E * depth * thickness
    beam = BcmBeam(length_mm=length, EI_n_mm2=EI, EA_n=EA)
    assert beam.physical_compliance_matrix()[1, 1] == pytest.approx(length / EA, rel=1e-12)
    # Normalised form: t²/12 with t the thickness divided by L.
    assert beam.normalized_compliance_matrix()[1, 1] == pytest.approx(
        (thickness / length) ** 2 / 12, rel=1e-12)


def test_bcm_axial_compliance_without_ea_is_rigid():
    """Without EA the beam is axially rigid; the bending block is unchanged."""
    Cp = BcmBeam(length_mm=30.0, EI_n_mm2=6250.0).physical_compliance_matrix()
    assert Cp[1, 1] == 0.0
    assert Cp[0, 0] == pytest.approx(30.0 ** 3 / (3 * 6250.0))


def test_bcm_vs_prbm_on_parallel_blade():
    """BCM and PRBM must agree on a single fixed-guided blade at small load."""
    from flexure_designer.prbm import prbm_fixed_guided_compliance

    L = 60.0
    EI = 2000.0 * (5.0 * 1.0 ** 3 / 12)
    C_bcm = bcm_fixed_guided_compliance(L, EI)
    # Compare tangent compliance. At 1 N the linear prediction reaches 0.36 L.
    C_prbm = prbm_fixed_guided_compliance(length_mm=L, EI_n_mm2=EI, load_n=0.001)
    err = abs(C_bcm - C_prbm) / C_bcm
    assert err < 1e-6, f"BCM vs PRBM disagreement: {err:.2%}"


def test_pipeline_bcm_only_on_toy_spec():
    """BCM as a *validation-only* evaluator must score the toy spec without
    crashing. BCM-as-primary-scoring is intentionally rejected (validated by
    ``test_pipeline_bcm_primary_scoring_rejected`` below) since BCM currently
    treats necks as independent fixed-guided beams in parallel — heuristic,
    not mechanism-level physics. Once a graph-level BCM solve lands
    (Phase 2 #9), this gate can be lifted.
    """
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.pipeline import run_pipeline
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        load_spec,
    )

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    spec.pipeline = PipelineConfig(
        evaluators=[
            # FEA does the actual scoring; BCM runs as a validation-only check.
            EvaluatorConfig(method=EvaluatorMethod.FEA, score_weight=1.0),
            EvaluatorConfig(
                method=EvaluatorMethod.BCM,
                score_weight=0.0,
                validation_only=True,
                promote_top_n=1,
            ),
        ]
    )
    cand = seed_parallel_double_blade(spec)
    total, results = run_pipeline(cand, spec, is_top_n=True)

    assert math.isfinite(total)
    methods = {r.method for r in results}
    assert EvaluatorMethod.BCM in methods, "BCM validation evaluator must run on top_n"
    assert EvaluatorMethod.FEA in methods, "FEA primary evaluator must run"


def test_pipeline_bcm_primary_scoring_accepted_for_real_seed():
    """Phase 2 #9: BCM-as-primary is now allowed because BCM is a graph-level
    plane-frame solver (``bcm_mechanism``). Run on a real seeded candidate
    and verify the pipeline returns finite numbers without raising."""
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.pipeline import run_pipeline
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        load_spec,
    )

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    spec.pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.BCM, score_weight=1.0)]
    )
    cand = seed_parallel_double_blade(spec)
    total, results = run_pipeline(cand, spec)
    assert math.isfinite(total)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.BCM
    assert results[0].diagnostics.get("status") == "ok"


def test_pipeline_bcm_primary_scoring_degrades_on_degenerate():
    """A degenerate candidate (no cuts) under BCM-as-primary still fails
    cleanly — the per-evaluator status reports ``failed`` and the run
    doesn't crash."""
    from flexure_designer.encoding import Candidate
    from flexure_designer.pipeline import run_pipeline
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        load_spec,
    )

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    spec.pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.BCM, score_weight=1.0)]
    )
    total, results = run_pipeline(Candidate(cuts=[]), spec)
    assert len(results) == 1
    assert results[0].diagnostics.get("status") in {"failed", "exception"}
