"""Linear internal actuation of two clamped leaves (#25)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.paired_actuator import paired_response


@pytest.fixture
def pair():
    path = Path(__file__).resolve().parents[3] / "examples/paired-actuator.json"
    return composition_from_dict(json.loads(path.read_text()))


@pytest.mark.parametrize("stroke", [0.1, -0.1])
def test_equal_leaves_share_relative_stroke(pair, stroke):
    result = paired_response(pair, stroke_mm=stroke)
    k = 3 * 200_000 * (3 * 0.8**3 / 12) / 30**3
    low, high = result["inputs"]
    assert low["force_n"] == pytest.approx(-k * stroke / 2)
    assert low["force_n"] + high["force_n"] == 0
    assert high["travel_mm"] - low["travel_mm"] == pytest.approx(stroke)
    assert result["output_mm"] == pytest.approx(stroke / 2)
    assert result["signed_displacement_gain"] == pytest.approx(0.5)
    assert lower_composition_to_model(pair).input_anchor_id == "high"
    reverse = replace(pair, anchors=pair.anchors[::-1])
    assert lower_composition_to_model(reverse).input_anchor_id == "low"
    assert paired_response(reverse, stroke_mm=stroke) == result


@pytest.mark.parametrize("free_stroke", [0.1, -0.1])
def test_actuator_free_stroke_and_stiffness_load_equal_leaves(pair, free_stroke):
    actuator_k = 10.0
    result = paired_response(pair, free_stroke_mm=free_stroke, actuator_stiffness_n_mm=actuator_k)
    leaf_k = 3 * 200_000 * (3 * 0.8**3 / 12) / 30**3
    # Two equal leaves act in series for relative motion; that spring is
    # then in series with the actuator.
    pair_k = leaf_k / 2
    force = free_stroke / (1 / actuator_k + 1 / pair_k)
    loaded_stroke = 2 * force / leaf_k
    assert result["free_stroke_mm"] == free_stroke
    assert result["actuator_stiffness_n_mm"] == actuator_k
    assert result["relative_stroke_mm"] == pytest.approx(loaded_stroke)
    assert result["signed_displacement_gain"] == pytest.approx(0.5)
    assert result["signed_free_stroke_gain"] == pytest.approx(result["output_mm"] / free_stroke)
    low, high = result["inputs"]
    assert low["force_n"] == pytest.approx(-force)
    assert high["force_n"] == pytest.approx(force)
    assert high["force_n"] == pytest.approx(
        actuator_k * (free_stroke - result["relative_stroke_mm"])
    )
    assert result["output_mm"] == pytest.approx(loaded_stroke / 2)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"free_stroke_mm": 0.1},
        {"stroke_mm": 0.1, "actuator_stiffness_n_mm": 10},
        {"free_stroke_mm": -20, "actuator_stiffness_n_mm": 10},
        {"free_stroke_mm": 0, "actuator_stiffness_n_mm": 10},
        {"free_stroke_mm": float("nan"), "actuator_stiffness_n_mm": 10},
        {"free_stroke_mm": True, "actuator_stiffness_n_mm": 10},
        {"free_stroke_mm": 0.1, "actuator_stiffness_n_mm": 0},
        {"free_stroke_mm": 0.1, "actuator_stiffness_n_mm": float("inf")},
        {"free_stroke_mm": 0.1, "actuator_stiffness_n_mm": True},
        {"stroke_mm": 0.1, "free_stroke_mm": 0.1, "actuator_stiffness_n_mm": 10},
    ],
)
def test_invalid_free_stroke_actuator_inputs(pair, kwargs):
    with pytest.raises(ValueError):
        paired_response(pair, **kwargs)


def test_unequal_leaves_share_force_instead_of_travel(pair):
    # Doubling the upper width multiplies stiffness by eight.
    upper = pair.modules[-1]
    stiff = replace(upper, parameters={**upper.parameters, "thickness_mm": 1.6})
    comp = replace(pair, modules=(*pair.modules[:-1], stiff))
    result = paired_response(comp, stroke_mm=0.09)
    low, high = result["inputs"]
    assert low["travel_mm"] == pytest.approx(-0.08)
    assert high["travel_mm"] == pytest.approx(0.01)
    assert result["signed_displacement_gain"] == pytest.approx(1 / 9)


@pytest.mark.parametrize("key", ["thickness_mm", "out_of_plane_thickness_mm"])
@pytest.mark.parametrize("value", [-1.6, 0, float("nan")])
def test_rejects_invalid_section_thickness(pair, key, value):
    upper = pair.modules[-1]
    invalid = replace(upper, parameters={**upper.parameters, key: value})
    comp = replace(pair, modules=(*pair.modules[:-1], invalid))
    with pytest.raises(ValueError, match=key):
        paired_response(comp, stroke_mm=0.09)


@pytest.mark.parametrize("key", ["thickness_mm", "out_of_plane_thickness_mm"])
@pytest.mark.parametrize("value", ["0.8", "3"])
def test_accepts_numeric_string_section_thickness(pair, key, value):
    upper = pair.modules[-1]
    quoted = replace(upper, parameters={**upper.parameters, key: value})
    comp = replace(pair, modules=(*pair.modules[:-1], quoted))
    result = paired_response(comp, stroke_mm=0.09)
    numeric = replace(upper, parameters={**upper.parameters, key: float(value)})
    reference = replace(pair, modules=(*pair.modules[:-1], numeric))
    assert result == paired_response(reference, stroke_mm=0.09)


@pytest.mark.parametrize("key", ["thickness_mm", "out_of_plane_thickness_mm"])
@pytest.mark.parametrize("value", [True, "not-a-number", "NaN", "inf", "0", "-0.8"])
def test_rejects_invalid_numeric_string_or_boolean_section_thickness(pair, key, value):
    upper = pair.modules[-1]
    invalid = replace(upper, parameters={**upper.parameters, key: value})
    comp = replace(pair, modules=(*pair.modules[:-1], invalid))
    with pytest.raises(ValueError, match=key):
        paired_response(comp, stroke_mm=0.09)


def test_rotated_pair_signed_output(pair):
    # Rotate clockwise and read the lower-coordinate tip instead.
    modules = tuple(
        replace(m, x_mm=m.y_mm, y_mm=50 - m.x_mm, rotation_deg=m.rotation_deg - 90)
        for m in pair.modules
    )
    anchors = tuple(
        replace(
            a,
            x_mm=10 if a.role == "output" else a.y_mm,
            y_mm=50 - a.x_mm,
            force_axis="x",
            motion_axis="x",
        )
        for a in pair.anchors
    )
    report = paired_response(replace(pair, modules=modules, anchors=anchors), stroke_mm=0.1)
    assert report["drive_axis"] == report["output_axis"] == "x"
    assert report["signed_displacement_gain"] == pytest.approx(-0.5)


@pytest.mark.parametrize("stroke", [0, -20, -21, float("nan"), float("inf"), True])
def test_invalid_stroke(pair, stroke):
    with pytest.raises(ValueError):
        paired_response(pair, stroke_mm=stroke)


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"force_axis": "x"}, "same X or Y"),
        ({"x_mm": 39}, "Snap"),
        ({"y_mm": 30}, "distinct"),
        ({"id": "high"}, "unique"),
    ],
)
def test_invalid_ports(pair, change, reason):
    anchors = tuple(replace(a, **change) if a.id == "low" else a for a in pair.anchors)
    with pytest.raises(ValueError, match=reason):
        paired_response(replace(pair, anchors=anchors), stroke_mm=0.1)


def test_ground_constraints(pair):
    free = tuple(a for a in pair.anchors if a.role != "mount")
    with pytest.raises(ValueError, match="rigid-body"):
        paired_response(replace(pair, anchors=free), stroke_mm=0.1)
    clamp = replace(pair.anchors[0], id="blocked", x_mm=40)
    with pytest.raises(ValueError, match="must be free"):
        paired_response(replace(pair, anchors=(*pair.anchors, clamp)), stroke_mm=0.1)


def test_off_axis_pair_would_also_apply_a_couple(pair):
    # Both tips snap to real ports and share a Y axis, but their X positions differ.
    upper = pair.modules[-1]
    short = replace(upper, parameters={**upper.parameters, "length_mm": 25})
    anchors = tuple(replace(a, x_mm=35) if a.id in ("high", "tip") else a for a in pair.anchors)
    comp = replace(pair, modules=(*pair.modules[:-1], short), anchors=anchors)
    with pytest.raises(ValueError, match="collinear"):
        paired_response(comp, stroke_mm=0.1)


@pytest.mark.parametrize("force", [0.1, -0.1])
def test_force_command_has_equal_opposite_loads_and_analytical_travel(pair, force):
    leaf_stiffness = 3 * 200_000 * (3 * 0.8**3 / 12) / 30**3
    pair_stiffness = leaf_stiffness / 2

    result = paired_response(pair, force_n=force)

    low, high = result["inputs"]
    assert low["force_n"] == pytest.approx(-force)
    assert high["force_n"] == pytest.approx(force)
    assert low["force_n"] + high["force_n"] == pytest.approx(0.0)
    assert result["relative_stroke_mm"] == pytest.approx(force / pair_stiffness)
    assert high["travel_mm"] - low["travel_mm"] == pytest.approx(force / pair_stiffness)


def test_force_command_round_trips_asymmetric_pair_stroke(pair):
    upper = pair.modules[-1]
    stiff = replace(upper, parameters={**upper.parameters, "thickness_mm": 1.6})
    comp = replace(pair, modules=(*pair.modules[:-1], stiff))
    stroke_result = paired_response(comp, stroke_mm=0.09)
    force_result = paired_response(comp, force_n=stroke_result["inputs"][1]["force_n"])

    assert force_result["relative_stroke_mm"] == pytest.approx(0.09)
    assert [item["travel_mm"] for item in force_result["inputs"]] == pytest.approx([-0.08, 0.01])
    round_trip = paired_response(comp, stroke_mm=force_result["relative_stroke_mm"])
    assert round_trip["output_mm"] == pytest.approx(force_result["output_mm"])
    assert [item["force_n"] for item in round_trip["inputs"]] == pytest.approx(
        [item["force_n"] for item in force_result["inputs"]]
    )
    assert [item["travel_mm"] for item in round_trip["inputs"]] == pytest.approx(
        [item["travel_mm"] for item in force_result["inputs"]]
    )


@pytest.mark.parametrize("force", [0, -0.0, float("nan"), float("inf"), -float("inf"), True])
def test_invalid_force_command(pair, force):
    with pytest.raises(ValueError):
        paired_response(pair, force_n=force)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"force_n": 0.1, "stroke_mm": 0.1},
        {"force_n": 0.1, "free_stroke_mm": 0.1},
        {"force_n": 0.1, "actuator_stiffness_n_mm": 10.0},
    ],
)
def test_force_command_rejects_conflicting_stroke_or_stiffness(pair, kwargs):
    with pytest.raises(ValueError):
        paired_response(pair, **kwargs)


def test_force_command_rejects_compression_beyond_initial_gap(pair):
    with pytest.raises(ValueError, match="gap"):
        paired_response(pair, force_n=-30)
