import json
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest
from shapely import box

from flexure_designer_gen3.builder import stage_fea
from flexure_designer_gen3.builder.stage_layout import STEEL, Pattern, StageSpec, build


@pytest.fixture(scope="module")
def paired_plate():
    spec = StageSpec(drive="piezo", family="inclined", height=60, stack_length=30, stroke=0.02)
    layout = build(spec, Pattern("inclined", 30, 0.45, stack_angle=45))
    inputs = {
        "polygon": layout.polygon,
        "width": spec.width,
        "height": spec.height,
        "depth": spec.depth,
        "stroke": spec.stroke,
        "young": STEEL.E_mpa,
        "min_web": layout.web,
        "actuators": tuple(
            replace(
                stack, drive=layout.position(stack.drive), reaction=layout.position(stack.reaction)
            )
            for stack in layout.actuators
        ),
        "stack_k": spec.stack_k,
        "mismatch_pct": 10,
        "payload_n": 0.5,
    }
    return inputs, stage_fea.analyze(**inputs)


def test_combined_load_couples_unequal_piezo_commands(paired_plate):
    inputs, result = paired_plate
    combined = result["combined"]
    assert combined["converged"]
    extension, contraction = combined["extension"], combined["contraction"]
    command = inputs["stroke"] * np.array([1.0, 0.9])
    for sign, case in ((1, extension), (-1, contraction)):
        achieved = np.array([stack["input_mm"] for stack in case["stacks"]])
        forces = np.array([stack["force"] for stack in case["stacks"]])
        assert achieved + forces / inputs["stack_k"] == pytest.approx(sign * command)
        assert min(forces) < 0 < max(forces)
        for stack in case["stacks"]:
            # The example's reaction and drive faces are both 6 mm wide.
            assert abs(stack["seat_rotation_mrad"]) == pytest.approx(stack["seat_skew"] / 6)
            assert abs(stack["face_side_um"]) > 15
    assert (extension["travel_mm"] - contraction["travel_mm"]) / 2 == pytest.approx(
        result["travel"]
    )
    assert extension["travel_mm"] + contraction["travel_mm"] < 0
    for ext, con, drive in zip(
        extension["stacks"], contraction["stacks"], result["stacks"], strict=True
    ):
        assert (ext["force"] - con["force"]) / 2 == pytest.approx(drive["force"])
        assert ext["force"] + con["force"] > 0
    json.dumps(result, allow_nan=False)


def test_combined_mesh_agreement_uses_each_signed_seat_rotation(paired_plate, monkeypatch):
    inputs, fine = paired_plate
    coarse = deepcopy(fine["convergence"]["coarse"])
    coarse["combined"]["contraction"]["stacks"][0]["seat_rotation_mrad"] *= -1
    levels = [coarse, fine]
    monkeypatch.setattr(stage_fea, "_solve_level", lambda *args: levels.pop(0))
    result = stage_fea.analyze(**inputs)
    assert result["converged"]
    assert not result["combined"]["converged"]
    comparison = result["convergence"]["combined"]
    assert comparison["extension"]["converged"]
    assert not comparison["contraction"]["converged"]
    rotation = comparison["contraction"]["stack_changes"][0]["seat_rotation_mrad"]
    assert rotation["change"] > rotation["tolerance"]


def test_external_drive_holds_a_prescribed_stroke_under_load():
    plate = box(0, 0, 10, 8)
    drive = (5, 4)
    stroke = 0.001
    calls = []

    def read_motion(polygon, points, connectivity, displacement, offset):
        assert polygon.equals(plate)
        assert displacement.shape == offset.shape == points.shape
        weights = stage_fea._pad_weights(
            points, connectivity, stage_fea._pad_region(plate, drive, "drive")
        )
        assert weights @ displacement[:, 1] == pytest.approx(stroke)
        assert weights @ offset[:, 1] == pytest.approx(0, abs=1e-12)
        calls.append(len(connectivity))
        return {"source": "drive response"}

    inputs = {
        "width": 10,
        "height": 8,
        "depth": 3,
        "drive": drive,
        "stroke": stroke,
        "young": 200_000,
        "min_web": 0.5,
        "payload_n": 5,
        "motion_callback": read_motion,
    }
    result = stage_fea.analyze(plate, **inputs)
    ext, con = (result["combined"][direction] for direction in ("extension", "contraction"))
    assert ext["input_mm"] == pytest.approx(stroke)
    assert con["input_mm"] == pytest.approx(-stroke)
    assert ext["force"] + con["force"] > 0
    assert ext["stacks"] == con["stacks"] == []
    assert result["motion"] == {"source": "drive response"}
    assert "motion" not in result["convergence"]["coarse"]
    assert calls == [result["mesh"]["triangles"]]

    screening = stage_fea.analyze(plate, **inputs, screen_only=True)
    assert not screening["combined"]["converged"]
    assert screening["combined"]["payload_n"] == 5
    assert "motion" not in screening
    assert calls == [result["mesh"]["triangles"]]


def test_single_stack_reports_true_drive_field_and_combined_neck_stress():
    pocket = (4, 2, 6, 5)
    plate = box(0, 0, 10, 8).difference(box(*pocket))
    drive, reaction = (5, 5.5), (5, 1.5)
    stroke, spring = 0.001, 400_000
    readings = []

    def read_motion(polygon, points, connectivity, displacement, offset):
        drive_weights = stage_fea._pad_weights(
            points, connectivity, stage_fea._pad_region(polygon, drive, "drive")
        )
        reaction_weights = stage_fea._pad_weights(
            points, connectivity, stage_fea._pad_region(polygon, reaction, "reaction")
        )
        weights = drive_weights - reaction_weights
        readings.append((weights @ displacement[:, 1], weights @ offset[:, 1]))
        return {"finite_spring": True}

    result = stage_fea.analyze(
        plate,
        width=10,
        height=8,
        depth=3,
        drive=drive,
        reaction=reaction,
        stroke=stroke,
        young=200_000,
        min_web=0.5,
        pocket=pocket,
        single_stack_k=spring,
        payload_n=5,
        web_profiles=(((2, 2), (2, 5), 1.5, 1.5, 0),),
        motion_callback=read_motion,
    )
    ext, con = (result["combined"][direction] for direction in ("extension", "contraction"))
    assert all(len(case["stacks"]) == 1 for case in (ext, con))
    for sign, case in ((1, ext), (-1, con)):
        stack = case["stacks"][0]
        assert stack["input_mm"] + stack["force"] / spring == pytest.approx(sign * stroke)
        assert "face_side_um" in stack
        assert "seat_rotation_mrad" in stack
        assert case["neck_stress"] > 0
    assert ext["neck_stress"] != pytest.approx(con["neck_stress"])
    assert result["convergence"]["combined"]["extension"]["changes"]["neck_stress"]
    achieved = stroke * result["compliance"] / (result["compliance"] + 1 / spring)
    assert readings == [pytest.approx((achieved, (ext["input_mm"] + con["input_mm"]) / 2))]
