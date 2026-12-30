"""Circular cantilevers under small transverse tip loads (#24)."""

import math

import pytest

from flexure_designer_gen3.builder.arc_blade import ArcBlade
from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


def chain(sweep, count):
    return ArcBlade(20, sweep, 0.4).chain(count, E_mpa=200_000, depth_mm=3, instance_id="arc")


@pytest.mark.parametrize("sweep", [90, -90])
def test_chords_follow_circle_with_no_initial_length_mismatch(sweep):
    arc = chain(sweep, 8)
    assert len(arc.nodes) == 9
    assert len(arc.segments) == len(arc.elements) == 8
    assert len({n.name for n in arc.nodes}) == 9
    assert len({e.name for e in arc.elements}) == 8
    center_y = math.copysign(20, sweep)
    assert arc.nodes[0].x_mm == arc.nodes[0].y_mm == 0
    assert arc.nodes[-1].x_mm == pytest.approx(20)
    assert arc.nodes[-1].y_mm == pytest.approx(center_y)
    for i, element in enumerate(arc.elements):
        a, b = arc.nodes[i : i + 2]
        assert math.hypot(b.x_mm, b.y_mm - center_y) == pytest.approx(20)
        assert (element.node_a, element.node_b) == (a.name, b.name)
        assert element.length_mm == pytest.approx(math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm))
        assert element.length_mm == pytest.approx(arc.segments[i].length)
        assert element.area_mm2 == pytest.approx(1.2)
        assert element.inertia_mm4 == pytest.approx(0.016)
    length = ArcBlade(20, sweep, 0.4).length_mm
    assert length == pytest.approx(10 * math.pi)
    assert arc.segments[-1].s1 < chain(sweep, 16).segments[-1].s1 < length


def tip(sweep, count):
    arc = chain(sweep, count)
    root, end = arc.nodes[0].name, arc.nodes[-1].name
    model = NonlinearModel(
        nodes=arc.nodes,
        elements=arc.elements,
        input_port=end,
        output_port=end,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    result = solve_linear_frame(
        model, loads={end: (0, 1, 0)}, fixed_dofs=[(root, i) for i in range(3)]
    )
    return result.displacements_mm[list(result.dof_map[end])]


@pytest.mark.parametrize("sweep", [90, 180])
def test_tip_compliance_matches_continuous_arc_and_reflection(sweep):
    # Closed integrals for a quarter and half circle under unit global Y load.
    bending = 3 * math.pi / 4 - 2 if sweep == 90 else math.pi / 2
    axial = math.radians(sweep) / 2
    exact = 20**3 * bending / (200_000 * 0.016) + 20 * axial / (200_000 * 1.2)
    x, y, angle = tip(sweep, 64)
    assert y == pytest.approx(exact, rel=0.002)
    assert abs(y - exact) < abs(tip(sweep, 8)[1] - exact)
    assert tip(-sweep, 64) == pytest.approx((-x, y, angle), abs=1e-8)


@pytest.mark.parametrize(
    "dimensions",
    [
        (0, 45, 1),
        (20, 0, 1),
        (20, -181, 1),
        (20, 181, 1),
        (20, 30, 0),
        (20, 30, 40),
        (math.inf, 30, 1),
        (20, math.nan, 1),
        (20, 30, math.inf),
    ],
)
def test_invalid_arc(dimensions):
    with pytest.raises(ValueError):
        ArcBlade(*dimensions)


def test_invalid_discretization():
    with pytest.raises(ValueError):
        chain(90, 1)
    with pytest.raises(TypeError):
        chain(90, 2.5)
