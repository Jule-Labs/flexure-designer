"""Tests for refine_slot_plate in builder/fabrication.py.

Covers:
- Returns a single Polygon (single_component True) for simple recipes.
- No fusing gaps for a well-spaced mechanism.
- 4 mounting-hole interiors present when mounting_holes=True; fewer when False.
- components_dropped is an int.
- wire_start_holes=True adds interior pilot-hole interiors.
- slot_width respects the FDM floor (clearance_mm=0.1 → slot_width = 0.8).
- slot_width respects the wire_edm floor.
- Report dict has the required keys.
- process="invalid" raises ValueError.
"""
from __future__ import annotations

import math

import flexure_designer_gen3.builder  # noqa: F401 — registration
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.fabrication import refine_slot_plate


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _count_interiors(geom) -> int:
    """Count the number of interior rings in a Polygon or MultiPolygon."""
    if geom.geom_type == "Polygon":
        return len(list(geom.interiors))
    if geom.geom_type == "MultiPolygon":
        return sum(len(list(p.interiors)) for p in geom.geoms)
    return 0


def _count_near_circular_interiors(geom, target_diam_mm: float, tol: float = 0.5) -> int:
    """Count interior rings whose bounding-box dimensions are within *tol* mm of
    *target_diam_mm* — a proxy for circular holes of a known diameter."""
    from shapely.geometry import Polygon

    polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    count = 0
    for poly in polys:
        for ring in poly.interiors:
            hole = Polygon(ring)
            minx, miny, maxx, maxy = hole.bounds
            w, h = maxx - minx, maxy - miny
            if abs(w - target_diam_mm) < tol and abs(h - target_diam_mm) < tol:
                count += 1
    return count


# ---------------------------------------------------------------------------
# Fixtures / shared setups
# ---------------------------------------------------------------------------

def _parallel_guide_comp():
    return get_example("parallel_guide")


def _lever_comp():
    return get_example("lever_amplifier")


# ---------------------------------------------------------------------------
# 1. Single Polygon + single_component True
# ---------------------------------------------------------------------------

def test_returns_single_polygon_parallel_guide():
    comp = _parallel_guide_comp()
    geom, report = refine_slot_plate(comp)
    assert geom.geom_type == "Polygon", (
        f"Expected one Polygon, got {geom.geom_type}"
    )
    assert report["single_component"] is True


def test_returns_single_polygon_lever():
    comp = _lever_comp()
    geom, report = refine_slot_plate(comp)
    assert geom.geom_type == "Polygon", (
        f"Expected one Polygon, got {geom.geom_type}"
    )
    assert report["single_component"] is True


# ---------------------------------------------------------------------------
# 2. No fusing gaps for well-spaced mechanisms
# ---------------------------------------------------------------------------

def test_no_fusing_gaps_parallel_guide():
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp)
    assert report["fusing_gaps"] == [], (
        f"Unexpected fusing gaps in parallel_guide: {report['fusing_gaps']}"
    )


def test_no_fusing_gaps_lever():
    comp = _lever_comp()
    _, report = refine_slot_plate(comp)
    assert report["fusing_gaps"] == [], (
        f"Unexpected fusing gaps in lever_amplifier: {report['fusing_gaps']}"
    )


# ---------------------------------------------------------------------------
# 3. Mounting holes: 4 near-circular interiors when True; fewer when False
# ---------------------------------------------------------------------------

def test_four_mounting_holes_present():
    """With mounting_holes=True the returned plate has 4 ~3.2 mm diameter holes."""
    comp = _parallel_guide_comp()
    geom, report = refine_slot_plate(comp, mounting_holes=True)
    n_holes = _count_near_circular_interiors(geom, target_diam_mm=3.2)
    assert n_holes == 4, (
        f"Expected 4 mounting holes (~3.2 mm diam), found {n_holes}"
    )


def test_fewer_interiors_without_mounting_holes():
    """With mounting_holes=False the plate has fewer interiors than with True."""
    comp = _parallel_guide_comp()
    geom_with, _ = refine_slot_plate(comp, mounting_holes=True)
    geom_without, _ = refine_slot_plate(comp, mounting_holes=False)
    n_with = _count_interiors(geom_with)
    n_without = _count_interiors(geom_without)
    assert n_with > n_without, (
        f"mounting_holes=True should add interiors: {n_with} vs {n_without}"
    )


def test_mounting_holes_are_actually_cut():
    """Each default mounting-hole center must NOT be contained in the solid plate."""
    from shapely.geometry import Point
    from flexure_designer_gen3.builder.fabrication import (
        default_mounting_holes, _frame_outer,
    )

    comp = _parallel_guide_comp()
    geom, _ = refine_slot_plate(comp, mounting_holes=True)
    holes = default_mounting_holes(comp)
    for h in holes:
        assert not geom.contains(Point(h.x_mm, h.y_mm)), (
            f"Mounting hole {h.id} at ({h.x_mm},{h.y_mm}) was not cut"
        )


# ---------------------------------------------------------------------------
# 4. components_dropped is an int
# ---------------------------------------------------------------------------

def test_components_dropped_is_int():
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp)
    assert isinstance(report["components_dropped"], int)
    assert report["components_dropped"] >= 0


# ---------------------------------------------------------------------------
# 5. wire_start_holes=True adds interior circles inside the slot loops
# ---------------------------------------------------------------------------

