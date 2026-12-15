import json
from math import hypot

import numpy as np
import pytest

from flexure_designer_gen3.builder import stage_beam
from flexure_designer_gen3.builder.oop_frame import _fixed_dofs_3d, _solve_3d
from flexure_designer_gen3.builder.stage_beam import evaluate
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, solve_linear_frame


@pytest.fixture
def stage():
    rail = tuple(f"rail{i}" for i in range(9))
    nodes = {name: NonlinearNode(name, 5 * i - 20, 0, "rail", False) for i, name in enumerate(rail)}
    for name, x, y, fixed in (
        ("left_base", -15, -12, True),
        ("right_base", 15, -10, True),
        ("reaction", 0, -10, False),
        ("reaction_base", -4, -20, True),
    ):
        nodes[name] = NonlinearNode(name, x, y, "base" if fixed else "seat", fixed)

    def beam(a, b, width):
        length = hypot(nodes[b].x_mm - nodes[a].x_mm, nodes[b].y_mm - nodes[a].y_mm)
        return CorotationalBeamElement(
            f"{a}-{b}", a, b, 200_000, 2 * width, 2 * width**3 / 12, length, "blade", 1
        )

    members = [beam(a, b, 4) for a, b in zip(rail[:-1], rail[1:], strict=True)]
    members.extend(
        beam(a, b, 1)
        for a, b in (
            ("left_base", rail[1]),
            ("right_base", rail[7]),
            ("reaction_base", "reaction"),
        )
    )
    model = NonlinearModel(
        tuple(nodes.values()), tuple(members), rail[4], rail[4], (), (), "parametric", ()
    )
    return model, {"rail": rail, "drive": rail[4], "reaction": "reaction"}


def test_linear_rail_motion_and_free_drive_stiffness(stage):
    model, ports = stage
    result = evaluate(model, **ports, stroke=0.1)
    json.dumps(result, allow_nan=False)
    drive_y = result["displacement"][ports["drive"]][1]
    reaction_y = result["displacement"][ports["reaction"]][1]
    assert drive_y > 0
    assert reaction_y < 0
    assert drive_y - reaction_y == pytest.approx(0.1)
    assert result["input_mm"] == pytest.approx(0.1)
    for node in ("left_base", "right_base", "reaction_base"):
        assert result["displacement"][node] == [0, 0]

    x, dx, dy = np.array([(s["x"], s["dx"], s["dy"]) for s in result["samples"]]).T
    slope, intercept = np.polyfit(x, dy, 1)
    assert result["travel_mm"] == pytest.approx(dy.mean())
    assert result["ratio"] == pytest.approx(0.1 / dy.mean())
    assert result["drift"] == pytest.approx(100 * max(abs(dx)) / abs(dy.mean()))
    assert result["tilt"] == pytest.approx(slope * 1e6)
    assert result["bow"] == pytest.approx(max(abs(dy - (slope * x + intercept))) * 1e3)
    assert result["bow"] > 0
    assert result["stress"] > 0

    fixed = _fixed_dofs_3d([(n.name, i) for n in model.nodes if n.fixed for i in range(3)])
    compliance = []
    for axis in range(3):
        unit_load = tuple(float(i == axis) for i in range(6))
        u, dofs = _solve_3d(model, fixed, {ports["drive"]: unit_load})
        compliance.append(u[dofs[ports["drive"]] + axis])
    assert result["cross"] == pytest.approx(compliance[1] / compliance[0])
    assert result["z"] == pytest.approx(compliance[1] / compliance[2])


