from dataclasses import replace

import pytest
from shapely import box

from flexure_designer_gen3.builder import stage_beam, stage_fea
from flexure_designer_gen3.builder.stage_layout import STEEL, Pattern, Stack, StageSpec, build
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)


def test_beam_couple_against_axial_spring_stiffness():
    rail = tuple(f"rail{i}" for i in range(9))
    bases = tuple(f"base{i}" for i in range(9))
    # Independent vertical columns isolate axial compliance at the two loaded nodes.
    nodes = tuple(
        NonlinearNode(name, 5 * i, y, "frame", fixed)
        for names, y, fixed in ((rail, 10, False), (bases, 0, True))
        for i, name in enumerate(names)
    )
    columns = tuple(
        CorotationalBeamElement(f"column{i}", base, top, 200_000, 2, 1, 10, "blade", 1)
        for i, (base, top) in enumerate(zip(bases, rail, strict=True))
    )
    model = NonlinearModel(nodes, columns, rail[4], rail[4], (), (), "parametric", ())
    stack_k = 10_000
    column_k = 40_000  # EA/L in N/mm.
    base = {"rail": rail, "stroke": 0.02, "stack_k": stack_k}
    external = stage_beam.evaluate(model, **base, drive=rail[1])
    internal = stage_beam.evaluate(model, **base, drive=rail[1], reaction=bases[1])

    stacks = tuple(
        Stack(
            drive=rail[i],
            reaction=bases[i],
            axis=(0, 1),
            corners=((5 * i - 1, 0), (5 * i - 1, 10), (5 * i + 1, 10), (5 * i + 1, 0)),
        )
        for i in (1, 7)
    )
    paired = stage_beam.evaluate(model, **base, actuators=stacks, mismatch_pct=5)
    spacing_mm = 30
    for result, left_k, right_k in (
        (external, column_k, column_k),
        (internal, column_k + stack_k, column_k),
        (paired, column_k + stack_k, column_k + stack_k),
    ):
        angle = (1 / left_k + 1 / right_k) / spacing_mm
        assert result["rotation"] == pytest.approx((spacing_mm / 1000) / angle)
        assert result["loads"] == external["loads"]
    assert stage_beam.evaluate(model, **base, drive=rail[1], stiffness=False)["rotation"] is None


def test_single_plate_spring_changes_only_rotation():
    inputs = {
        "width": 10,
        "height": 8,
        "depth": 3,
        "drive": (2, 6),
        "reaction": (2, 0.8),
        "stroke": 0.001,
        "young": 200_000,
        "min_web": 0.5,
    }
    plate = box(0, 0, inputs["width"], inputs["height"])
    bare = stage_fea.analyze(plate, **inputs)
    held = stage_fea.analyze(plate, **inputs, single_stack_k=400_000)
    assert held["rotation"] > bare["rotation"] > 0
    for metric in ("ratio", "travel", "force", "loads"):
        assert held[metric] == bare[metric]


def test_paired_plate_matches_published_inward_rotation(monkeypatch):
    spec = StageSpec(
        family="inclined",
        pair_path="crank",
        pair_seats="guided",
        height=60,
        stack_length=30,
        stroke=0.02,
        drive="piezo",
        ratio=0.5,
        max_force=100,
        max_spread=25,
        max_stack_side=2,
        max_seat_skew=1,
    )
    pattern = Pattern(
        "crank",
        30,
        0.65,
        2,
        split=8,
        reach=4,
        hinge=0.25,
        link=0.25,
        coupler=0.22,
        stack_angle=67,
        output_arm=16.871,
        output_web=0.24,
        seat_span=7,
    )
    layout = build(spec, pattern)
    inputs = {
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
    }
    result = stage_fea.analyze(layout.polygon, **inputs)
    assert result["converged"]
    assert result["rotation"] == pytest.approx(321, rel=0.01)
    assert result["convergence"]["relative_changes"]["rotation"] < 0.01

    # A mismatch in rotational stiffness alone can reject mesh agreement.
    fine = result
    coarse = result["convergence"]["coarse"]
    levels = [{**fine, "rotation": 1.1 * fine["rotation"], "mesh": coarse["mesh"]}, fine]
    monkeypatch.setattr(stage_fea, "_solve_level", lambda *args: levels.pop(0))
    result = stage_fea.analyze(layout.polygon, **inputs)
    assert not result["converged"]
    assert result["convergence"]["relative_changes"]["rotation"] == pytest.approx(0.1)
