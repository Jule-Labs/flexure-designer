import json

import pytest

from flexure_designer_gen3.builder.cycle_import import MAX_CSV_BYTES, MAX_CSV_ROWS, analyze_csv

MECHANICAL = """direction,displacement_mm,force_n,event
loading,0,0,
loading,1,3,switch
loading,2,2,
unloading,2,2,
unloading,1,1,release
unloading,0,0,
"""

PIEZO = """direction,voltage_v,displacement_um
loading,0,0
loading,1,3
loading,4,4
unloading,4,4
unloading,2,1
unloading,0,0
"""


def test_mechanical_work_and_explicit_events():
    result = analyze_csv(MECHANICAL)
    assert result["kind"] == "mechanical"
    assert result["loading"] == [[0, 0], [1, 3], [2, 2]]
    assert result["unloading"] == [[2, 2], [1, 1], [0, 0]]
    assert result["metrics"] == {
        "work_mj": 2,
        "gap_um": None,
        "gap_at_v": None,
        "switch_mm": 1,
        "release_mm": 1,
    }
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_mechanical_unit_conversion_and_vertical_jump_with_negative_work():
    cycle = """direction,displacement_um,force_mn
loading,0,0
loading,-1000,3000
loading,-1000,2000
loading,-2000,2000
unloading,-2000,2000
unloading,-1000,1000
unloading,0,0
"""
    result = analyze_csv(cycle)
    assert result["loading"] == [[0, 0], [-1, 3], [-1, 2], [-2, 2]]
    assert result["metrics"]["work_mj"] == pytest.approx(-1.5)
    assert result["metrics"]["switch_mm"] is None
    assert result["metrics"]["release_mm"] is None


def test_elastic_retracing_has_zero_work():
    cycle = MECHANICAL.replace("loading,1,3,switch", "loading,1,1,")
    assert analyze_csv(cycle)["metrics"]["work_mj"] == 0


@pytest.mark.parametrize("descending", [False, True])
def test_piezo_compares_branches_at_equal_voltage(descending):
    cycle = PIEZO
    if descending:
        cycle = """direction,voltage_v,displacement_mm
loading,4,0.004
loading,1,0.003
loading,0,0
unloading,0,0
unloading,2,0.001
unloading,4,0.004
"""
    result = analyze_csv(cycle)
    assert result["kind"] == "piezo"
    assert result["metrics"] == {
        "work_mj": None,
        "gap_um": 2.5,
        "gap_at_v": 1,
        "switch_mm": None,
        "release_mm": None,
    }


@pytest.mark.parametrize(
    ("cycle", "message"),
    [
        (MECHANICAL.replace("force_n", "force_kg"), "Use direction"),
        (MECHANICAL.replace("force_n", "displacement_mm"), "distinct column names"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,1,3"), "expected 4 columns"),
        (MECHANICAL.replace("loading,1,3,switch", 'loading,1,"3,switch'), "Invalid CSV"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,1,nan,switch"), "finite"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,1,inf,switch"), "finite"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,1,1e13,switch"), "magnitude"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,1,lots,switch"), "needs a number"),
        (MECHANICAL.replace("loading,1,3,switch", "up,1,3,switch"), "direction must be"),
        (MECHANICAL + "loading,0,0,\n", "loading must precede"),
        (MECHANICAL.replace("loading,1,3,switch\n", ""), "at least three samples"),
        (MECHANICAL.replace("unloading,2,2,", "unloading,2,3,"), "turnaround"),
        (MECHANICAL.replace("unloading,0,0,", "unloading,0,0.1,"), "closure"),
        (MECHANICAL.replace("unloading,0,0,", "unloading,0.1,0,"), "closure"),
        (MECHANICAL.replace("loading,1,3,switch", "loading,-1,3,switch"), "monotonic"),
        (MECHANICAL.replace("loading,0,0,", "loading,0,0,switch"), "at most one switch"),
        (MECHANICAL.replace("unloading,1,1,release", "unloading,1,1,switch"), "on loading"),
        (PIEZO.replace("loading,1,3", "loading,0,3"), "voltage must change"),
    ],
)
def test_invalid_or_incomplete_cycles(cycle, message):
    with pytest.raises(ValueError, match=message):
        analyze_csv(cycle)


def test_size_limits():
    with pytest.raises(ValueError, match="256 KiB"):
        analyze_csv(MECHANICAL + "µ" * (MAX_CSV_BYTES // 2))
    header = "direction,displacement_mm,force_n\n"
    with pytest.raises(ValueError, match="2,000 data rows"):
        analyze_csv(header + "loading,0,0\n" * (MAX_CSV_ROWS + 1))


def test_explicit_response_tolerance_reports_residuals_without_adjusting_samples():
    noisy = MECHANICAL.replace("unloading,0,0,", "unloading,0,0.02,")
    with pytest.raises(ValueError, match="closure"):
        analyze_csv(noisy, 0.01)
    result = analyze_csv(noisy, 0.02)
    assert result["unloading"][-1] == [0, 0.02]
    assert "closure mismatch 0.02 N" in result["notes"][-1]
    assert result["metrics"]["work_mj"] == pytest.approx(1.99)
    with pytest.raises(ValueError, match="closure"):
        analyze_csv(noisy.replace("unloading,0,0.02,", "unloading,0.01,0.02,"), 1)


@pytest.mark.parametrize("value", [-1, True, "1", float("nan"), float("inf"), None])
def test_response_tolerance_is_strict(value):
    with pytest.raises(ValueError, match="tolerance"):
        analyze_csv(MECHANICAL, value)
