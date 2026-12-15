import json
from dataclasses import replace
from math import cos, radians, sin

import numpy as np
import pytest

from flexure_designer_gen3.builder import stage_fea
from flexure_designer_gen3.builder.stage_layout import STEEL, Pattern, StageSpec, build


@pytest.fixture(scope="module")
def pair_inputs():
    spec = StageSpec(drive="piezo", family="inclined", height=60, stack_length=30, stroke=0.02)
    layout = build(spec, Pattern("inclined", 30, 0.45, stack_angle=45))
    return {
        "polygon": layout.polygon,
        "width": spec.width,
        "height": spec.height,
        "depth": spec.depth,
        "stroke": spec.stroke,
        "young": STEEL.E_mpa,
        "min_web": layout.web,
        "drive_axis": layout.drive_axis,
        "actuators": tuple(
            replace(
                stack, drive=layout.position(stack.drive), reaction=layout.position(stack.reaction)
            )
            for stack in layout.actuators
        ),
        "stack_k": spec.stack_k,
    }


@pytest.fixture(scope="module")
def nominal(pair_inputs):
    return stage_fea.analyze(**pair_inputs)


def test_oblique_stack_coupling_and_mismatch(pair_inputs, nominal) -> None:
    mismatch = stage_fea.analyze(**pair_inputs, mismatch_pct=10)
    for result, stroke_scale in ((nominal, 1), (mismatch, 0.9)):
        compliance = np.asarray(result["stack_compliance"])
        assert compliance == pytest.approx(compliance.T)
        assert compliance[0, 1] > 0.9 * compliance[0, 0]
        assert result["converged"]
        assert result["ratio"] == pytest.approx(cos(radians(45)), rel=0.01)
        achieved = np.array([stack["input_mm"] for stack in result["stacks"]])
        forces = np.array([stack["force"] for stack in result["stacks"]])
        assert achieved == pytest.approx(compliance @ forces)
        assert achieved + forces / pair_inputs["stack_k"] == pytest.approx(
            pair_inputs["stroke"] * np.array([1, stroke_scale])
        )
        assert result["input_mm"] == pytest.approx(achieved.mean())
        assert result["ratio"] == pytest.approx(achieved.mean() / result["travel"])
        assert result["force"] == max(forces, key=abs)
        assert result["seat_skew"] == max(stack["seat_skew"] for stack in result["stacks"])
        assert len(result["convergence"]["stack_changes"]) == 2
        json.dumps(result, allow_nan=False)

    left, right = nominal["stacks"]
    assert left["force"] == pytest.approx(right["force"], rel=0.01)
    assert left["side_um"] > 0
    assert left["side_um"] == pytest.approx(-right["side_um"], rel=0.01)
    assert left["face_side_um"] > 0
    assert left["face_side_um"] == pytest.approx(-right["face_side_um"], rel=0.01)
    assert left["face_side_um"] != pytest.approx(left["side_um"])
    assert abs(nominal["tilt"]) < 0.1
    assert mismatch["stacks"][0]["force"] > nominal["force"]
    assert mismatch["stacks"][1]["force"] < 0
    assert mismatch["stacks"][1]["input_mm"] < left["input_mm"]
    assert mismatch["stacks"][0]["face_side_um"] < left["face_side_um"]
    assert mismatch["stacks"][1]["face_side_um"] < right["face_side_um"]
    assert mismatch["travel"] < nominal["travel"]
    assert abs(mismatch["tilt"]) > 20
    assert mismatch["seat_skew"] > 100 * nominal["seat_skew"]


def test_individual_force_can_reject_mesh_agreement(monkeypatch, pair_inputs, nominal) -> None:
    def solve_level(_polygon, spec, *_args):
        if spec.elements_across == 7:
            return nominal
        left, right = nominal["stacks"]
        return {
            **nominal,
            "mesh": {**nominal["mesh"], "triangles": nominal["mesh"]["triangles"] - 1},
            "stacks": [left, {**right, "force": right["force"] * 0.5}],
        }

    monkeypatch.setattr(stage_fea, "_solve_level", solve_level)
    result = stage_fea.analyze(**pair_inputs)
    changes = result["convergence"]
    assert not result["converged"]
    assert changes["relative_changes"]["force"] == 0
    assert changes["stack_changes"][1]["relative_changes"]["force"] == pytest.approx(0.5)


