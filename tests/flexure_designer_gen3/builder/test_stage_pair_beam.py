import json
from math import pi, sin

import numpy as np
import pytest

from flexure_designer_gen3.builder import stage_beam
from flexure_designer_gen3.builder.stage_layout import Pattern, Stack, StageSpec, build
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_corotational import solve_corotational
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, solve_linear_frame


@pytest.fixture
def stage_pair():
    rail = tuple(f"rail{i}" for i in range(9))
    positions = {name: (5 * i - 20, 0) for i, name in enumerate(rail)}
    positions.update(
        left_base=(-14, -8),
        right_base=(15, -10),
        left_seat=(-16, -10),
        right_seat=(17, -10),
        left_seat_base=(-20, -15),
        right_seat_base=(22, -15),
    )
    nodes = tuple(
        NonlinearNode(name, *point, "frame", name.endswith("base"))
        for name, point in positions.items()
    )
    members = [(a, b, 4) for a, b in zip(rail[:-1], rail[1:], strict=True)]
    members.extend(
        [
            ("left_base", rail[1], 0.8),
            ("right_base", rail[7], 1),
            ("left_seat_base", "left_seat", 1),
            ("right_seat_base", "right_seat", 1.2),
        ]
    )
    beams = tuple(
        CorotationalBeamElement(
            f"{a}-{b}",
            a,
            b,
            200_000,
            2 * width,
            2 * width**3 / 12,
            np.linalg.norm(np.subtract(positions[b], positions[a])),
            "blade",
            1,
        )
        for a, b, width in members
    )
    stacks = []
    for drive, reaction in ((rail[2], "left_seat"), (rail[6], "right_seat")):
        d, r = np.array(positions[drive]), np.array(positions[reaction])
        axis = (d - r) / np.linalg.norm(d - r)
        d = d - 1.7 * axis
        r = r + 0.55 * axis
        half_width = 1.5 * np.array([-axis[1], axis[0]])
        corners = tuple(
            tuple(p) for p in (r - half_width, d - half_width, d + half_width, r + half_width)
        )
        stacks.append(Stack(drive=drive, reaction=reaction, axis=tuple(axis), corners=corners))
    model = NonlinearModel(nodes, beams, rail[4], rail[4], (), (), "parametric", ())
    return model, rail, tuple(stacks)


@pytest.mark.parametrize(
    ("nonlinear", "stroke", "mismatch_pct"),
    [(False, 0.02, 0), (False, 0.02, 15), (True, -0.02, 20)],
)
def test_pair_matches_independent_stroke_budgets(stage_pair, nonlinear, stroke, mismatch_pct):
    model, rail, stacks = stage_pair
    stack_k = 1_000.0
    result = stage_beam.evaluate(
        model,
        rail=rail,
        actuators=stacks,
        stroke=stroke,
        stack_k=stack_k,
        nonlinear=nonlinear,
        mismatch_pct=mismatch_pct,
    )
    json.dumps(result, allow_nan=False)
    loads = {}
    for stack, reading in zip(stacks, result["stacks"], strict=True):
        fx, fy = np.array(stack.axis) * reading["force"]
        loads[stack.drive] = (fx, fy, 0)
        loads[stack.reaction] = (-fx, -fy, 0)
    fixed = [(node.name, i) for node in model.nodes if node.fixed for i in range(3)]
    if nonlinear:
        frame = solve_corotational(
            model,
            loads=loads,
            fixed_dofs=fixed,
            n_steps=12,
            max_iter=14,
            tol_rel=1e-7,
            tol_abs=1e-8,
        )
        assert frame.converged
    else:
        frame = solve_linear_frame(model, loads=loads, fixed_dofs=fixed)
    for index, (stack, reading) in enumerate(zip(stacks, result["stacks"], strict=True)):
        drive = frame.displacements_mm[list(frame.dof_map[stack.drive])]
        reaction = frame.displacements_mm[list(frame.dof_map[stack.reaction])]
        dx, dy, angle = drive - reaction
        ax, ay = stack.axis
        free_stroke = stroke * (1 - index * mismatch_pct / 100)
        assert reading["input_mm"] == pytest.approx(ax * dx + ay * dy)
        assert reading["input_mm"] + reading["force"] / stack_k == pytest.approx(free_stroke)
        assert reading["side_um"] == pytest.approx(1e3 * (-ay * dx + ax * dy))
        assert reading["face_side_um"] == pytest.approx(
            reading["side_um"] - 1e3 * (1.7 * sin(drive[2]) + 0.55 * sin(reaction[2]))
        )
        assert reading["seat_skew"] == pytest.approx(3e3 * abs(angle))
        assert result["displacement"][stack.drive] == pytest.approx(drive[:2])
        assert result["displacement"][stack.reaction] == pytest.approx(reaction[:2])

    first, second = result["stacks"]
    assert first["force"] != pytest.approx(second["force"])
    assert result["force"] == max((first["force"], second["force"]), key=abs)
    assert result["seat_skew"] == max(first["seat_skew"], second["seat_skew"])
    assert result["input_mm"] == pytest.approx((first["input_mm"] + second["input_mm"]) / 2)
    assert result["ratio"] == pytest.approx(result["input_mm"] / result["travel_mm"])
    single = stage_beam.evaluate(model, rail=rail, drive=rail[4], stroke=stroke)
    for metric in ("loads", "cross", "z"):
        assert result[metric] == single[metric]


@pytest.mark.parametrize(("angle", "expected"), [(pi / 2, (-2, -2)), (-pi / 2, (2, -6))])
def test_face_motion_rotates_signed_node_offset(angle, expected):
    node = NonlinearNode("seat", 7, 2, "frame", False)
    face_motion = stage_beam._seat_face_motion(node, np.array([2, -2, angle]), np.array([9, 4]))
    assert face_motion == pytest.approx(expected)


def test_face_side_motion_for_symmetric_and_mismatched_strokes():
    spec = StageSpec(drive="piezo", family="inclined", height=60, stack_length=30, stroke=0.02)
    layout = build(spec, Pattern("inclined", 30, 0.45, stack_angle=45))
    inputs = {
        "rail": layout.rail,
        "actuators": layout.actuators,
        "stroke": spec.stroke,
        "stack_k": spec.stack_k,
        "stiffness": False,
    }
    nominal = stage_beam.evaluate(layout.model, **inputs)
    mismatch = stage_beam.evaluate(layout.model, **inputs, mismatch_pct=10)
    left, right = nominal["stacks"]
    assert left["face_side_um"] > 0
    assert left["face_side_um"] == pytest.approx(-right["face_side_um"])
    assert left["face_side_um"] != pytest.approx(left["side_um"])
    assert mismatch["stacks"][0]["face_side_um"] < left["face_side_um"]
    assert mismatch["stacks"][1]["face_side_um"] < right["face_side_um"]


def test_failing_pair_stroke_stops_with_bounded_work(stage_pair, monkeypatch):
    model, rail, stacks = stage_pair
    attempts = []

    def fail(model, *, loads, **kwargs):
        attempts.append(loads[stacks[0].drive][0])
        raise LinearSolveError("invalid trial load")

    monkeypatch.setattr(stage_beam, "solve_corotational", fail)
    with pytest.raises(ValueError, match="could not match the two actuator strokes"):
        stage_beam.evaluate(model, rail=rail, actuators=stacks, stroke=0.02, nonlinear=True)
    assert len(attempts) == 12
    assert attempts[1] == pytest.approx(attempts[0] / 2)
