"""Reproducible, locked sizing on editable primitives and linked rail stages."""

import io
from copy import deepcopy
from dataclasses import replace

import ezdxf
import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.freeform_tune import (
    StageLink,
    TuneRequest,
    prepare,
    tune,
    web_groups,
)
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_primitives import to_composition
from flexure_designer_gen3.builder.stage_search import identifier
from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon
from flexure_designer_gen3.server import app

from .test_stage_input_support import DIRECT, SPEC
from .test_stage_profiles import CRANKS, _crank

client = TestClient(app)
URL = "/api/builder/tune"


def _linked(spec=SPEC, pattern=DIRECT, *, stock=False):
    layout = build(spec, pattern)
    if stock:
        layout = slotted(spec, layout)
    return TuneRequest(
        composition=composition_to_dict(to_composition(spec, pattern, layout)),
        source=StageLink(spec=spec, id=identifier(spec, pattern), stock=stock),
        stroke=spec.stroke,
        ratio=spec.ratio,
        min_web=spec.min_web,
    )


def test_native_improvement_respects_user_edit_lock_budget_and_direction():
    seed = composition_to_dict(get_example("precision_reducer"))
    part = next(m for m in seed["modules"] if m["instance_id"] == "gB")
    part["parameters"]["thickness_mm"] *= 1.03
    data = {
        "composition": seed,
        "locked": ["gB"],
        "ratio": 100,
        "stroke": 0.1,
        "min_web": 0.1,
        "range_pct": 20,
        "objective": "stress",
    }
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["before"]["output_sign"] == result["after"]["output_sign"] == -1
    assert result["before"]["stress"] > result["after"]["stress"]
    assert 0 < result["evaluated"] <= result["tried"] <= 64
    for change in result["changes"]:
        assert change["id"] != "gB"
        assert 0.8 <= change["after"] / change["before"] <= 1.2
    for patch in ({"locked": ["gone"]}, {"range_pct": 90}, {"objective": "rotation"}):
        assert client.post(URL, json=data | patch).status_code == 422
    assert client.post(URL + "/check", json=data).status_code == 422


@pytest.mark.parametrize("kind", ["move", "anchor", "length", "depth", "material", "delete"])
def test_link_never_silently_substitutes_original_geometry(kind):
    req = _linked()
    modules = req.composition["modules"]
    if kind == "move":
        modules[-1]["x_mm"] += 0.01
    elif kind == "anchor":
        req.composition["anchors"][-1]["x_mm"] += 0.01
    elif kind == "delete":
        modules.pop()
    elif kind == "material":
        modules[0]["parameters"]["material"] = "pla"
    else:
        key = "length_mm" if kind == "length" else "out_of_plane_thickness_mm"
        modules[0]["parameters"][key] += 0.1
    with pytest.raises(ValueError, match="beyond blade"):
        prepare(req, DIRECT)


def test_locked_edit_used_by_beam_screen_and_plate_rebuild():
    req = _linked()
    blade = req.composition["modules"][0]
    blade["parameters"]["thickness_mm"] = 0.44
    req.locked = [m["instance_id"] for m in req.composition["modules"]]
    result = tune(req, DIRECT)
    assert result["after"] is None and not result["changes"] and not result["tried"]
    _, model, values = prepare(req, DIRECT)
    sized, layout = model.sized(values)
    assert next(layout.web_paths(SPEC.depth))[2] == pytest.approx(0.44)
    assert sized.web_offsets[0] == pytest.approx(0.44 - DIRECT.guide_web)
    assert result["before"]["force"] != pytest.approx(0.532519, abs=1e-5)
    assert build(SPEC, sized).polygon.equals(layout.polygon)


def test_linked_necks_and_paired_seats_share_locks():
    spec, layout = _crank(*CRANKS[0])
    plate = slotted(spec, layout)
    _, groups = web_groups(spec, plate)
    assert all(len(group) in (2, 4) for group in groups)
    group = next(g for g in groups if len(g) == 4)
    req = _linked(spec, CRANKS[0][1], stock=True)
    req.locked = [g[0] for g in groups]
    result = tune(req, CRANKS[0][1])
    assert not result["changes"] and result["before"]["stack_side"] >= 0
    m = next(m for m in req.composition["modules"] if m["instance_id"] == group[-1])
    m["parameters"]["thickness_mm"] += 0.01
    with pytest.raises(ValueError, match="equal thickness"):
        prepare(req, CRANKS[0][1])


def test_reject_bad_web_count_and_overhanging_landing():
    with pytest.raises(ValueError, match="number of flexures"):
        build(SPEC, replace(DIRECT, web_offsets=(0.01,)))
    raw = build(SPEC, DIRECT)
    offsets = [0 for _ in raw.web_paths(SPEC.depth)]
    offsets[-1] = 3
    with pytest.raises(ValueError):
        build(SPEC, replace(DIRECT, web_offsets=tuple(offsets)))


