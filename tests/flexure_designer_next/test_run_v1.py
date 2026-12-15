import numpy as np
import pytest

from flexure_designer_next.run_v1 import RunResult, run_v1_smoke


def test_run_v1_smoke_returns_runresult_with_required_fields():
    """Reduced-iter smoke run completes and produces all the fields the UI needs."""
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        # Reduce iters for fast tests
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,  # 20×20 grid for fast tests
    )
    assert isinstance(result, RunResult)
    assert result.elapsed_s > 0
    # Metrics
    for k in (
        "stroke_mm", "grayness", "max_stress_mpa",
        "volume_fraction", "cross_coupling_ratio",
    ):
        assert k in result.metrics, f"missing metric {k}"
    # Per-stage history
    assert len(result.stages) == 4
    for s in result.stages:
        for k in ("stage", "beta", "n_iters", "stroke_mm", "grayness"):
            assert k in s, f"stage missing {k}"
    # Density fields
    assert result.density_physical.shape == result.density_raw.shape
    # Deformation data
    n_nodes = result.node_positions.shape[0]
    assert result.displacement.shape == (n_nodes, 2)
    assert result.disp_per_force_x.shape == (n_nodes, 2)
    assert result.disp_per_force_y.shape == (n_nodes, 2)
    assert result.node_positions.shape == (n_nodes, 2)
    assert result.applied_force_n == 50.0
    # Linear superposition: production displacement should match applied_force_n × disp_per_force_y
    # (since input port DOF is y in WLI testbed). Within numerical tolerance.
    expected_y_total = result.applied_force_n * result.disp_per_force_y
    np.testing.assert_allclose(result.displacement, expected_y_total, atol=1e-9)
    # Domain
    assert result.domain_width_mm == 80.0
    assert result.domain_height_mm == 80.0
    # Input port info
    assert "x_min_mm" in result.input_port_region
    assert result.input_port_dof in ("x", "y")


def test_run_v1_smoke_asymmetric_runs_and_produces_required_fields():
    """Asymmetric testbed wires through and reports the same RunResult fields.

    Per Gen 2 task #134 (CC-adjoint diagnostic): off-center LEFT input port
    + centered output port. We do NOT assert on the magnitude of
    cross_coupling_ratio at this reduced budget — point of the test is wiring,
    not convergence.
    """
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        # Same reduced schedule as the symmetric smoke test
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,
        testbed="asymmetric",
    )
    assert isinstance(result, RunResult)
    assert result.elapsed_s > 0
    # Same RunResult contract as the symmetric smoke test
    for k in (
        "stroke_mm", "grayness", "max_stress_mpa",
        "volume_fraction", "cross_coupling_ratio",
    ):
        assert k in result.metrics, f"missing metric {k}"
    assert len(result.stages) == 4
    for s in result.stages:
        for k in ("stage", "beta", "n_iters", "stroke_mm", "grayness"):
            assert k in s, f"stage missing {k}"
    assert result.density_physical.shape == result.density_raw.shape
    n_nodes = result.node_positions.shape[0]
    assert result.displacement.shape == (n_nodes, 2)
    assert result.disp_per_force_x.shape == (n_nodes, 2)
    assert result.disp_per_force_y.shape == (n_nodes, 2)
    # Asymmetric-specific: input region is on the LEFT, NOT spanning the full top edge.
    assert result.input_port_region["x_max_mm"] <= 24.0
    # cross_coupling_ratio must be a finite, non-NaN float (no convergence claim).
    cc = result.metrics["cross_coupling_ratio"]
    assert isinstance(cc, float)
    assert np.isfinite(cc), f"cross_coupling_ratio not finite: {cc!r}"
    # Config records the testbed choice
    assert result.config.get("testbed") == "asymmetric"


def test_run_v1_smoke_robust_completes_and_reports_field_losses():
    """Robust mode runs end-to-end and the metrics include per-field component losses
    in stages_summary so we can see which variant dominated each stage."""
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,
        robust=True,
    )
    assert isinstance(result, RunResult)
    # Should still report standard metrics
    for k in ("stroke_mm", "grayness", "max_stress_mpa", "volume_fraction"):
        assert k in result.metrics, f"missing metric {k}"
    # The config should record robust=True
    assert result.config.get("robust") is True