def test_rail_load_profiles_use_independent_upward_unit_loads(stage):
    model, ports = stage
    result = evaluate(model, **ports, stroke=0.1, stack_k=1000.0)
    assert evaluate(model, **ports, stroke=0.1, stiffness=False)["loads"] == []
    x = np.array([sample["x"] for sample in result["samples"]])
    fixed = [(n.name, i) for n in model.nodes if n.fixed for i in range(3)]
    for index, reading in zip((1, 4, 7), result["loads"], strict=True):
        frame = solve_linear_frame(model, loads={ports["rail"][index]: (0, 1, 0)}, fixed_dofs=fixed)
        dy = frame.displacements_mm[[frame.dof_map[node][1] for node in ports["rail"]]]
        slope, intercept = np.polyfit(x, dy, 1)
        assert reading == pytest.approx(
            {
                "x": x[index],
                "mean_um": 1e3 * dy.mean(),
                "tilt": 1e6 * slope,
                "bow": 1e3 * np.max(np.abs(dy - (slope * x + intercept))),
                "spread_um": 1e3 * np.ptp(dy),
            }
        )


@pytest.mark.parametrize(("stroke", "stack_k"), [(1e-4, None), (1e-4, 1000.0), (-1e-4, 1000.0)])
def test_nonlinear_stroke_matches_linear_at_small_motion(stage, stroke, stack_k):
    model, ports = stage
    linear = evaluate(model, **ports, stroke=stroke, stack_k=stack_k, stiffness=False)
    nonlinear = evaluate(model, **ports, stroke=stroke, stack_k=stack_k, nonlinear=True)
    json.dumps(nonlinear, allow_nan=False)
    for key in ("ratio", "force", "stress", "travel_mm", "tilt", "bow", "drive_angle"):
        assert nonlinear[key] == pytest.approx(linear[key], rel=0.005), key
    reaction_compression = nonlinear["force"] / stack_k if stack_k is not None else 0
    assert nonlinear["input_mm"] + reaction_compression == pytest.approx(stroke, rel=1e-7)
    if stack_k is not None:
        assert abs(nonlinear["input_mm"]) < abs(stroke)
    if stroke < 0:
        assert nonlinear["force"] < 0
        assert nonlinear["input_mm"] < 0
        assert nonlinear["travel_mm"] < 0
    assert linear["cross"] is None
    assert linear["z"] is None


def test_drive_angle_subtracts_the_reaction_rotation(stage):
    model, ports = stage
    result = evaluate(model, **ports, stroke=0.1, stiffness=False)
    drive, reaction = ports["drive"], ports["reaction"]
    force = result["force"]
    frame = solve_linear_frame(
        model,
        loads={drive: (0, force, 0), reaction: (0, -force, 0)},
        fixed_dofs=[(n.name, i) for n in model.nodes if n.fixed for i in range(3)],
    )
    drive_angle = frame.displacements_mm[frame.dof_map[drive][2]]
    reaction_angle = frame.displacements_mm[frame.dof_map[reaction][2]]
    assert abs(reaction_angle) > 1e-4
    assert result["drive_angle"] == pytest.approx(drive_angle - reaction_angle)


def test_signed_stroke_without_reaction(stage):
    model, ports = stage
    result = evaluate(model, rail=ports["rail"], drive=ports["drive"], reaction=None, stroke=-0.1)
    assert result["force"] < 0
    assert result["input_mm"] == pytest.approx(-0.1)
    assert result["travel_mm"] < 0
    assert result["displacement"][ports["reaction"]] == [0, 0]


@pytest.mark.parametrize(
    ("times", "message", "attempts"),
    [(iter((0, 1, 21)), "timed out", 1), (iter((0,) * 13), "could not reach", 12)],
)
def test_nonconverging_stroke_stops_with_bounded_work(stage, monkeypatch, times, message, attempts):
    model, ports = stage
    iterations = []

    def fail(model, *, max_iter, **kwargs):
        iterations.append(max_iter)
        raise LinearSolveError("invalid trial load")

    monkeypatch.setattr(stage_beam, "monotonic", lambda: next(times))
    monkeypatch.setattr(stage_beam, "solve_corotational", fail)
    with pytest.raises(ValueError, match=message):
        evaluate(model, **ports, stroke=1, nonlinear=True, stiffness=False)
    assert iterations == [14] * attempts