@pytest.mark.parametrize("accepted", [True, False])
def test_plate_feedback_and_export_replay_exact_sizes(monkeypatch, accepted):
    req = _linked(stock=True)
    req.locked = ["stage_web_1_a"]
    monkeypatch.setitem(studio_routes._stage_patterns, (SPEC, req.source.id), DIRECT)
    solves = []

    def solve(spec, pattern, profile, screen):
        solves.append(pattern)
        changed = any(abs(delta) > 1e-8 for delta in pattern.web_offsets)
        return {
            "converged": not changed or accepted,
            "failed": [],
            "notes": [],
            "plate": {"travel_mm": 0.051 if changed else 0.0545, "cross": 30.0, "ratio": 19.0},
        }

    monkeypatch.setattr(studio_routes, "_cached_plate", solve)
    data = req.model_dump()
    response = client.post(URL + "/plate-search", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert 2 <= len(solves) <= 3
    assert bool(result["changes"]) == accepted
    assert all(c["id"] not in ("stage_web_1_a", "stage_web_1_b") for c in result["changes"])
    if not accepted:
        assert result["after"] is None and "baseline" not in result["verification"]
        return
    assert result["verification"]["improved"]
    verified = solves[-1]
    expected = slotted(SPEC, build(SPEC, verified))
    updated = deepcopy(data)
    for change in result["changes"]:
        module = next(
            m for m in updated["composition"]["modules"] if m["instance_id"] == change["id"]
        )
        module["parameters"]["thickness_mm"] = change["after"]
    drawing = client.post(URL + "/dxf", json=updated)
    assert drawing.status_code == 200
    assert solves[-1] == verified
    doc = ezdxf.read(io.StringIO(drawing.content.decode()))
    polygon = world_polygon(SPEC, expected.polygon)
    rings = [polygon.exterior, *polygon.interiors]
    assert doc.units == ezdxf.units.MM
    for entity, ring in zip(doc.modelspace(), rings, strict=True):
        assert entity.closed and entity.dxf.layer == "CUT"
        assert entity.get_points("xy") == list(ring.coords)[:-1]
    assert client.post(URL + "/dxf", json=data | {"ratio": 10}).status_code == 422


def test_stock_only_waist_floor_reconstructs_original_outline():
    from flexure_designer_gen3.builder.stage_optimize import StockVariant
    from flexure_designer_gen3.builder.stage_stock import StockProfile

    spec, raw = _crank(*CRANKS[0])
    pattern = CRANKS[0][1]
    profile = StockProfile(waist_floor=0.32)
    original = slotted(spec, raw, profile)
    req = _linked(spec, pattern, stock=True)
    req.source.variant = StockVariant(profile=profile)
    req.composition = composition_to_dict(to_composition(spec, pattern, original))
    _, model, values = prepare(req, pattern)
    sized, layout = model.sized(values)
    assert all(abs(offset) < 1e-10 for offset in sized.web_offsets)
    assert layout.polygon.equals_exact(original.polygon, 1e-9)


@pytest.mark.parametrize("stock,limit", [(True, "z"), (False, "stress")])
def test_plate_cannot_hide_a_beam_only_failure(monkeypatch, stock, limit):
    from flexure_designer_gen3.builder.freeform_tune import LinkedStage

    req = _linked(stock=stock)
    monkeypatch.setitem(studio_routes._stage_patterns, (SPEC, req.source.id), DIRECT)

    def plate(*args):
        return {"converged": True, "failed": [], "notes": [], "plate": {"travel_mm": 0.05}}

    monkeypatch.setattr(studio_routes, "_cached_plate", plate)
    monkeypatch.setattr(studio_routes, "_checked_open_stage", plate)
    monkeypatch.setattr(LinkedStage, "evaluate", lambda *args: ({"failed": [limit]}, 1))
    response = client.post(URL + "/check", json=req.model_dump())
    assert response.json()["plate"]["failed"] == [f"beam {limit}"]
    assert client.post(URL + "/dxf", json=req.model_dump()).status_code == 422


def test_saved_example_recovers_exact_recipe_after_cache_eviction(monkeypatch):
    import json
    from collections import OrderedDict
    from pathlib import Path

    path = Path(studio_routes.__file__).parent / "static" / "tuning-example.json"
    saved = json.loads(path.read_text())
    context = saved.pop("flexure_tuning")
    source = context["link"]
    monkeypatch.setattr(studio_routes, "_stage_patterns", OrderedDict())
    restored = []

    def replay(settings):
        assert settings == SPEC.model_dump()
        restored.append(settings)
        studio_routes._stage_patterns[(SPEC, source["id"])] = DIRECT

    monkeypatch.setattr(studio_routes, "stage_search", replay)
    req = _linked(stock=True)
    data = req.model_dump() | {
        "composition": saved,
        "source": source,
        "locked": [m["instance_id"] for m in saved["modules"]],
    }
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(restored) == 1 and result["before"]["force"] == pytest.approx(1.0456, abs=0.001)
    assert not result["changes"]
    assert client.post(URL, json=data | {"source": source | {"id": "0" * 20}}).status_code == 409
