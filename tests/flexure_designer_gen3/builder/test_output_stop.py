import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.output_stop import stop_sweep


def _stiffness_n_per_mm(comp):
    blade = next(m for m in comp.modules if m.module_id == "fixed_guided_blade")
    p = blade.parameters
    length = p["length_mm"]
    width = p["out_of_plane_thickness_mm"]
    thickness = p["thickness_mm"]
    # Steel modulus in N/mm^2; rectangular section bends through thickness.
    e = 200_000.0
    inertia = width * thickness**3 / 12
    return 3 * e * inertia / length**3


@pytest.mark.parametrize("direction", [-1, 1])
def test_tip_stop_load_and_release(direction):
    comp = get_example("single_blade_cantilever")
    gap = 0.05
    touch = direction * gap * _stiffness_n_per_mm(comp)
    loads = [0, touch, 2 * touch, touch, 0, -touch]
    points = stop_sweep(comp, forces_n=loads, gap_mm=gap, direction=direction)["points"]
    assert [p["force_n"] for p in points] == loads
    assert [p["state"] for p in points] == [
        "open",
        "touching",
        "loaded",
        "touching",
        "open",
        "open",
    ]
    assert points[2]["reaction_n"] == pytest.approx(-touch)
    assert points[-1]["remaining_gap_mm"] == pytest.approx(2 * gap)
    for p in points:
        assert p["input_mm"] == pytest.approx(p["output_mm"], abs=1e-10)
        assert p["remaining_gap_mm"] >= 0
        assert direction * p["reaction_n"] <= 0
        assert p["remaining_gap_mm"] * p["reaction_n"] == 0


@pytest.mark.parametrize("n_seg", [4, 24, 30])
def test_separate_midpoint_stop_changes_tip_response(n_seg):
    path = Path(__file__).resolve().parents[3] / "examples/cantilever-stop.json"
    data = json.loads(path.read_text())
    for module in data["modules"]:
        module["parameters"]["n_seg"] = n_seg
    comp = composition_from_dict(data)
    report = stop_sweep(comp, forces_n=[0.1, 0.2, 0.05], gap_mm=0.045)
    json.dumps(report, allow_nan=False)
    assert (report["input_id"], report["output_id"]) == ("tip", "midpoint")
    touch, loaded, released = report["points"]
    # For L=30, a=L/2, EI=6250, Caa=a^3/(3EI)=0.18, CLL=1.44 and
    # CaL=CLa=a^2(3L-a)/(6EI)=0.45 mm/N.
    assert touch["state"] == "touching"
    assert touch["reaction_n"] == 0
    assert touch["output_mm"] == 0.045
    assert touch["remaining_gap_mm"] == 0
    assert loaded["free_output_mm"] == pytest.approx(0.09)
    assert loaded["output_mm"] == pytest.approx(0.045)
    assert loaded["reaction_n"] == pytest.approx(-0.25)
    assert loaded["input_mm"] == pytest.approx(1.44 * 0.2 - 0.45 * 0.25)
    assert released["reaction_n"] == 0
    assert released["output_mm"] == pytest.approx(0.0225)


@pytest.mark.parametrize("direction", [-1, 1])
def test_spring_stop_midpoint_response_both_directions(direction):
    path = Path(__file__).resolve().parents[3] / "examples/cantilever-stop.json"
    comp = composition_from_dict(json.loads(path.read_text()))
    gap = 0.045
    report = stop_sweep(
        comp,
        forces_n=[0, direction * 0.1, direction * 0.2, direction * 0.1, 0],
        gap_mm=gap,
        direction=direction,
        stop_stiffness_n_mm=3.125,
    )
    assert report["stop_stiffness_n_mm"] == 3.125
    open_point, touch, loaded, release, open_again = report["points"]
    assert [p["state"] for p in report["points"]] == [
        "open",
        "touching",
        "loaded",
        "touching",
        "open",
    ]
    assert open_point["compression_mm"] == 0
    assert touch["compression_mm"] == 0
    assert release["compression_mm"] == 0
    assert open_again["compression_mm"] == 0
    assert loaded["compression_mm"] > 0
    assert [p["remaining_gap_mm"] for p in (touch, loaded, release)] == [0, 0, 0]
    assert loaded["reaction_n"] * direction < 0
    assert loaded["compression_mm"] == pytest.approx(0.0288)
    assert loaded["reaction_n"] == pytest.approx(-direction * 3.125 * loaded["compression_mm"])
    assert open_point["output_mm"] == pytest.approx(0)
    assert touch["output_mm"] == pytest.approx(direction * gap)
    assert touch["input_mm"] == pytest.approx(direction * (1.44 * 0.1))
    assert loaded["output_mm"] == pytest.approx(direction * (gap + loaded["compression_mm"]))
    assert loaded["input_mm"] == pytest.approx(direction * 1.44 * 0.2 + 0.45 * loaded["reaction_n"])
    assert release["output_mm"] == pytest.approx(direction * gap)
    assert open_again["output_mm"] == pytest.approx(0)


