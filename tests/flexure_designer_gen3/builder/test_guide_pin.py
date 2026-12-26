"""Offline gallery selection is scoped to the displayed strategy and generation."""

import json
import re
from html import unescape

from flexure_designer_gen3.builder.guide_generation import gallery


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