@pytest.mark.parametrize(("fine_side", "tolerance"), [(12, 0.6), (0.0008, 0.001)])
def test_face_slip_can_reject_mesh_agreement(
    monkeypatch, pair_inputs, nominal, fine_side, tolerance
) -> None:
    def solve_level(_polygon, spec, *_args):
        fine = spec.elements_across == 7
        left, right = nominal["stacks"]
        return {
            **nominal,
            "mesh": {**nominal["mesh"], "triangles": nominal["mesh"]["triangles"] - int(not fine)},
            "stacks": [left, {**right, "face_side_um": fine_side if fine else -fine_side}],
        }

    monkeypatch.setattr(stage_fea, "_solve_level", solve_level)
    result = stage_fea.analyze(**pair_inputs)
    assert not result["converged"]
    change = result["convergence"]["stack_changes"][1]
    assert change["side_change_um"] == 0
    assert change["face_side_change_um"] == pytest.approx(2 * fine_side)
    assert change["face_side_tolerance_um"] == pytest.approx(tolerance)


def test_quadratic_readout_on_oblique_seat_edges() -> None:
    flat = np.array(
        [
            [0, 0],
            [6, 0],
            [0, -1],
            [3, 0],
            [3, -0.5],
            [0, -0.5],
            [0, 5],
            [6, 5],
            [0, 6],
            [3, 5],
            [3, 5.5],
            [0, 5.5],
        ]
    )
    angle = radians(37)
    rotation = np.array([[cos(angle), -sin(angle)], [sin(angle), cos(angle)]])
    corners = np.array([[1, 0], [1, 5], [5, 5], [5, 0]])
    origin = np.array([4.3, 7.9])
    points = flat @ rotation.T + origin
    corners = corners @ rotation.T + origin
    axial = flat[:, 0] * 0.002
    axial[6:] += flat[6:, 0] ** 2 * 1e-4
    lateral = flat[:, 1] * 0.003
    lateral[6:] += flat[6:, 0] ** 2 * 4e-4
    displacement = np.column_stack((lateral, axial)) @ rotation.T
    connectivity = np.arange(12).reshape(2, 6)
    skew = stage_fea._seat_skew_at_corners(
        points, connectivity, corners, rotation[:, 1], displacement
    )
    assert skew == pytest.approx(2.4)
    face_motion = stage_fea._seat_face_relative_motion(
        points, connectivity, corners, displacement, (0.5,)
    )
    assert 1e3 * (face_motion[0] @ -rotation[:, 0]) == pytest.approx(-18.6)


@pytest.mark.parametrize("refine,disagree", [(False, True), (True, False), (True, True)])
def test_extra_mesh_only_on_disagreement(pair_inputs, nominal, monkeypatch, refine, disagree):
    coarse = nominal["convergence"]["coarse"]
    fine = {k: v for k, v in nominal.items() if k not in ("convergence", "converged")}
    first = {**coarse, "force": 2 * fine["force"]} if disagree else coarse
    third = {**fine, "mesh": {**fine["mesh"], "triangles": fine["mesh"]["triangles"] + 1}}
    levels = [first, fine, third]
    monkeypatch.setattr(stage_fea, "_solve_level", lambda *args: levels.pop(0))
    result = stage_fea.analyze(**pair_inputs, refine_on_disagreement=refine)
    assert result["converged"] == (refine or not disagree)
    assert len(levels) == (0 if refine and disagree else 1)
    report = result["convergence"]
    if refine and disagree:
        assert report["initial_comparison"]["coarse"] == first
        assert report["coarse"] == fine
    else:
        assert "initial_comparison" not in report
