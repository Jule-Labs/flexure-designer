"""Section and assembled hinge checks for #30."""

import json
import math

import pytest

from flexure_designer_gen3.builder.oop_frame import _solve_3d
from flexure_designer_gen3.builder.out_of_plane import (
    rectangular_torsion_constant,
    torsion_bar_hinge,
)
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearModel, NonlinearNode

BAR = {
    "length_mm": 30,
    "width_mm": 0.6,
    "depth_mm": 3,
    "shear_modulus_mpa": 26_000,
    "torque_nmm": 1,
}


@pytest.mark.parametrize(
    "long_side,reference", [(1, 0.140577015), (2, 0.457363354), (3, 0.789950793), (10, 3.123250375)]
)
def test_rectangular_series(long_side, reference):
    j = rectangular_torsion_constant(long_side, 1)
    assert j == pytest.approx(reference, rel=1e-8)
    assert j == rectangular_torsion_constant(1, long_side)
    assert rectangular_torsion_constant(2, 2 * long_side) == pytest.approx(16 * j)


@pytest.mark.parametrize("torque", [-1.0, 0.0, 1.0])
def test_stage_rotation_and_reactions(torque):
    report = torsion_bar_hinge(**{**BAR, "torque_nmm": torque})
    json.dumps(report, allow_nan=False)
    assert report["tier"] == "closed-form-proxy"
    assert report["reaction_per_mount_nmm"] * 2 + torque == 0
    assert report["hinge_stiffness_nmm_per_rad"] == pytest.approx(327.2069783)
    assert report["stage_rotation_rad"] == pytest.approx(torque * 0.00305616954)

    # One clamped bar on either side of the loaded stage node, along global X.
    nodes = tuple(
        NonlinearNode(name=name, x_mm=x, y_mm=0, role="carrier", fixed=False)
        for name, x in (("left", -30), ("stage", 0), ("right", 30))
    )
    elements = tuple(
        CorotationalBeamElement(
            name=f"bar{i}",
            node_a=nodes[i].name,
            node_b=nodes[i + 1].name,
            E_mpa=2 * 26_000 * (1 + 0.33),
            area_mm2=3 * 0.6,
            inertia_mm4=3 * 0.6**3 / 12,
            length_mm=30,
            family="blade",
            blade_count=1,
        )
        for i in range(2)
    )
    model = NonlinearModel(
        nodes=nodes,
        elements=elements,
        input_port="stage",
        output_port="stage",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    fixed = [(end, i) for end in ("left", "right") for i in range(6)]
    u, dm = _solve_3d(model, fixed, {"stage": (0, 0, 0, torque, 0, 0)}, nu=0.33)
    assert u[dm["stage"] + 3] == pytest.approx(report["stage_rotation_rad"], rel=1e-10)


@pytest.mark.parametrize(
    "field,bad",
    [(field, value) for field in BAR for value in (math.nan, math.inf, -math.inf)]
    + [(field, value) for field in BAR if field != "torque_nmm" for value in (0, -1)],
)
def test_invalid_inputs(field, bad):
    with pytest.raises(ValueError):
        torsion_bar_hinge(**{**BAR, field: bad})
