import numpy as np
import pytest
from shapely.geometry import Polygon, MultiPolygon
from flexure_designer.density_grid import (
    GridSpec,
    rasterize_polygon,
    build_fixed_mask,
    heaviside_derivative,
    heaviside_projection,
    helmholtz_filter,
    extract_polygon,
)


def test_heaviside_endpoints_zero_one_for_any_beta():
    rho = np.array([0.0, 1.0])
    for beta in (0.1, 1.0, 8.0, 64.0):
        out = heaviside_projection(rho, beta=beta, eta=0.5)
        assert out[0] == pytest.approx(0.0, abs=1e-12)
        assert out[1] == pytest.approx(1.0, abs=1e-12)


def test_heaviside_low_beta_near_identity_around_eta():
    # At very small beta, H is close to a linear interpolation through
    # (0, 0), (eta, 0.5), (1, 1). Check the midpoint and an off-center point.
    rho = np.array([0.25, 0.5, 0.75])
    out = heaviside_projection(rho, beta=0.01, eta=0.5)
    # The map is approximately linear at small beta; midpoint should be 0.5.
    assert out[1] == pytest.approx(0.5, abs=1e-3)
    # Symmetry around eta=0.5: H(0.25) + H(0.75) = 1 to high precision.
    assert (out[0] + out[2]) == pytest.approx(1.0, abs=1e-10)


def test_heaviside_high_beta_near_step():
    # At large beta, H acts as a near-step at eta=0.5.
    rho = np.array([0.4, 0.6])
    out = heaviside_projection(rho, beta=64.0, eta=0.5)
    assert out[0] < 0.05, f"H(0.4, beta=64) should be near 0, got {out[0]}"
    assert out[1] > 0.95, f"H(0.6, beta=64) should be near 1, got {out[1]}"


def test_heaviside_derivative_matches_finite_difference():
    rho = np.array([0.2, 0.4, 0.5, 0.6, 0.8])
    eps = 1e-6
    for beta in (1.0, 8.0, 32.0):
        analytic = heaviside_derivative(rho, beta=beta, eta=0.5)
        h_plus = heaviside_projection(rho + eps, beta=beta, eta=0.5)
        h_minus = heaviside_projection(rho - eps, beta=beta, eta=0.5)
        numeric = (h_plus - h_minus) / (2 * eps)
        np.testing.assert_allclose(analytic, numeric, rtol=1e-4, atol=1e-6)


def test_rasterize_axis_aligned_square():
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    spec = GridSpec(x_min=0, x_max=10, y_min=0, y_max=10, cell_size=1.0)
    rho = rasterize_polygon(poly, spec)
    assert rho.shape == (10, 10)
    assert np.allclose(rho, 1.0)


def test_rasterize_partial_coverage():
    poly = Polygon([(0, 0), (5, 0), (5, 5), (0, 5)])
    spec = GridSpec(x_min=0, x_max=10, y_min=0, y_max=10, cell_size=1.0)
    rho = rasterize_polygon(poly, spec)
    assert rho[:5, :5].sum() == pytest.approx(25.0)
    assert rho[5:, 5:].sum() == 0.0


def test_fixed_region_mask():
    grid = GridSpec(x_min=0, x_max=10, y_min=0, y_max=10, cell_size=1.0)
    anchor_rect = Polygon([(0, 0), (2, 0), (2, 10), (0, 10)])
    mask = build_fixed_mask(grid, [anchor_rect])
    assert mask.shape == (10, 10)
    assert mask[:, :2].all()
    assert not mask[:, 2:].any()


def test_helmholtz_filter_impulse_response():
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=20, cell_size=1.0)
    impulse = np.zeros((grid.ny, grid.nx))
    impulse[10, 10] = 1.0
    smoothed = helmholtz_filter(impulse, grid, r_min=2.0)
    assert smoothed.sum() == pytest.approx(1.0, rel=1e-2)
    assert smoothed[10, 10] < 0.5
    assert smoothed[9, 10] == pytest.approx(smoothed[11, 10], rel=1e-3)
    assert smoothed[10, 9] == pytest.approx(smoothed[10, 11], rel=1e-3)


def test_round_trip_rasterize_extract():
    poly = Polygon([(2, 2), (18, 2), (18, 18), (2, 18)])
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=20, cell_size=0.5)
    rho = rasterize_polygon(poly, grid)
    extracted = extract_polygon(rho, grid, threshold=0.5)
    assert extracted is not None
    assert extracted.area == pytest.approx(poly.area, rel=0.05)


# --- Adversarial topology coverage for extract_polygon ---------------------
#
# The current `extract_polygon` falls back to picking the largest connected
# component of a cell-rectangle union. That silently *heals* slot holes and
# discards valid disconnected geometry (e.g. a fixed island plus a flexure
# blade). These tests exercise the topologies that actually appear in
# flexures: slot holes, multi-cut blades, and disconnected islands plus
# fixed-mask round-tripping.


