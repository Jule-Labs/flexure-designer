"""One-piece carriage sizing must clear the actual stroke on both beam meshes."""

import io

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder.detent_modes import _spring_penalty
from flexure_designer_gen3.server import app

URL = "/api/builder/detent/plate"
GOAL = {
    "pitch_mm": 1.25,
    "pitch_tol_mm": 0.05,
    "peak_n": 20,
    "force_tol_n": 2,
    "capacity_n": 25,
    "travel_mm": 1.5,
}
client = TestClient(app)


def run(*, goal=None, **options):
    r = client.post(URL, json={"goal": {**GOAL, **(goal or {})}, **options})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def result():
    return run()


def test_plate_search_trades_width_for_stress_and_checks_both_meshes(result):
    assert result["passed"] and result["selected"] == 2
    rows = result["attempts"]
    assert [r["factor"] for r in rows] == [1, 1.3, 1.6]
    assert [r["passed"] for r in rows] == [False, False, True]
    assert [r["refined"]["stress_mpa"] for r in rows] == pytest.approx([1376, 815, 538], abs=1)
    assert rows[-1]["depth_mm"] == pytest.approx(
        result["reference"]["depth_mm"] * 1.6**3 / 2, abs=1e-6
    )
    assert result["study"]["geometry"]["depth_mm"] == rows[-1]["depth_mm"]
    for mesh in ("coarse", "refined"):
        screen = rows[-1][mesh]
        assert screen["modes"]["stable"] and screen["modes"]["min_rotation_nmm_rad"] > 800000
        assert screen["gap"]["min_gap_mm"] == pytest.approx(4.436, abs=0.005)
        assert screen["stress_mpa"] < 600
    assert len(result["study"]["states"]) == 3
    assert all(t["reachable"] for t in result["study"]["transitions"])
    assert rows[-1]["metrics"]["pitch_mm"] == pytest.approx(1.248, abs=0.001)


def test_dxf_matches_unloaded_preview_ring_for_ring(result):
    doc = ezdxf.read(io.StringIO(result["nominal_dxf"]))
    assert doc.units == ezdxf.units.MM
    assert len(result["rings"]) == 8
    for path, ring in zip(doc.modelspace(), result["rings"], strict=True):
        assert path.closed and path.dxf.layer == "CUT"
        np.testing.assert_allclose(path.get_points("xy"), ring[:-1], atol=1e-8)


def test_replay_can_fail_only_the_coarse_stress_limit(result):
    copy = run(geometry=result["reference"], factor=1.6, layout={"stress_mpa": 540})
    assert not copy["passed"] and "nominal_dxf" not in copy
    assert copy["rings"] == result["rings"]
    row = copy["attempts"][0]
    assert row["refined"]["stress_mpa"] < 540 < row["coarse"]["stress_mpa"]


def test_clearance_loss_with_valid_cut_outline():
    report = run(factor=1.6, layout={"margin_mm": 1.5})
    assert not report["passed"] and "nominal_dxf" not in report
    assert len(report["rings"]) == 8
    gap = report["attempts"][0]["refined"]["gap"]
    assert gap["min_gap_mm"] == 0 and abs(gap["at_y_mm"]) > 1.2


def test_rotation_failure_with_no_unintended_contact_suppresses_stable_states():
    report = run(
        factor=1,
        layout={"shuttle_mm": 10, "spacing_mm": 1.2, "clearance_mm": 0.2, "stress_mpa": 1500},
    )
    row = report["attempts"][0]
    assert row["refined"]["gap"]["passed"] and not row["refined"]["modes"]["stable"]
    assert "rotational" in row["reason"]
    assert "study" not in report and "nominal_dxf" not in report


def test_thin_stock_rejected_despite_low_in_plane_stress():
    report = run(
        factor=1,
        goal={"peak_n": 0.941667, "force_tol_n": 0.2},
        geometry={
            "span_mm": 110,
            "rise_mm": 2.06316,
            "blade_t_mm": 0.825264,
            "depth_mm": 1.01293,
            "spring_n_mm": 1.459431574,
            "preload_n": 5.191895078,
        },
    )
    row = report["attempts"][0]
    assert "Euler" in row["reason"]
    assert row["refined"]["stress_mpa"] < 600
    assert row["refined"]["compression_mpa"] > row["refined"]["euler_mpa"]
    assert not report["passed"] and "nominal_dxf" not in report


def test_limit_applies_to_real_sheet_instead_of_equivalent_reference():
    report = run(
        factor=1,
        goal={"peak_n": 200, "force_tol_n": 10, "capacity_n": 250},
        layout={"max_depth_mm": 30, "stress_mpa": 1500},
    )
    assert report["reference"]["depth_mm"] > 30
    assert report["passed"] and report["attempts"][0]["depth_mm"] < 17


def test_no_fitting_stock_and_invalid_input():
    report = run(layout={"max_width_mm": 50})
    assert report["selected"] is None and not report["passed"]
    assert len(report["attempts"]) == 4 and "nominal_dxf" not in report
    for key in ("stress_mpa", "opening_mm", "frame_mm", "clearance_mm"):
        assert client.post(URL, json={"goal": GOAL, "layout": {key: 0}}).status_code == 422


def test_spring_bound_covers_exact_coupled_pin_energy_curvature():
    thrust, length, arm, rate = 90.0, 12.0, 4.0, 31.0
    penalty = _spring_penalty(thrust, length, arm)

    def energy(scale, a, b):
        # Both shuttle coordinates are expressed in the local lower-shuttle frame.
        pins = []
        for x, _, theta in [a * scale, b * scale]:
            pins.append((x - arm * np.sin(theta), arm * (1 - np.cos(theta))))
        gap = np.hypot(pins[0][0] - pins[1][0], length + pins[0][1] + pins[1][1])
        return rate / 2 * (length + thrust / rate - gap) ** 2

    a = np.array([0.3, 0, 0.4])
    for b in (-a, a, np.array([-0.8, 0, 0.1])):
        h = 1e-4
        curvature = 2 * (energy(h, a, b) - energy(0, a, b)) / h**2
        bound = -(a @ penalty @ a + b @ penalty @ b)
        assert curvature >= bound - 1e-4
        if np.all(b == -a):
            assert curvature == pytest.approx(bound, abs=1e-4)


def test_stock_round_trip_fits_span_then_rechecks_an_explicit_multiplier():
    first = run(layout={"stock_mm": 7})
    assert first["passed"] and len(first["attempts"]) == 1
    row = first["attempts"][0]
    assert 1.6 < row["factor"] < 1.63 and row["depth_mm"] == 7
    replay = run(geometry=first["reference"], layout=first["layout"], factor=row["factor"])
    assert replay["study"]["metrics"] == first["study"]["metrics"]
    assert replay["rings"] == first["rings"]
    too_thick = run(layout={"stock_mm": 7, "max_depth_mm": 6})
    assert not too_thick["passed"] and "nominal_dxf" not in too_thick
