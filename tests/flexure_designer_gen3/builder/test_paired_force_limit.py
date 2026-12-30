"""Per-end force limits for an internal actuator driving two cantilevers (#25)."""

import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.paired_actuator import paired_response
from flexure_designer_gen3.builder.paired_force_limit import limited_response


@pytest.fixture
def pair():
    path = Path(__file__).resolve().parents[3] / "examples/paired-actuator.json"
    return composition_from_dict(json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("sign", [1, -1])
def test_limited_unequal_leaves_follow_individual_compliances(pair, sign):
    upper = pair.modules[-1]
    stiff = replace(upper, parameters={**upper.parameters, "thickness_mm": 1.6})
    comp = replace(pair, modules=(*pair.modules[:-1], stiff))
    # Cantilever tip stiffness 3EI/L³. Doubling blade width makes the upper leaf 8× stiffer.
    k = 3 * 200_000 * (3 * 0.8**3 / 12) / 30**3
    cap = k * 0.04
    result = limited_response(comp, stroke_mm=sign * 0.09, max_force_n=cap)
    assert result["max_force_n"] == cap
    assert result["force_limited"] is True
    assert result["requested"]["inputs"][1]["force_n"] == pytest.approx(sign * 2 * cap)
    achieved = result["achieved"]
    low, high = achieved["inputs"]
    assert low["force_n"] == pytest.approx(-sign * cap)
    assert high["force_n"] == pytest.approx(sign * cap)
    assert low["travel_mm"] == pytest.approx(-sign * 0.04)
    assert high["travel_mm"] == pytest.approx(sign * 0.005)
    assert achieved["relative_stroke_mm"] == pytest.approx(sign * 0.045)
    assert achieved["output_mm"] == pytest.approx(sign * 0.005)
    assert achieved["signed_displacement_gain"] == pytest.approx(1 / 9)


@pytest.mark.parametrize("factor", [1, 2])
def test_sufficient_force_does_not_increase_requested_travel(pair, factor):
    requested = paired_response(pair, stroke_mm=-0.1)
    cap = factor * abs(requested["inputs"][1]["force_n"])
    result = limited_response(pair, stroke_mm=-0.1, max_force_n=cap)
    assert result["force_limited"] is False
    assert result["requested"] == result["achieved"] == requested


def test_zero_limit_has_no_motion_or_defined_gain(pair):
    result = limited_response(pair, stroke_mm=0.1, max_force_n=0)
    assert result["force_limited"] is True
    assert result["requested"] == paired_response(pair, stroke_mm=0.1)
    achieved = result["achieved"]
    assert achieved["relative_stroke_mm"] == achieved["output_mm"] == 0
    assert achieved["signed_displacement_gain"] is None
    for end in achieved["inputs"]:
        assert end["force_n"] == end["travel_mm"] == 0
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("cap", [-0.1, math.inf, -math.inf, math.nan, True, False])
def test_invalid_force_limit(pair, cap):
    with pytest.raises(ValueError):
        limited_response(pair, stroke_mm=0.1, max_force_n=cap)


def test_example_command(monkeypatch, capsys):
    import sys

    from flexure_designer_gen3.builder.paired_force_limit import main

    path = Path(__file__).resolve().parents[3] / "examples/paired-actuator.json"
    args = ["paired_force_limit", str(path), "--stroke-mm", "0.1", "--max-force-n", "0.1"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["required_force_n"] == pytest.approx(0.1422222222)
    assert report["achieved"]["relative_stroke_mm"] == pytest.approx(0.0703125)
    assert report["achieved"]["output_mm"] == pytest.approx(0.03515625)


def test_free_stroke_example_command(monkeypatch, capsys):
    import sys

    from flexure_designer_gen3.builder.paired_force_limit import main

    path = Path(__file__).resolve().parents[3] / "examples/paired-actuator.json"
    args = [
        "paired_force_limit",
        str(path),
        "--free-stroke-mm",
        "0.1",
        "--actuator-stiffness-n-mm",
        "2",
        "--max-force-n",
        "0.05",
    ]
    monkeypatch.setattr(sys, "argv", args)
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["required_force_n"] == pytest.approx(0.083117, abs=1e-6)
    assert report["achieved"]["free_stroke_mm"] == pytest.approx(0.06015625)
    assert report["achieved"]["relative_stroke_mm"] == pytest.approx(0.03515625)
    assert report["achieved"]["output_mm"] == pytest.approx(0.017578125)


@pytest.mark.parametrize("sign", [1, -1])
def test_free_stroke_is_reduced_proportionally_at_force_limit(pair, sign):
    result = limited_response(
        pair,
        free_stroke_mm=sign * 0.1,
        actuator_stiffness_n_mm=2,
        max_force_n=0.05,
    )
    assert result["force_limited"] is True
    assert result["required_force_n"] == pytest.approx(0.1 / (0.703125 + 1 / 2))
    achieved = result["achieved"]
    assert achieved["relative_stroke_mm"] == pytest.approx(sign * 0.703125 * 0.05)
    assert achieved["output_mm"] == pytest.approx(sign * 0.017578125)
    assert achieved["free_stroke_mm"] == pytest.approx(
        achieved["relative_stroke_mm"] + sign * 0.05 / 2
    )
    assert achieved["signed_displacement_gain"] == pytest.approx(
        result["requested"]["signed_displacement_gain"]
    )
    assert achieved["signed_free_stroke_gain"] == pytest.approx(
        result["requested"]["signed_free_stroke_gain"]
    )
    assert [end["force_n"] for end in achieved["inputs"]] == pytest.approx(
        [-sign * 0.05, sign * 0.05]
    )


def test_free_stroke_nonbinding_limit_preserves_response(pair):
    requested = paired_response(pair, free_stroke_mm=-0.1, actuator_stiffness_n_mm=2)
    result = limited_response(
        pair,
        free_stroke_mm=-0.1,
        actuator_stiffness_n_mm=2,
        max_force_n=abs(requested["inputs"][1]["force_n"]),
    )
    assert result["force_limited"] is False
    assert result["requested"] == result["achieved"] == requested


def test_zero_free_stroke_force_limit_has_no_motion_or_defined_gains(pair):
    result = limited_response(
        pair,
        free_stroke_mm=0.1,
        actuator_stiffness_n_mm=2,
        max_force_n=0,
    )
    achieved = result["achieved"]
    assert achieved["relative_stroke_mm"] == achieved["output_mm"] == 0
    assert achieved["free_stroke_mm"] == 0
    assert achieved["signed_displacement_gain"] is None
    assert achieved["signed_free_stroke_gain"] is None
    for end in achieved["inputs"]:
        assert end["force_n"] == end["travel_mm"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"stroke_mm": 0.1, "free_stroke_mm": 0.1, "actuator_stiffness_n_mm": 2},
        {"stroke_mm": 0.1, "actuator_stiffness_n_mm": 2},
        {"free_stroke_mm": 0.1},
    ],
)
def test_invalid_drive_mode_combinations(pair, kwargs):
    with pytest.raises(ValueError):
        limited_response(pair, max_force_n=0.1, **kwargs)
