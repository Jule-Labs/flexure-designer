from dataclasses import replace

import pytest
from shapely.geometry import Point, Polygon

from flexure_designer_gen3.builder import guide_evolution, guide_search
from flexure_designer_gen3.builder.composition import MountingHole
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.fabrication import default_mounting_holes, refine_slot_plate


def _comp():
    return get_example("parallel_guide")


def test_uses_supplied_holes_instead_of_replacing_with_corner_defaults():
    comp = _comp()
    # Shift the lower-left hole 10 mm along the bottom stock band.
    original = default_mounting_holes(comp)[0]
    supplied = (replace(original, x_mm=original.x_mm + 10),)
    result, _ = refine_slot_plate(replace(comp, mounting_holes=supplied))
    assert not result.contains(Point(supplied[0].x_mm, supplied[0].y_mm))
    assert result.contains(Point(original.x_mm, original.y_mm))


def test_empty_holes_keep_corner_defaults_and_false_suppresses_them():
    comp = _comp()
    defaults = default_mounting_holes(comp)
    with_holes, _ = refine_slot_plate(comp)
    without_holes, _ = refine_slot_plate(comp, mounting_holes=False)
    assert all(not with_holes.contains(Point(h.x_mm, h.y_mm)) for h in defaults)
    assert all(without_holes.contains(Point(h.x_mm, h.y_mm)) for h in defaults)


@pytest.mark.parametrize(
    "holes, message",
    [
        ((MountingHole("bad", float("nan"), 4, 3.2),), "finite"),
        ((default_mounting_holes(_comp(), diameter_mm=8)[0],), "boundary"),
        ((MountingHole("outside", -100, -100, 3.2),), "outside"),
        ((MountingHole("a", 4, 4, 4), MountingHole("b", 5, 4, 4)), "overlap"),
    ],
)
def test_rejects_invalid_supplied_holes(holes, message):
    with pytest.raises(ValueError, match=message):
        refine_slot_plate(replace(_comp(), mounting_holes=holes))


def test_rejects_supplied_hole_through_mechanism():
    comp = _comp()
    from flexure_designer_gen3.builder.export import composition_outline

    x, y = composition_outline(comp).centroid.coords[0]
    holes = (MountingHole("through_mechanism", x, y, 4),)
    with pytest.raises(ValueError, match="mechanism|slot"):
        refine_slot_plate(replace(comp, mounting_holes=holes))


def test_rejects_supplied_hole_intersecting_slot():
    comp = _comp()
    # This point sits in the clearance moat just outside a mechanism edge.
    hole = MountingHole("through_slot", 9.5, 5.5, 0.5)
    with pytest.raises(ValueError, match="slot"):
        refine_slot_plate(replace(comp, mounting_holes=(hole,)))


def test_dropped_explicit_hole_is_reported_but_holes_can_be_suppressed():
    comp = guide_search.build(guide_evolution.control(17).selection, "compound")
    comp = replace(comp, mounting_holes=(MountingHole("lost", 64, 45, 2),))

    with pytest.raises(ValueError, match="lost.*discarded"):
        refine_slot_plate(comp, process="laser")

    plate, _ = refine_slot_plate(comp, process="laser", mounting_holes=False)
    assert not plate.is_empty


def test_retains_exact_frame_hole_ring_when_a_slug_drops():
    comp = guide_search.build(guide_evolution.control(17).selection, "compound")
    hole = default_mounting_holes(comp)[0]
    comp = replace(comp, mounting_holes=(hole,))

    plate, report = refine_slot_plate(comp, process="laser")

    assert report["components_dropped"] > 0
    expected_ring = Point(hole.x_mm, hole.y_mm).buffer(hole.diameter_mm / 2, quad_segs=32)
    assert any(expected_ring.equals(Polygon(ring)) for ring in plate.interiors)