def test_wire_start_holes_removes_material():
    """wire_start_holes=True should remove solid material (the pilot disc bites
    into the solid edge adjacent to the slot).  The plate area must be strictly
    smaller with start holes than without.  Uses mounting_holes=False so that
    only the start-hole effect is isolated."""
    comp = _parallel_guide_comp()
    geom_no, r_no = refine_slot_plate(comp, process="wire_edm",
                                      wire_start_holes=False, mounting_holes=False)
    geom_yes, r_yes = refine_slot_plate(comp, process="wire_edm",
                                        wire_start_holes=True, mounting_holes=False)
    assert r_yes["area_mm2"] < r_no["area_mm2"], (
        f"wire_start_holes=True must remove material: "
        f"area_no={r_no['area_mm2']:.3f} area_yes={r_yes['area_mm2']:.3f}"
    )
    # The area reduction should be close to n_holes × π × r² (each disc ~0.785 mm²).
    removed = r_no["area_mm2"] - r_yes["area_mm2"]
    assert removed > 0.5, f"Too little material removed: {removed:.4f} mm²"


# ---------------------------------------------------------------------------
# 6. slot_width respects process floors
# ---------------------------------------------------------------------------

def test_fdm_floor_applied_when_clearance_too_small():
    """clearance_mm=0.1 is below the FDM floor (0.8 mm); slot_width must be 0.8."""
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp, process="fdm", clearance_mm=0.1)
    assert report["slot_width_mm"] == pytest.approx(0.8, abs=1e-9), (
        f"slot_width_mm should be clamped to FDM floor 0.8, got {report['slot_width_mm']}"
    )


def test_wire_edm_floor_applied_when_clearance_too_small():
    """clearance_mm=0.1 is below the wire_edm floor (0.35 mm); slot_width must be 0.35."""
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp, process="wire_edm", clearance_mm=0.1)
    assert report["slot_width_mm"] == pytest.approx(0.35, abs=1e-9), (
        f"slot_width_mm should be clamped to wire_edm floor 0.35, got {report['slot_width_mm']}"
    )


def test_min_slot_mm_overrides_floor():
    """min_slot_mm=1.5 (above FDM floor 0.8) must be the effective slot width
    when clearance_mm is also below 1.5."""
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp, process="fdm", clearance_mm=0.1, min_slot_mm=1.5)
    assert report["slot_width_mm"] == pytest.approx(1.5, abs=1e-9), (
        f"slot_width_mm should equal min_slot_mm=1.5, got {report['slot_width_mm']}"
    )


def test_motion_derived_clearance_wins_when_large():
    """When the motion-derived clearance exceeds both the floor and min_slot_mm,
    it should be the effective slot width."""
    comp = _parallel_guide_comp()
    # Provide a large explicit clearance well above any floor.
    large = 3.0
    _, report = refine_slot_plate(comp, process="fdm", clearance_mm=large)
    assert report["slot_width_mm"] == pytest.approx(large, abs=1e-9), (
        f"slot_width_mm should be the explicit clearance {large}, got {report['slot_width_mm']}"
    )


# ---------------------------------------------------------------------------
# 7. Report dict has the required keys
# ---------------------------------------------------------------------------

def test_report_keys_present():
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp)
    required = {
        "slot_width_mm",
        "components_dropped",
        "fusing_gaps",
        "single_component",
        "mount_count",
        "area_mm2",
    }
    assert required <= set(report.keys()), (
        f"Missing report keys: {required - set(report.keys())}"
    )


def test_report_area_positive():
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp)
    assert report["area_mm2"] > 0


def test_report_mount_count():
    comp = _parallel_guide_comp()
    _, report = refine_slot_plate(comp)
    expected = sum(1 for a in comp.anchors if a.role == "mount")
    assert report["mount_count"] == expected


# ---------------------------------------------------------------------------
# 8. Invalid process raises ValueError
# ---------------------------------------------------------------------------

def test_invalid_process_raises():
    import pytest as _pytest
    comp = _parallel_guide_comp()
    with _pytest.raises(ValueError, match="unknown process"):
        refine_slot_plate(comp, process="unknown_cut")


# ---------------------------------------------------------------------------
# 9. Geometry is larger than the raw mechanism outline (stock is dense plate)
# ---------------------------------------------------------------------------

def test_plate_larger_than_mechanism_outline():
    from flexure_designer_gen3.builder.export import composition_outline
    comp = _parallel_guide_comp()
    geom, _ = refine_slot_plate(comp)
    mech = composition_outline(comp)
    assert geom.area > mech.area, (
        "Dense plate must be larger than the raw mechanism outline"
    )


# ---------------------------------------------------------------------------
# 10. Mounts are solid (not cut away)
# ---------------------------------------------------------------------------

def test_mounts_are_in_solid_plate():
    from shapely.geometry import Point
    comp = _parallel_guide_comp()
    geom, _ = refine_slot_plate(comp)
    for a in comp.anchors:
        if a.role == "mount":
            assert geom.buffer(1e-6).contains(Point(a.x_mm, a.y_mm)), (
                f"mount {a.id} at ({a.x_mm},{a.y_mm}) is not in solid plate material"
            )


# Bring in pytest so approx is available at module level for the slot-width tests.
import pytest