def _total_area(geom):
    """Return total area of a Polygon or MultiPolygon (or 0 for None)."""
    if geom is None:
        return 0.0
    if isinstance(geom, MultiPolygon):
        return sum(g.area for g in geom.geoms)
    return geom.area


def _has_interior_ring(geom) -> bool:
    """True iff geom is a Polygon with >=1 interior ring or any sub-polygon
    of a MultiPolygon has an interior ring."""
    if geom is None:
        return False
    if isinstance(geom, MultiPolygon):
        return any(len(g.interiors) > 0 for g in geom.geoms)
    return len(geom.interiors) > 0


def test_extract_polygon_preserves_slot_hole():
    """A 20x10 plate with a 5x3 hole in the middle. The extracted polygon
    must keep the hole, not silently heal it.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=0.5)
    plate = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    hole = Polygon([(7.5, 3.5), (12.5, 3.5), (12.5, 6.5), (7.5, 6.5)])
    rho_plate = rasterize_polygon(plate, grid)
    rho_hole = rasterize_polygon(hole, grid)
    rho = np.clip(rho_plate - rho_hole, 0.0, 1.0)

    extracted = extract_polygon(rho, grid, threshold=0.5)
    assert extracted is not None
    assert isinstance(extracted, (Polygon, MultiPolygon))

    expected_area = plate.area - hole.area
    assert _total_area(extracted) == pytest.approx(expected_area, rel=0.05), (
        f"hole was healed: extracted area {_total_area(extracted):.3f} "
        f"vs expected {expected_area:.3f} (plate {plate.area} - hole {hole.area})"
    )
    assert _has_interior_ring(extracted), (
        "expected an interior ring for the slot hole; got a filled outline"
    )


def test_extract_polygon_preserves_double_blade_cuts():
    """20x10 plate with two horizontal through-cuts (5x0.5 mm each).
    Both slots must survive round-trip extraction.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=0.25)
    plate = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    slot_a = Polygon([(7.5, 3.5), (12.5, 3.5), (12.5, 4.0), (7.5, 4.0)])
    slot_b = Polygon([(7.5, 6.0), (12.5, 6.0), (12.5, 6.5), (7.5, 6.5)])
    rho_plate = rasterize_polygon(plate, grid)
    rho_a = rasterize_polygon(slot_a, grid)
    rho_b = rasterize_polygon(slot_b, grid)
    rho = np.clip(rho_plate - rho_a - rho_b, 0.0, 1.0)

    extracted = extract_polygon(rho, grid, threshold=0.5)
    assert extracted is not None
    assert isinstance(extracted, (Polygon, MultiPolygon))

    expected_area = plate.area - slot_a.area - slot_b.area
    assert _total_area(extracted) == pytest.approx(expected_area, rel=0.05), (
        f"one or both slots were healed: extracted area "
        f"{_total_area(extracted):.3f} vs expected {expected_area:.3f}"
    )

    # Count the total interior rings: should be at least 2 (the two slots),
    # whether returned as one Polygon-with-2-holes or otherwise.
    if isinstance(extracted, MultiPolygon):
        n_interiors = sum(len(g.interiors) for g in extracted.geoms)
    else:
        n_interiors = len(extracted.interiors)
    assert n_interiors >= 2, (
        f"expected >=2 interior rings (one per slot); got {n_interiors}"
    )


