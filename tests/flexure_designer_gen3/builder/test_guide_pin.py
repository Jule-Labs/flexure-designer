"""Offline gallery selection is scoped to the displayed strategy and generation."""

import json
import re
from copy import deepcopy
from html import unescape

from flexure_designer_gen3.builder.guide_generation import gallery
from flexure_designer_gen3.builder.guide_pin import pin_button


def test_pin_payload_tracks_retained_survivors_and_local_ids():
    row = {
        "id": 0,
        "generation": 0,
        "family": "direct",
        "parent": None,
        "widths": {"bA": 0.6},
        "metrics": {"failed": ["stress"], "force": 1.23456, "stress": 180},
        "status": "failed",
    }
    child = dict(row, id=1, generation=1, parent=0, widths={"bA": 0.9})
    runs = [
        {"mode": "dimensions", "trials": [row, child], "survivors": [[0], [0]]},
        {"mode": "protected", "trials": [dict(row, widths={"bA": 0.8})], "survivors": [[0]]},
    ]
    report = {"seed": 1, "generations": 2, "budget_per_mode": 8, "locked": [], "runs": runs}
    before = json.dumps(report)
    html = gallery(report)
    screens = [json.loads(unescape(s)) for s in re.findall(r'data-screen="([^"]+)"', html)]
    assert [s["label"] for s in screens] == [
        "Dimensions · G0 · #0 · direct",
        "Protected · G0 · #0 · direct",
        "Dimensions · G1 · #0 · direct",
    ]
    assert [s["widths"]["bA"] for s in screens] == [0.6, 0.8, 0.6]
    assert all(s["force"] == 1.23456 and s["misses"] == "stress" for s in screens)
    assert json.dumps(report) == before


def test_pin_payload_preserves_optional_motion_metrics_without_mutating_row():
    row = {
        "id": 4,
        "generation": 2,
        "family": "compound",
        "parent": 1,
        "widths": {"bA": 0.6},
        "metrics": {
            "failed": [],
            "force": 0.0,
            "stress": 0.0,
            "error": 0.0,
            "tilt": 125.5,
            "cross": 0.0,
            "z": 0.0,
        },
        "status": "promising",
    }
    before = deepcopy(row)
    html = pin_button("protected", 2, row)
    (encoded,) = re.findall(r'data-screen="([^"]+)"', html)
    payload = json.loads(unescape(encoded))

    assert {key: payload[key] for key in ("error", "tilt", "cross", "z")} == {
        "error": 0.0,
        "tilt": 125.5,
        "cross": 0.0,
        "z": 0.0,
    }
    assert row == before


def test_pin_payload_uses_none_for_missing_optional_motion_metrics():
    row = {
        "id": 0,
        "generation": 0,
        "family": "direct",
        "parent": None,
        "widths": {"bA": 0.6},
        "metrics": {"failed": [], "force": 1.0, "stress": 20.0},
        "status": "promising",
    }
    html = pin_button("dimensions", 0, row)
    (encoded,) = re.findall(r'data-screen="([^"]+)"', html)
    payload = json.loads(unescape(encoded))

    assert {key: payload[key] for key in ("error", "tilt", "cross", "z")} == {
        "error": None,
        "tilt": None,
        "cross": None,
        "z": None,
    }


def test_pin_payload_expands_z_miss_in_place_and_keeps_unknown_codes():
    row = {
        "id": 1,
        "generation": 0,
        "family": "compound",
        "parent": None,
        "widths": {"bA": 0.6},
        "metrics": {
            "failed": ["stress", "z", "ratio", "future_check"],
            "force": 1.0,
            "stress": 20.0,
        },
        "status": "failed",
    }
    html = pin_button("structural", 0, row)
    (encoded,) = re.findall(r'data-screen="([^"]+)"', html)
    payload = json.loads(unescape(encoded))

    assert payload["misses"] == (
        "stress, z (out-of-plane stiffness ratio), "
        "ratio (input travel divided by output travel), future_check"
    )
