"""Linked piezo preview drives both seats and follows the current neck widths."""

import pytest

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_profile_beam import profiled_beam
from flexure_designer_gen3.builder.stage_search import _evaluate
from flexure_designer_gen3.builder.stage_stock import slotted

from .test_freeform_tune import _linked, client
from .test_stage_primitives import AUTOMATIC

URL = "/api/builder/piezo-preview"


def _request(monkeypatch, spec, pattern, stock):
    req = _linked(spec, pattern, stock=stock)
    monkeypatch.setitem(studio_routes._stage_patterns, (spec, req.source.id), pattern)
    return req.model_dump()


@pytest.mark.parametrize("stock", [False, True])
@pytest.mark.parametrize("fixed", ["left", "right", "top", "bottom"])
def test_free_stroke_pair(monkeypatch, stock, fixed):
    w, h = (130, 60) if fixed in ("top", "bottom") else (60, 130)
    spec = StageSpec(
        width=w, height=h, fixed=fixed, drive="piezo", stack_length=30, stroke=0.02, mismatch_pct=5
    )
    pattern = AUTOMATIC[0]
    data = _request(monkeypatch, spec, pattern, stock)
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    stage = build(spec, pattern)
    if stock:
        stage = profiled_beam(slotted(spec, stage), spec.depth)
    expected = _evaluate(spec, stage, nonlinear=False)
    assert result["output_displacement_mm"] == pytest.approx(expected["travel_mm"])
    assert result["gain_output_over_input"] == pytest.approx(expected["travel_mm"] / spec.stroke)
    assert len(result["stacks"]) == 2
    for target, stack in zip([0.020, 0.019], result["stacks"], strict=True):
        assert stack["extension_mm"] + stack["force_n"] / spec.stack_k == pytest.approx(target)
        assert len(stack["offsets"]) == 4 and len({tuple(d) for d in stack["offsets"]}) == 2
    assert len(result["per_module"]) == len(data["composition"]["modules"])
    assert all(part["deformed_outline_world"] for part in result["per_module"])
    if stock:
        for part in data["composition"]["modules"]:
            if part["instance_id"] in {
                "stage_web_1_a",
                "stage_web_1_b",
                "stage_web_8_a",
                "stage_web_8_b",
            }:
                part["parameters"]["thickness_mm"] += 0.005
        changed = client.post(URL, json=data)
        assert changed.status_code == 200, changed.text
        assert changed.json()["output_displacement_mm"] != result["output_displacement_mm"]


def test_single_stack_and_rejection_of_unlinked_changes(monkeypatch):
    s = StageSpec(ratio=1, drive="piezo", stroke=0.02, max_spread=10)
    data = _request(monkeypatch, s, Pattern("guide", 25, 0.45), False)
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.text
    (stack,) = response.json()["stacks"]
    assert stack["extension_mm"] < s.stroke
    assert stack["extension_mm"] + stack["force_n"] / s.stack_k == pytest.approx(s.stroke)
    data["composition"]["anchors"][0]["x_mm"] += 1
    assert client.post(URL, json=data).status_code == 422
    assert client.post(URL, json=data | {"source": None}).status_code == 422