def test_extract_polygon_filters_disconnected_speckles():
    """A density field with one main solid region plus a few isolated
    1-2 cell speckles. Extraction should drop the speckles.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=0.5)
    main_block = Polygon([(2, 2), (18, 2), (18, 8), (2, 8)])
    rho = rasterize_polygon(main_block, grid)

    # Sprinkle deterministic 1-2 cell islands well clear of the main block.
    rng = np.random.default_rng(seed=42)
    speckle_cells = [(0, 0), (0, 39), (19, 0), (19, 39), (1, 20)]
    for j, i in speckle_cells:
        rho[j, i] = 1.0
    # One 2-cell speckle.
    rho[19, 38] = 1.0
    rho[19, 39] = 1.0
    # Touch RNG so the seed is meaningful (placeholder for future variants).
    _ = rng.random()

    extracted = extract_polygon(rho, grid, threshold=0.5)
    assert extracted is not None
    assert isinstance(extracted, (Polygon, MultiPolygon))

    # The expected area is the main block; speckles should be filtered.
    # Allow ~5% tolerance for grid quantization.
    expected_area = main_block.area
    assert _total_area(extracted) == pytest.approx(expected_area, rel=0.05), (
        f"speckles not filtered: extracted area {_total_area(extracted):.3f} "
        f"vs expected ~{expected_area:.3f}"
    )

    # If MultiPolygon, all sub-polys should be substantially larger than a
    # single cell (cell_area = 0.25); set the bar at 4 cells.
    cell_area = grid.cell_size ** 2
    if isinstance(extracted, MultiPolygon):
        for g in extracted.geoms:
            assert g.area > 4 * cell_area, (
                f"sub-polygon of area {g.area:.4f} survived; expected speckles "
                f"smaller than {4 * cell_area} to be filtered"
            )


def test_extract_polygon_respects_fixed_solid_and_void_masks():
    """A density field with fixed-solid and fixed-void regions. After running
    through helmholtz_filter and extract_polygon, the fixed regions must be
    respected (solid stays inside extracted geometry, void stays outside)
    within ~1 cell tolerance.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=0.5)
    h = grid.cell_size

    # A noisy mid-density base so neither region is trivially saturated.
    rng = np.random.default_rng(seed=123)
    rho = 0.4 + 0.1 * rng.standard_normal((grid.ny, grid.nx))
    rho = np.clip(rho, 0.0, 1.0)

    # Define fixed regions as polygons -> masks.
    solid_poly = Polygon([(1.0, 1.0), (4.0, 1.0), (4.0, 4.0), (1.0, 4.0)])
    void_poly = Polygon([(15.0, 5.0), (19.0, 5.0), (19.0, 9.0), (15.0, 9.0)])
    fixed_solid_mask = build_fixed_mask(grid, [solid_poly])
    fixed_void_mask = build_fixed_mask(grid, [void_poly])

    # Apply fixed masks then helmholtz filter then re-apply (typical SIMP order).
    rho[fixed_solid_mask] = 1.0
    rho[fixed_void_mask] = 0.0
    rho_smoothed = helmholtz_filter(rho, grid, r_min=1.0)
    rho_smoothed[fixed_solid_mask] = 1.0
    rho_smoothed[fixed_void_mask] = 0.0

    extracted = extract_polygon(rho_smoothed, grid, threshold=0.5)
    assert extracted is not None
    assert isinstance(extracted, (Polygon, MultiPolygon))

    # Sample fixed-solid cell centers: each must lie inside extracted geometry.
    js, is_ = np.where(fixed_solid_mask)
    solid_inside = 0
    solid_total = len(js)
    for j, i in zip(js.tolist(), is_.tolist()):
        from shapely.geometry import Point
        x = grid.x_min + (i + 0.5) * h
        y = grid.y_min + (j + 0.5) * h
        if extracted.covers(Point(x, y)):
            solid_inside += 1
    # Allow up to ~1-cell-perimeter slack; require >= 90 % coverage.
    assert solid_inside / max(solid_total, 1) >= 0.9, (
        f"fixed_solid_mask not respected: only "
        f"{solid_inside}/{solid_total} solid cells inside extracted geometry"
    )

    # Sample fixed-void cell centers: each must NOT lie inside extracted.
    js, is_ = np.where(fixed_void_mask)
    void_outside = 0
    void_total = len(js)
    for j, i in zip(js.tolist(), is_.tolist()):
        from shapely.geometry import Point
        x = grid.x_min + (i + 0.5) * h
        y = grid.y_min + (j + 0.5) * h
        if not extracted.covers(Point(x, y)):
            void_outside += 1
    assert void_outside / max(void_total, 1) >= 0.9, (
        f"fixed_void_mask not respected: only "
        f"{void_outside}/{void_total} void cells outside extracted geometry"
    )


def test_extract_polygon_filters_speckle_by_min_island_area():
    """A 3x3 speckle (9 cells) far from the main structure should be removed
    by an explicit min_island_area filter, not by accident of being smaller
    than the main piece."""
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=20, cell_size=0.5)
    rho = np.zeros((grid.ny, grid.nx))
    # Main structure: 10x8 rectangle at (3,3) to (13,11) in grid coords
    rho[6:22, 6:26] = 1.0
    # Far-away 3x3 speckle (9 cells) at (32,32) to (35,35) in grid coords
    rho[32:35, 32:35] = 1.0
    extracted = extract_polygon(rho, grid, threshold=0.5, min_island_area=5.0)
    assert extracted is not None
    # Main structure area is 10*8 = 80 mm² (cell_size=0.5, so 16x20 cells = 320 cells × 0.25 = 80)
    # Speckle is 9 cells × 0.25 = 2.25 mm² — should be filtered
    expected_main_area = 16 * 20 * 0.5 * 0.5
    assert extracted.area == pytest.approx(expected_main_area, rel=0.05)


def test_extract_polygon_returns_multipolygon_for_disconnected_solids():
    """Two separate solid regions, each above min_island_area, should be
    returned as a MultiPolygon, not silently dropped to the larger one."""
    grid = GridSpec(x_min=0, x_max=30, y_min=0, y_max=10, cell_size=0.5)
    rho = np.zeros((grid.ny, grid.nx))
    # Two 5x5 solid regions separated by a void band
    rho[5:15, 4:14] = 1.0    # left block
    rho[5:15, 36:46] = 1.0   # right block
    extracted = extract_polygon(
        rho, grid, threshold=0.5, min_island_area=5.0, return_multipolygon=True,
    )
    from shapely.geometry import MultiPolygon
    assert isinstance(extracted, MultiPolygon), f"got {type(extracted).__name__}"
    assert len(list(extracted.geoms)) == 2
    # Each block is 10x10 cells × 0.25 = 25 mm²
    for geom in extracted.geoms:
        assert geom.area == pytest.approx(25.0, rel=0.05)
