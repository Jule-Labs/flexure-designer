import pytest

from flexure_designer_gen3.builder.point_layout import Point, Points, resolve_points
from flexure_designer_gen3.builder.supports import propose_supports


def _points(drive, readout):
    # The supplied supports are deliberately out of bounds.
    return Points(
        a=Point(x=-100, y=-100),
        b=Point(x=1000, y=1000),
        input=Point(x=drive[0], y=drive[1]),
        output=Point(x=readout[0], y=readout[1]),
    )


def _propose(points, width, height, *, axis="y", ratio=15):
    options = {"axis": axis, "ratio": ratio, "width": width, "height": height}
    candidates = propose_supports(points, **options)
    assert 0 < len(candidates) <= 12
    assert len({(p.a.x, p.a.y, p.b.x, p.b.y) for p in candidates}) == len(candidates)
    for proposal in candidates:
        assert proposal.input is points.input
        assert proposal.output is points.output
        for support in (proposal.a, proposal.b):
            assert 11 <= support.x <= width - 11
            assert 11 <= support.y <= height - 11
    return candidates, tuple(resolve_points(p, **options) for p in candidates)


def test_close_ports_prioritize_a_compact_fold_and_sample_different_proportions():
    candidates, layouts = _propose(_points((39, 19), (13, 34)), 130, 52)
    first = candidates[0]
    assert (first.a.x, first.a.y, first.b.x, first.b.y) == pytest.approx((109, 13, 69, 38))
    assert layouts[0].folded
    assert len({layout.reach for layout in layouts if layout.folded}) >= 2


def test_widely_separated_ports_prioritize_straight_reducers():
    candidates, layouts = _propose(_points((18.7, 30), (218, 45)), 250, 70)
    first = candidates[0]
    assert (first.a.x, first.a.y, first.b.x, first.b.y) == pytest.approx(
        (60, 24, 158, 41), abs=1
    )
    assert not layouts[0].folded


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("travel", [-1, 1])
def test_reducer_proposals_support_both_lateral_sides_and_axial_directions(axis, travel):
    if axis == "x":
        points = _points((35, 50), (35 + travel * 15, 50))
    else:
        points = _points((50, 35), (50, 35 + travel * 15))
    _, layouts = _propose(points, 100, 100, axis=axis)
    assert all(layout.folded and layout.span < 0 for layout in layouts)
    assert {layout.mirrored for layout in layouts} == {True, False}
    assert {layout.reversed for layout in layouts} == {travel < 0}


@pytest.mark.parametrize("axis", ["x", "y"])
def test_guide_proposals_include_preferred_span_and_fit_tighter_plates(axis):
    if axis == "x":
        points = _points((23, 55), (23, 29))
        dims = (46, 100)
    else:
        points = _points((45, 23), (71, 23))
        dims = (100, 46)
    _, layouts = _propose(points, *dims, axis=axis, ratio=1)
    assert [layout.span for layout in layouts] == [24, 22, 16]


@pytest.mark.parametrize("drive,readout,ratio,match", [
    ((5, 50), (71, 50), 1, "11 mm from each plate edge"),
    ((45, 50), (71, 51), 1, "same travel coordinate"),
    ((45, 50), (45, 50), 1, "across the travel axis"),
    ((12, 50), (50, 50), 1, "fit its blades"),
    ((45, 12), (71, 12), 1, "mount span over 8 mm"),
    ((45, 50), (71, 53), 15, "more than 5 mm"),
    ((45, 12), (71, 30), 15, "first pivot and frame"),
])
def test_impossible_port_patterns_explain_what_to_move(drive, readout, ratio, match):
    with pytest.raises(ValueError, match=match):
        propose_supports(_points(drive, readout), axis="y", ratio=ratio, width=100, height=100)