def test_run_v1_smoke_produces_in_band_stroke_at_known_good_point():
    """At Day 10's known-good (50N, 0.40), should land in [7, 13] µm.

    Uses fewer iters than production but enough for Stage 4 (beta=8) to commit.
    80 iters at beta=8 is required to avoid stroke collapse; early stages use
    reduced budgets to keep total wall time ~50 s.
    """
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        stage_schedule=[(1.0, 20), (2.0, 20), (4.0, 30), (8.0, 80)],
        grid_cell_size_mm=2.0,
    )
    stroke_um = result.metrics["stroke_mm"] * 1000
    assert 7.0 <= stroke_um <= 13.0, f"stroke {stroke_um} µm not near band [9, 11]"
    # Volume contract held
    assert abs(result.metrics["volume_fraction"] - 0.46) < 0.05  # total mean ≈ 0.46


def test_run_v1_smoke_accepts_weight_tilt_kwarg():
    """run_v1_smoke surfaces weight_tilt as a public kwarg. weight_lateral_drift
    is intentionally NOT surfaced — lateral_drift is a diagnostic, not a production
    objective term (Q22, 2026-05-04). The ObjectiveWeights.lateral_drift field
    still exists for low-level testing but is not in the run_v1_smoke surface."""
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,
        weight_tilt=0.1,
    )
    assert result.elapsed_s > 0
    assert "stroke_mm" in result.metrics
    assert result.config.get("weight_tilt") == 0.1
    # weight_lateral_drift should NOT appear in the run config (deprecated)
    assert "weight_lateral_drift" not in result.config


def test_run_v1_smoke_rejects_weight_lateral_drift_kwarg():
    """Calling run_v1_smoke with weight_lateral_drift should raise TypeError."""
    with pytest.raises(TypeError, match="weight_lateral_drift"):
        run_v1_smoke(
            force_n=50.0,
            volume_target=0.40,
            target_stroke_mm=0.010,
            stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
            grid_cell_size_mm=4.0,
            weight_lateral_drift=1.0,
        )


def test_run_v1_smoke_metrics_include_tilt_and_lateral_compliance():
    """RunResult.metrics surfaces diagnostic observables for the new objective terms.

    `tilt_pp_um` = max(u_y) − min(u_y) across output port, in µm (peak-to-peak).
    `lateral_compliance_um_per_n` = |mean(u_y under unit Fx at output)| in µm/N.
    """
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,
    )
    assert "tilt_pp_um" in result.metrics
    assert "lateral_compliance_um_per_n" in result.metrics
    # Values must be finite, non-negative numbers
    assert result.metrics["tilt_pp_um"] >= 0.0
    assert np.isfinite(result.metrics["tilt_pp_um"])
    assert result.metrics["lateral_compliance_um_per_n"] >= 0.0
    assert np.isfinite(result.metrics["lateral_compliance_um_per_n"])


def test_run_v1_smoke_warns_when_filter_to_grid_ratio_too_low():
    """Q28(c): warn when filter_radius_mm / grid_cell_size_mm < 1.5 — Helmholtz filter
    is effectively inactive at low r/h (Lazarov & Sigmund 2016 recommends r/h>=2).
    Backward compatible — emits UserWarning, does not raise."""
    import warnings
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        run_v1_smoke(
            force_n=50.0,
            volume_target=0.40,
            target_stroke_mm=0.010,
            stage_schedule=[(1.0, 4)],  # tiny — just exercise the guard
            grid_cell_size_mm=2.0,
            filter_radius_mm=1.0,  # r/h = 0.5, below 1.5 threshold
        )
    assert any("r/h" in str(warning.message) or "filter_radius" in str(warning.message) for warning in w)


def test_run_v1_smoke_metrics_include_tilt_to_stroke_ratio():
    """RunResult.metrics surfaces the dimensionless tilt-to-stroke ratio.

    Defined as `tilt_pp_um / abs(stroke_um)` — the user's direct knob: how much
    of the platform's total motion is rotation rather than rigid translation.
    Target < 0.05 (5% rotation purity). Computed from existing diagnostic metrics
    so requires no new FEA solve.
    """
    result = run_v1_smoke(
        force_n=50.0,
        volume_target=0.40,
        target_stroke_mm=0.010,
        stage_schedule=[(1.0, 8), (2.0, 8), (4.0, 12), (8.0, 16)],
        grid_cell_size_mm=4.0,
    )
    assert "tilt_to_stroke_ratio" in result.metrics
    expected = result.metrics["tilt_pp_um"] / max(abs(result.metrics["stroke_mm"] * 1000.0), 1e-9)
    assert abs(result.metrics["tilt_to_stroke_ratio"] - expected) < 1e-9
    assert np.isfinite(result.metrics["tilt_to_stroke_ratio"])
    assert result.metrics["tilt_to_stroke_ratio"] >= 0.0
