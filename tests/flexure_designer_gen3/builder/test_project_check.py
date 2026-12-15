"""Reopening an edited project must compare the realized geometry to its source."""

from copy import deepcopy

import pytest

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon

from .test_freeform_tune import DIRECT, SPEC, _linked, client

URL = "/api/builder/project-check"


def _stage(monkeypatch):
    req = _linked(stock=True)
    monkeypatch.setitem(studio_routes._stage_patterns, (SPEC, req.source.id), DIRECT)
    plate = slotted(SPEC, build(SPEC, DIRECT))
    outline = studio_routes._contour_mm(world_polygon(SPEC, plate.polygon))
    return req.model_dump() | {"contour_mm": outline}


def test_rebuild_refuses_unrelated_or_modified_contour(monkeypatch):
    data = _stage(monkeypatch)
    data["contour_mm"]["holes"][0][1][0] += 1e-6
    response = client.post(URL, json=data)
    assert response.status_code == 422 and "contour" in response.text


def test_recheck_refuses_unrelated_actuator_pockets(monkeypatch):
    data = _stage(monkeypatch)
    data["stacks_mm"] = [[[1, 2], [1, 3], [4, 3], [4, 2]]]
    response = client.post(URL, json=data)
    assert response.status_code == 422 and "actuator pockets" in response.text


@pytest.mark.parametrize("change", ["anchor", "neck", "stroke"])
def test_locked_stage_cannot_silently_change_model(monkeypatch, change):
    data = _stage(monkeypatch)
    comp = data["composition"]
    if change == "anchor":
        comp["anchors"][0]["x_mm"] += 0.1
    elif change == "neck":
        blade = next(m for m in comp["modules"] if m["instance_id"] == "stage_web_1_a")
        blade["parameters"]["thickness_mm"] += 0.005
    else:
        data["stroke"] *= 1.1
    monkeypatch.setattr(
        studio_routes, "_cached_plate", lambda *args: pytest.fail("unexpected solve")
    )
    assert client.post(URL, json=data).status_code == 422


def test_recheck_uses_source_recipe_and_current_webs(monkeypatch):
    data = _stage(monkeypatch)
    for module in data["composition"]["modules"]:
        if module["instance_id"] in {"stage_web_1_a", "stage_web_1_b"}:
            module["parameters"]["thickness_mm"] += 0.005
    data["baseline"] = data["composition"]

    def solve(spec, pattern, profile, screen):
        assert spec == SPEC and not screen
        changed = any(abs(offset) > 1e-8 for offset in pattern.web_offsets)
        return {
            "converged": not changed,
            "notes": [],
            "failed": ["travel"] if changed else [],
            "unresolved": ["motion"] if changed else [],
            "plate": {
                "travel_mm": 0.06 if changed else 0.05,
                "motion": {"gap_mm": None if changed else 0.2},
            },
        }

    monkeypatch.setattr(studio_routes, "_cached_plate", solve)
    result = client.post(URL, json=data)
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["model"] == "Slotted plate"
    assert report["before"]["travel_mm"] == 0.05 and report["before"]["gap_mm"] == 0.2
    assert report["after"]["travel_mm"] == 0.06 and report["after"]["gap_mm"] is None
    assert not report["after"]["converged"] and "unresolved motion" in report["after"]["failed"]


def test_freeform_recheck_only_reports_beam_measurements():
    original = composition_to_dict(get_example("precision_reducer"))
    current = deepcopy(original)
    part = next(m for m in current["modules"] if m["instance_id"] == "gB")
    part["parameters"]["thickness_mm"] *= 1.03
    body = {
        "composition": current,
        "baseline": original,
        "stroke": 0.1,
        "ratio": 1,
        "min_web": 0.05,
    }
    result = client.post(URL, json=body)
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["model"] == "Freeform beam"
    assert report["before"]["force"] != report["after"]["force"]
    assert "converged" not in report["after"]
    assert client.post(URL, json=body | {"stroke": -1}).status_code == 422
