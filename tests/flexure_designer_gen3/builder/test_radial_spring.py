"""Static checks for a rigid hub and identical radial legs (#30)."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.radial_spring import radial_response

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/radial-spring.json"
SPEC = json.loads(EXAMPLE.read_text())


def test_centered_load_uses_guided_bending_and_shear_in_series():
    spec = {k: v for k, v in SPEC.items() if k not in ("x_mm", "y_mm")}
    result = radial_response(**spec)
    # Each leg carries 0.25 N, I = 2.25 mm^4 and effective shear area = 2.5 mm^2.
    bending = 0.25 * 30**3 / (12 * 70000 * 2.25)
    shear = 0.25 * 30 / (2.5 * (70000 / 2.66))
    assert result["center_z_mm"] == pytest.approx(bending + shear)
    assert result["center_shear_fraction"] == pytest.approx(shear / (bending + shear))
    assert result["load_z_mm"] == result["center_z_mm"]
    assert result["rx_rad"] == result["ry_rad"] == 0


def test_offset_rotation_and_load_reversal():
    result = radial_response(**SPEC)
    json.dumps(result, allow_nan=False)
    assert result["load_z_mm"] > result["center_z_mm"] > 0
    assert result["rx_rad"] < 0 and result["ry_rad"] < 0
    rotated = radial_response(**{**SPEC, "x_mm": 2, "y_mm": 3})
    assert rotated["load_z_mm"] == pytest.approx(result["load_z_mm"])
    assert rotated["rx_rad"] == pytest.approx(-result["ry_rad"])
    assert rotated["ry_rad"] == pytest.approx(result["rx_rad"])
    for factor in (-1, 0, 2):
        change = radial_response(**{**SPEC, "force_n": factor})
        for key in ("center_z_mm", "load_z_mm", "rx_rad", "ry_rad"):
            assert change[key] == pytest.approx(factor * result[key])


def test_twice_as_many_legs_halves_deflection():
    four = radial_response(**SPEC)
    eight = radial_response(**{**SPEC, "legs": 8})
    for key in ("center_z_mm", "load_z_mm", "rx_rad", "ry_rad"):
        assert eight[key] == pytest.approx(four[key] / 2)


@pytest.mark.parametrize(
    "change",
    [
        {"legs": 2},
        {"legs": 3.5},
        {"legs": True},
        {"legs": 80},
        {"length_mm": 0},
        {"depth_mm": -1},
        {"width_mm": 21},
        {"hub_radius_mm": 0},
        {"nu": 0.5},
        {"nu": -1},
        {"E_mpa": 0},
        {"force_n": float("inf")},
        {"force_n": True},
        {"x_mm": float("nan")},
        {"x_mm": 8, "y_mm": 8},
    ],
)
def test_bad_inputs_or_geometry(change):
    with pytest.raises(ValueError):
        radial_response(**{**SPEC, **change})


def test_load_on_attachment_circle_roundoff():
    case = {**SPEC, "hub_radius_mm": 3.3, "x_mm": 1.98, "y_mm": 2.64}
    assert radial_response(**case)["load_z_mm"] > 0
    with pytest.raises(ValueError, match="attachment circle"):
        radial_response(**{**case, "x_mm": 1.980000001})


@pytest.mark.parametrize("index", [-1, 4, 1.5, True])
def test_clamp_index_validation(index):
    with pytest.raises(ValueError, match="clamp_index"):
        radial_response(**SPEC, clamp_index=index)


@pytest.mark.parametrize("force", [-2, 0, 1])
def test_clamp_reactions_balance_external_load(force):
    spec = {**SPEC, "force_n": force}
    assert "clamp_reaction" not in radial_response(**spec)
    fz, mx, my = force, spec["y_mm"] * force, -spec["x_mm"] * force
    for i in range(spec["legs"]):
        r = radial_response(**spec, clamp_index=i)["clamp_reaction"]
        assert r["index"] == i
        fz += r["fz_n"]
        mx += r["mx_nmm"] + r["y_mm"] * r["fz_n"]
        my += r["my_nmm"] - r["x_mm"] * r["fz_n"]
    assert (fz, mx, my) == pytest.approx((0, 0, 0), abs=1e-12)
