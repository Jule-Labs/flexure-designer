import json

import numpy as np
import pytest
from shapely import union_all
from shapely.geometry import box

from flexure_designer_gen3.builder import stage_fea


def test_straight_guide_cross_check() -> None:
    width, height = 18, 12
    thickness = 0.18
    plate = union_all(
        [
            box(0, 0, width, 1.5),
            box(0, 1.5, 2, 9),
            box(16, 1.5, width, 9),
            box(0, 10.5, width, height),
            box(8.5, 4, 9.5, 10.5),
            *(
                box(left, y, right, y + thickness)
                for left, right in ((2, 8.5), (9.5, 16))
                for y in (5, 7.5)
            ),
        ]
    )
    result = stage_fea.analyze(
        plate,
        width=width,
        height=height,
        depth=3,
        drive=(9, 9.5),
        reaction=(9, 0.8),
        stroke=0.001,
        young=200_000,
        min_web=thickness,
    )

    assert result["converged"]
    assert result["ratio"] == pytest.approx(1, rel=0.01)
    assert result["force"] == pytest.approx(0.048, rel=0.1)
    assert result["force"] * result["compliance"] == pytest.approx(0.001)
    assert result["cross"] > 10
    assert result["drift"] < 0.1
    assert abs(result["tilt"]) < 0.1
    assert result["bow"] < 0.001
    assert [sample["x"] for sample in result["samples"]] == pytest.approx(
        np.linspace(0, width, 9),
    )
    assert [sample["dy"] for sample in result["samples"]] == pytest.approx(
        [0.001] * 9,
        rel=0.001,
    )
    assert result["mesh"]["triangles"] > result["convergence"]["coarse"]["mesh"]["triangles"]
    left, center, right = result["loads"]
    assert [load["x"] for load in result["loads"]] == pytest.approx([2.25, 9.0, 15.75])
    assert left["mean_um"] == pytest.approx(right["mean_um"], rel=0.01)
    assert center["mean_um"] > 0
    assert left["tilt"] < 0 < right["tilt"]
    assert left["tilt"] == pytest.approx(-right["tilt"], rel=0.01)
    assert left["spread_um"] > center["spread_um"]
    assert right["spread_um"] > center["spread_um"]
    for load in result["loads"]:
        profile = load["profile_um"]
        assert len(profile) == 9
        assert np.mean(profile) == pytest.approx(load["mean_um"])
        assert np.ptp(profile) == pytest.approx(load["spread_um"])
    coarse_loads = result["convergence"]["coarse"]["loads"]
    changes = result["convergence"]["load_spread_changes"]
    assert [change["x"] for change in changes] == [load["x"] for load in result["loads"]]
    for lo, hi, change in zip(coarse_loads, result["loads"], changes, strict=True):
        assert change["change_um"] == pytest.approx(abs(hi["spread_um"] - lo["spread_um"]))
        assert change["change_um"] <= change["tolerance_um"]
    json.dumps(result, allow_nan=False)


def test_one_unconverged_face_load_rejects_mesh_agreement(monkeypatch) -> None:
    def solve_level(_polygon, spec, _anchors, _drive, _reaction, positions, *_args):
        fine = spec.elements_across == 7
        return {
            "ratio": 1.0,
            "force": 1.0,
            "cross": 1.0,
            "travel": 0.1,
            "compliance": 0.1,
            "response_xx": 0.1,
            "response_yy": 0.1,
            "samples": [{"dx": 0.0, "dy": 0.1} for _ in positions],
            "mesh": {"triangles": 800 if fine else 400, "boundary_split": True},
            "loads": [
                {"x": float(positions[1]), "spread_um": 0.8 if fine else 1.0},
                {"x": float(positions[4]), "spread_um": 0.04},
                {"x": float(positions[7]), "spread_um": 0.8},
            ],
        }

    monkeypatch.setattr(stage_fea, "_solve_level", solve_level)
    result = stage_fea.analyze(
        box(0, 0, 10, 8),
        width=10,
        height=8,
        depth=3,
        drive=(5, 4),
        reaction=None,
        stroke=0.1,
        young=200_000,
        min_web=0.5,
    )
    assert not result["converged"]
    assert result["convergence"]["load_spread_changes"][0]["change_um"] == pytest.approx(0.2)


def test_requires_continuous_top_edge() -> None:
    plate = box(0, 0, 10, 8).difference(box(4, 6, 6, 9))
    with pytest.raises(ValueError, match="full top edge"):
        stage_fea.analyze(
            plate,
            width=10,
            height=8,
            depth=3,
            drive=(5, 4),
            reaction=None,
            stroke=0.001,
            young=200_000,
            min_web=0.5,
        )
