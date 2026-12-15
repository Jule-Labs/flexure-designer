# tests/flexure_designer_next/test_density.py
import numpy as np
import pytest

from flexure_designer_next.density import (
    apply_solid_void_masks,
    build_active_mask,
    density_pipeline,
    heaviside_derivative,
    heaviside_projection,
    helmholtz_filter,
    three_field_evaluate,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import Region


def test_helmholtz_filter_preserves_uniform_field():
    """A constant density field should pass through the filter unchanged."""
    grid = Grid2D(20.0, 20.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    rho_filt = helmholtz_filter(rho, grid, radius_mm=1.0)
    assert np.allclose(rho_filt, 0.4, atol=1e-9)


def test_helmholtz_filter_smooths_delta():
    """A point source diffuses; the original peak drops, neighbors rise."""
    grid = Grid2D(20.0, 20.0, 1.0)
    rho = np.zeros((grid.nely, grid.nelx))
    rho[10, 10] = 1.0
    rho_filt = helmholtz_filter(rho, grid, radius_mm=2.0)
    # peak attenuates
    assert rho_filt[10, 10] < 1.0
    # neighbors get nonzero density
    assert rho_filt[10, 11] > 0.0
    assert rho_filt[11, 10] > 0.0
    # mass approximately conserved
    assert abs(rho_filt.sum() - rho.sum()) < 1e-6


def test_helmholtz_filter_zero_radius_is_identity():
    grid = Grid2D(8.0, 8.0, 1.0)
    rho = np.random.RandomState(42).rand(grid.nely, grid.nelx)
    rho_filt = helmholtz_filter(rho, grid, radius_mm=0.0)
    assert np.allclose(rho_filt, rho, atol=1e-9)


def test_heaviside_projection_at_eta_is_half():
    """H(rho=eta; beta, eta) = 0.5 for any beta > 0."""
    rho = np.array([0.5, 0.5, 0.5])
    out = heaviside_projection(rho, beta=4.0, eta=0.5)
    assert np.allclose(out, 0.5, atol=1e-9)


def test_heaviside_projection_drives_to_binary_at_high_beta():
    """At β=32, values below η project near 0; above η project near 1."""
    rho = np.array([0.1, 0.4, 0.6, 0.9])
    out = heaviside_projection(rho, beta=32.0, eta=0.5)
    assert out[0] < 0.01
    assert out[1] < 0.05
    assert out[2] > 0.95
    assert out[3] > 0.99


def test_heaviside_projection_zero_beta_is_identity():
    """β=0 means the filtered field passes through unchanged."""
    rho = np.array([0.1, 0.4, 0.7])
    out = heaviside_projection(rho, beta=0.0, eta=0.5)
    assert np.allclose(out, rho, atol=1e-9)


def test_apply_solid_void_masks_pins_density():
    grid = Grid2D(8.0, 8.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    solid = (Region(0.0, 0.0, 4.0, 2.0),)  # bottom-left rectangle, elements with center in bounds
    void = (Region(4.0, 6.0, 8.0, 8.0),)
    out = apply_solid_void_masks(rho, grid, solid, void)
    # solid region: rho should be 1
    assert (out[:2, :4] == 1.0).all()
    # void region: rho should be 0
    assert (out[6:, 4:] == 0.0).all()
    # rest: unchanged
    assert (out[2:6, :] == 0.5).all()


def test_three_field_brackets_nominal():
    """For any rho_filt, eroded <= nominal <= dilated elementwise (since
    eroded uses higher η = less material)."""
    rho_filt = np.array([0.2, 0.4, 0.5, 0.6, 0.8])
    eroded, nominal, dilated = three_field_evaluate(
        rho_filt, beta=8.0, eta_low=0.4, eta_nominal=0.5, eta_high=0.6
    )
    assert (eroded <= nominal + 1e-9).all()
    assert (nominal <= dilated + 1e-9).all()


def test_three_field_eroded_has_less_material():
    """Sum over a uniform 0.5 field: eroded < nominal < dilated."""
    rho_filt = np.full((10, 10), 0.5)
    eroded, nominal, dilated = three_field_evaluate(rho_filt, beta=8.0)
    assert eroded.sum() < nominal.sum()
    assert nominal.sum() < dilated.sum()


def test_heaviside_derivative_zero_beta_returns_one():
    """β→0: H is identity, dH/dρ = 1."""
    rho = np.array([0.1, 0.5, 0.9])
    d = heaviside_derivative(rho, beta=0.0, eta=0.5)
    assert np.allclose(d, 1.0)


def test_heaviside_derivative_peaks_at_eta():
    """At ρ = η, dH/dρ is maximal (sech² = 1 there)."""
    rho = np.array([0.2, 0.5, 0.8])
    d = heaviside_derivative(rho, beta=8.0, eta=0.5)
    assert d[1] > d[0]
    assert d[1] > d[2]


def test_heaviside_derivative_matches_finite_difference():
    """Numerical FD on the projection function should match the analytic derivative."""
    rho = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
    beta, eta, eps = 6.0, 0.5, 1e-6
    H_plus = heaviside_projection(rho + eps, beta, eta)
    H_minus = heaviside_projection(rho - eps, beta, eta)
    fd = (H_plus - H_minus) / (2 * eps)
    analytic = heaviside_derivative(rho, beta, eta)
    assert np.allclose(analytic, fd, rtol=1e-5, atol=1e-7)


def test_density_pipeline_returns_all_four_fields():
    grid = Grid2D(8.0, 8.0, 1.0)
    rho_design = np.full((grid.nely, grid.nelx), 0.5)
    solid = (Region(0.0, 0.0, 8.0, 1.0),)
    void = ()
    fields = density_pipeline(
        rho_design, grid, solid, void,
        filter_radius_mm=1.0, projection_beta=4.0, projection_eta=0.5,
    )
    assert set(fields.keys()) == {"raw", "filtered", "projected", "physical"}
    for k, v in fields.items():
        assert v.shape == (grid.nely, grid.nelx), f"{k} shape mismatch"
    # Raw is the input
    assert np.allclose(fields["raw"], rho_design)
    # Mount cells (bottom row) in physical = 1
    assert np.all(fields["physical"][:1, :] == 1.0)
    # Active cells in physical are projected (could be different from filtered)
    active_phys = fields["physical"][1:, :]
    assert (active_phys >= 0).all() and (active_phys <= 1).all()


def test_density_pipeline_no_filter_no_projection_returns_raw_unchanged():
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.array([[0.1, 0.5, 0.9, 0.3]] * grid.nely)
    fields = density_pipeline(
        rho, grid, (), (),
        filter_radius_mm=0.0, projection_beta=0.0,
    )
    assert np.allclose(fields["raw"], rho)
    assert np.allclose(fields["filtered"], rho)
    assert np.allclose(fields["projected"], rho)
    assert np.allclose(fields["physical"], rho)


def test_density_pipeline_active_mask_excludes_solid_and_void():
    """Helper: an `active_mask` boolean array marks cells that are NOT pinned
    (i.e., the design variable can move there). Useful for the optimizer."""
    grid = Grid2D(8.0, 8.0, 1.0)
    solid = (Region(0.0, 0.0, 8.0, 1.0),)
    void = (Region(0.0, 7.0, 8.0, 8.0),)
    mask = build_active_mask(None, grid, fixed_solid_regions=solid, fixed_void_regions=void)
    assert mask.shape == (grid.nely, grid.nelx)
    assert mask.dtype == bool
    # Bottom row (solid): inactive
    assert not mask[0, :].any()
    # Top row (void): inactive
    assert not mask[-1, :].any()
    # Middle: active
    assert mask[1:-1, :].all()


def test_build_active_mask_excludes_all_three_region_kinds():
    """build_active_mask must exclude fixed_solid, fixed_void, AND passive_solid."""
    grid = Grid2D(10.0, 10.0, 1.0)
    fs = (Region(0.0, 0.0, 10.0, 2.0),)
    fv = (Region(0.0, 8.0, 10.0, 10.0),)
    ps = (Region(3.0, 4.0, 7.0, 5.0),)
    mask = build_active_mask(None, grid, fixed_solid_regions=fs, fixed_void_regions=fv, passive_solid_regions=ps)
    for regions in (fs, fv, ps):
        for r in regions:
            assert not mask[grid.region_to_element_mask(r)].any()
    # Active cells should be (10x10 - 2*10 fixed_solid - 2*10 fixed_void - 4*1 passive) = 56
    assert mask.sum() == 56
