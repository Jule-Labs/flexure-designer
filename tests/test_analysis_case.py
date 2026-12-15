"""Tests for the Port + AnalysisCase abstraction (Phase 3 #16)."""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.core.contract import AnalysisCase, Port
from flexure_designer.spec import load_spec


FIXTURES = Path(__file__).parent / "fixtures"


def test_analysis_case_from_spec_default_mapping() -> None:
    """toy-flexure.yaml: actuator and intended DOF are both x → matches legacy wiring."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    case = AnalysisCase.from_spec(spec)

    assert case.fixed.region == "fixed_mount"
    assert case.input.region == "actuator_pad"
    assert case.input.dof == "x"
    assert case.output.region == "moving_platform"
    assert case.output.dof == "x"

    # Parasitic on moving_platform: y + theta_z when intended is x
    assert len(case.parasitic) == 2
    assert all(p.region == "moving_platform" for p in case.parasitic)
    parasitic_dofs = {p.dof for p in case.parasitic}
    assert parasitic_dofs == {"y", "theta_z"}


def test_analysis_case_from_spec_actuator_dof_y() -> None:
    """orthogonal-dof.yaml: actuator_dof=y, intended_dof=x — input/output split."""
    spec = load_spec(FIXTURES / "orthogonal-dof.yaml")
    case = AnalysisCase.from_spec(spec)

    assert case.input.dof == "y"  # actuator pushes in y
    assert case.output.dof == "x"  # platform measured in x
    parasitic_dofs = {p.dof for p in case.parasitic}
    assert parasitic_dofs == {"y", "theta_z"}


def test_analysis_case_from_spec_theta_z() -> None:
    """Synthesised spec with intended_dof=theta_z → parasitic includes both x and y."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    # Mutate motion in-place: pydantic models support attribute assignment.
    spec.motion.intended_dof = "theta_z"
    spec.motion.actuator_dof = "theta_z"

    case = AnalysisCase.from_spec(spec)
    assert case.output.dof == "theta_z"
    assert case.input.dof == "theta_z"
    parasitic_dofs = {p.dof for p in case.parasitic}
    assert parasitic_dofs == {"x", "y"}


def test_evaluate_candidate_with_explicit_analysis_case() -> None:
    """Passing an explicit AnalysisCase reproduces the default-derived behaviour."""
    from flexure_designer.analysis import evaluate_candidate
    from flexure_designer.encoding import Candidate, Slot

    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    cand = Candidate(
        cuts=[
            Slot(center=(50.0, 40.0), length=50.0, width=1.5, angle_deg=90.0),
            Slot(center=(58.0, 40.0), length=50.0, width=1.5, angle_deg=90.0),
        ]
    )

    # Default behaviour
    default_result = evaluate_candidate(cand, spec, target_mesh_size=2.5)

    # Reconstruct the same case explicitly and pass it through.
    case = AnalysisCase.from_spec(spec)
    explicit_result = evaluate_candidate(
        cand, spec, target_mesh_size=2.5, analysis_case=case
    )

    # The two paths should produce identical metrics.
    assert default_result.intended_compliance == pytest.approx(
        explicit_result.intended_compliance, rel=1e-9
    )
    assert default_result.parasitic_compliance == pytest.approx(
        explicit_result.parasitic_compliance, rel=1e-9
    )
    assert default_result.parasitic_compliance_theta == pytest.approx(
        explicit_result.parasitic_compliance_theta, rel=1e-9
    )
    assert default_result.peak_stress_mpa == pytest.approx(
        explicit_result.peak_stress_mpa, rel=1e-9
    )


def test_port_invalid_dof_raises() -> None:
    """Port with a bogus DOF must raise ValueError at construction."""
    with pytest.raises(ValueError, match="Port.dof must be one of"):
        Port(region="moving_platform", dof="bogus")  # type: ignore[arg-type]


def test_port_empty_region_raises() -> None:
    """Port with an empty region name must raise ValueError."""
    with pytest.raises(ValueError, match="Port.region must be a non-empty str"):
        Port(region="", dof="x")
