"""A plate can pass drive-only limits yet lose contact under a service load."""

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.stage_assessment import assess, offset_webs
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_optimize import _passing
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted
from flexure_designer_gen3.server import app

from .test_stage_optimize import SOURCE, SPEC, _fake_solve

PROFILE = StockProfile(waist_floor=0.4, radius=0.18, gap=0.58, neck_fraction=0.12, center_width=3.7)


def _report():
    plate = _fake_solve(SPEC, SOURCE, PROFILE, False)["plate"]
    plate["force"] = 16.5
    plus = {
        "force": 16,
        "seat_skew": 0.3,
        "tilt": 5,
        "bow": 0.2,
        "seat_rotation_mrad": 0.07,
        "stacks": [{"force": 16, "face_side_um": 0.25}, {"force": 14, "face_side_um": 0.35}],
        "neck_stress": 174,
    }
    minus = deepcopy(plus)
    minus["stacks"][1]["force"] = -17
    minus["force"] = -17
    combined = {"extension": plus, "contraction": minus, "converged": True}
    plate.update(
        combined=combined,
        motion={"status": "clear"},
        convergence={"coarse": {"combined": deepcopy(combined)}},
    )
    return plate


def test_preload_and_seat_tilt_use_both_directions():
    spec = SPEC.model_copy(update={"payload_n": 0.1, "max_seat_rotation": 0.1})
    plate = _report()
    failed = []
    unknown, usage = assess(spec, plate, failed)
    assert not unknown and not failed
    assert usage["preload"] == pytest.approx(0.85)
    assert plate["combined"]["contraction"]["compression_n"] == 3
    assert plate["combined"]["extension"]["compression_n"] == 34
    plate["combined"]["contraction"]["seat_rotation_mrad"] = 0.12
    spec = spec.model_copy(update={"preload": 17})
    unknown, usage = assess(spec, plate, failed)
    assert not unknown
    assert "contraction stack compression" in failed
    assert usage["contraction seat rotation"] == pytest.approx(1.2)
    assert "contraction seat rotation" in failed


@pytest.mark.parametrize("condition", ["missing", "collision", "unresolved", "mesh", "stress"])
def test_failed_or_unresolved_check_excludes_recommendation(condition):
    spec = SPEC.model_copy(update={"payload_n": 0.1})
    plate = _report()
    if condition == "missing":
        del plate["motion"]
    elif condition == "mesh":
        plate["combined"]["converged"] = False
    elif condition == "stress":
        plate["convergence"]["coarse"]["combined"]["extension"]["neck_stress"] = 800
    else:
        plate["motion"]["status"] = condition
    failed = []
    unknown, _ = assess(spec, plate, failed)
    assert bool(failed) == (condition in ("collision", "stress"))
    assert not _passing(
        {
            "eligible": True,
            "check": {
                "converged": True,
                "failed": failed,
                "unresolved": unknown,
            },
        }
    )


@pytest.mark.parametrize("bias", [-0.01, 0.01])
def test_width_error_applies_to_finished_profile_even_at_floor(bias):
    nominal = slotted(SPEC, build(SPEC, SOURCE), PROFILE)
    changed, profile = offset_webs(SPEC, SOURCE, PROFILE, bias)
    measured = slotted(SPEC, build(SPEC, changed), profile)
    for before, after in zip(nominal.web_profiles, measured.web_profiles, strict=True):
        assert after[2] == pytest.approx(before[2] + bias)
    assert nominal.polygon.area != measured.polygon.area


def test_width_api_replays_profile_and_preserves_partial_results(monkeypatch):
    client = TestClient(app)
    monkeypatch.setitem(studio_routes._stage_patterns, (SPEC, "known"), SOURCE)
    url = "/api/stage/stock/sensitivity"
    body = {"spec": SPEC.model_dump(), "id": "known", "width_um": 10}
    monkeypatch.setattr(
        studio_routes, "_stock_solve", lambda s, p, profile: _fake_solve(s, p, profile, False)
    )
    response = client.post(url, json=body)
    assert response.status_code == 200
    minus, plus = response.json()["cases"]
    assert minus["bias_um"] == -10 and "minimum web" in minus["error"]
    assert plus["bias_um"] == 10 and plus["check"]["converged"]
    for bad in (True, 0, -0.5, 101, "str"):
        assert client.post(url, json=body | {"width_um": bad}).status_code == 422


def test_explored_plate_api_can_rebuild_recipe_after_new_search(monkeypatch):
    client = TestClient(app)
    monkeypatch.setitem(studio_routes._stage_patterns, (SPEC, "active"), SOURCE)
    monkeypatch.setattr(studio_routes, "_stock_solve", _fake_solve)
    url = "/api/stage/stock"
    body = {"spec": SPEC.model_dump(), "id": "active"}
    response = client.post(url + "/optimize", json=body | {"scope": "explore"})
    result = json.loads(response.text.splitlines()[-1])["result"]
    assert result["scope"] == "explore"
    assert result["recommended"] is not None
    selected = next(o for o in result["options"] if o["variant"]["layout"] and o["check"])
    request = body | {"variant": selected["variant"]}
    plate = client.post(url, json=request)
    assert plate.status_code == 200 and plate.json()["variant"] == selected["variant"]
    assert client.post(url + "/svg", json=request).status_code == 200
