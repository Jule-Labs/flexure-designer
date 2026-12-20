import json
from pathlib import Path

from flexure_designer_gen3.builder.studio import Brief
from flexure_designer_gen3.builder.width_screen import screen


def _brief():
    path = Path(__file__).resolve().parents[3] / "examples" / "guide-6061-laser.flexure.json"
    return Brief.model_validate(json.loads(path.read_text())["spec"])


def _case():
    return {
        "force_n": 1.14,
        "signed_input_output_ratio": 1.0,
        "peak_stress_mpa": 68.0,
        "solve_error": None,
        "gate_error": None,
        "motion_clearance": True,
        "slot_clearance": True,
        "geometry_passed": True,
        "process_limits_passed": True,
    }


def test_supported_case_passes():
    assert screen(_case(), _brief()) == {"status": "pass", "reasons": []}


def test_process_failure_fails_screen():
    case = _case()
    case["process_limits_passed"] = False
    assert screen(case, _brief())["status"] == "fail"


def test_missing_metric_is_unresolved():
    case = _case()
    del case["force_n"]
    assert screen(case, _brief())["status"] == "unresolved"


def test_reversed_ratio_fails():
    case = _case()
    case["signed_input_output_ratio"] = -1.0
    assert screen(case, _brief())["status"] == "fail"


def test_geometry_error_remains_unresolved_without_top_level_gate_error():
    case = _case()
    case["geometry_passed"] = False
    case["failures"] = [{"severity": "error", "check_id": "crossing"}]
    assert screen(case, _brief())["status"] == "unresolved"