def test_zero_gap_is_one_sided():
    comp = get_example("single_blade_cantilever")
    points = stop_sweep(comp, forces_n=[0, 0.1, -0.1], gap_mm=0)["points"]
    assert [p["state"] for p in points] == ["touching", "loaded", "open"]
    assert points[1]["reaction_n"] == pytest.approx(-0.1)
    assert points[2]["output_mm"] < 0


@pytest.mark.parametrize(
    "options",
    [
        {"gap_mm": -1},
        {"gap_mm": float("inf")},
        {"gap_mm": True},
        {"stop_stiffness_n_mm": 0},
        {"stop_stiffness_n_mm": -1},
        {"stop_stiffness_n_mm": float("inf")},
        {"stop_stiffness_n_mm": float("nan")},
        {"stop_stiffness_n_mm": True},
        {"forces_n": []},
        {"forces_n": [0, float("nan")]},
        {"forces_n": [True]},
        {"direction": 0},
        {"direction": True},
    ],
)
def test_invalid_sweep(options):
    with pytest.raises(ValueError):
        stop_sweep(
            get_example("single_blade_cantilever"), **{"gap_mm": 1, "forces_n": [1], **options}
        )


def test_stop_cannot_supply_missing_ground():
    comp = get_example("single_blade_cantilever")
    free = replace(comp, anchors=tuple(a for a in comp.anchors if a.role != "mount"))
    with pytest.raises(ValueError, match="mount"):
        stop_sweep(free, gap_mm=0, forces_n=[1])


def test_tiny_positive_gap_remains_open_at_zero_load():
    comp = get_example("single_blade_cantilever")
    point = stop_sweep(comp, forces_n=[0], gap_mm=1e-14)["points"][0]
    assert point["state"] == "open"
    assert point["remaining_gap_mm"] == 1e-14


@pytest.mark.parametrize("extra", [[], ["--stop-stiffness-n-mm", "50"]])
def test_cli_accepts_signed_scientific_notation(extra):
    path = Path(__file__).resolve().parents[3] / "examples/cantilever-stop.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "flexure_designer_gen3.builder.output_stop",
            str(path),
            "--gap-mm",
            "0.045",
            *extra,
            "--forces-n",
            "0",
            "-1e-3",
            "0.2",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(result.stdout)
    points = report["points"]
    if extra:
        assert report["stop_stiffness_n_mm"] == 50
        assert points[-1]["reaction_n"] == pytest.approx(-0.045 / (0.18 + 1 / 50))
        assert points[-1]["compression_mm"] == pytest.approx(0.0045)
    else:
        assert "stop_stiffness_n_mm" not in report
        assert "compression_mm" not in points[-1]
    assert [point["force_n"] for point in points] == [0, -0.001, 0.2]
    assert [point["state"] for point in points] == ["open", "open", "loaded"]


@pytest.mark.parametrize("material", ["pla", "petg"])
@pytest.mark.parametrize("stop_stiffness", [None, 100.0])
def test_printed_material_stop_warnings_cover_hard_and_compliant_stops(material, stop_stiffness):
    comp = with_material(get_example("single_blade_cantilever"), material)
    report = stop_sweep(
        comp,
        forces_n=[0.0, 0.001],
        gap_mm=0.01,
        stop_stiffness_n_mm=stop_stiffness,
    )

    warnings = report["warnings"]
    text = " ".join(warnings).lower()
    assert material in text
    assert "creep" in text
    assert "stress relaxation" in text
    assert any(point["state"] in ("touching", "loaded") for point in report["points"])
    assert "contact" in text and "over time" in text


@pytest.mark.parametrize("material", ["pla", "petg"])
def test_printed_material_contact_warning_is_conditional(material):
    comp = with_material(get_example("single_blade_cantilever"), material)
    report = stop_sweep(comp, forces_n=[0.0, 0.0001], gap_mm=0.1)
    text = " ".join(report["warnings"]).lower()

    assert all(point["state"] == "open" for point in report["points"])
    assert "creep" in text and "stress relaxation" in text
    assert "remaining gap" in text
    assert "contact force" not in text
    away = stop_sweep(comp, forces_n=[0.0, -0.0001], gap_mm=0.1)
    assert "remaining gap" not in " ".join(away["warnings"])


def test_steel_stop_sweep_has_no_material_warnings_key():
    report = stop_sweep(get_example("single_blade_cantilever"), forces_n=[0.0, 0.001], gap_mm=0.01)

    assert "warnings" not in report
