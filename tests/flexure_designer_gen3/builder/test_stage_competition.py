"""Layout comparisons must use the same physical plate all the way to export."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.stage_competition import compete, rivals
from flexure_designer_gen3.builder.stage_drawing import drawing_bytes
from flexure_designer_gen3.builder.stage_evolution import topology
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_optimize import StockVariant
from flexure_designer_gen3.builder.stage_search import identifier
from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon
from flexure_designer_gen3.server import app

from .test_stage_optimize import SOURCE, SPEC, _fake_solve


def test_competitors_respect_locks_and_use_distinct_topologies():
    locked = SPEC.model_copy(update={"guidance": "straight", "crank_direction": "outward"})
    options = rivals(locked, SOURCE, [SOURCE, replace(SOURCE, guide_web=0.93)])
    assert len(options) == 1
    other = next(iter(options.values()))
    assert not other.nested and other.outward and other.rows == 1
    automatic = SPEC.model_copy(update={"family": "auto", "pair_path": "auto"})
    paired = replace(SOURCE, family="inclined")
    options = rivals(automatic, SOURCE, [SOURCE, paired])
    assert paired in options.values()
    assert any(p.nested for p in options.values())
    assert any(not p.outward for p in options.values())
    assert len({topology(p) for p in options.values()}) == len(options) <= 5
    for key, pattern in options.items():
        assert identifier(automatic, pattern) == key
        with pytest.raises(ValueError):
            StockVariant(layout=key).apply(automatic, SOURCE)


@pytest.mark.parametrize("failure", ["mesh", "limit", "solver"])
def test_failed_rival_never_beats_local_optimum(failure):
    def solve(s, p, profile, quick):
        report = _fake_solve(s, p, profile, quick)
        if topology(p) != topology(SOURCE):
            report["plate"]["rotation"] *= 10
            if not quick:
                if failure == "solver":
                    raise RuntimeError("mesh failed")
                if failure == "mesh":
                    report["converged"] = False
                else:
                    report["failed"] = ["neck stress"]
        return report

    events = list(compete(SPEC, SOURCE, 0.25, "rotation", rivals(SPEC, SOURCE, []), solve=solve))
    result = events[-1]["result"]
    steps = [e["done"] for e in events[:-1]]
    assert sorted(set(steps)) == steps
    assert len({e["total"] for e in events[:-1]}) == 1
    assert result["recommended"] == result["control"] == 1
    assert result["options"][1]["min_web"] == 0.495
    assert all(r["reason"] for r in result["architectures"][1:])
    if failure == "solver":
        assert len(result["options"]) == 2


def test_no_kerf_fit_no_recommendation():
    result = list(compete(SPEC, SOURCE, 2, "spread", rivals(SPEC, SOURCE, []), solve=_fake_solve))[
        -1
    ]["result"]
    assert result["recommended"] is None
    assert result["screened"] == 0
    assert all(report["reason"] for report in result["architectures"])


def test_api_layout_recipe_replays_folded_plate_and_rejects_stale_geometry(monkeypatch):
    client = TestClient(app)
    spec = SPEC.model_copy(update={"fixed": "left", "width": 60.0, "height": 130.0})
    monkeypatch.setitem(studio_routes._stage_patterns, (spec, "source"), SOURCE)
    calls = []

    def solve(s, p, profile, screen_only=False):
        calls.append((p, profile, screen_only))
        report = _fake_solve(s, p, profile, screen_only)
        if p.nested:
            report["plate"]["force"] *= 0.1
        return report

    monkeypatch.setattr(studio_routes, "_stock_solve", solve)
    body = {"spec": spec.model_dump(), "id": "source"}
    url = "/api/stage/stock"
    response = client.post(url + "/optimize", json=dict(body, scope="layouts", objective="force"))
    result = json.loads(response.text.splitlines()[-1])["result"]
    assert result["scope"] == "layouts"
    selected = result["options"][result["recommended"]]
    variant = StockVariant.model_validate(selected["variant"])
    pattern = rivals(spec, SOURCE, [])[variant.layout]
    assert pattern.nested and (pattern, variant.profile, False) in calls
    assert result["recommended"] != result["control"]
    payload = dict(body, variant=selected["variant"])
    data = client.post(url, json=payload).json()
    assert data["layout_label"] == selected["label"]
    original = client.post(url, json=body).json()
    assert data["original_fraction"] == original["original_fraction"]
    assert data["drawing"]["hole_count"] == 11
    layout = slotted(spec, build(spec, pattern), variant.profile)
    shape = world_polygon(spec, layout.polygon)
    assert client.post(url + "/svg", json=payload).content == drawing_bytes(shape, 0.25, "svg")
    assert client.post(url + "/check", json=payload).status_code == 200
    assert calls[-1] == (pattern, variant.profile, False)
    primitives = "/api/stage/primitives"
    edit = client.post(primitives, json=dict(payload, stock=True)).json()["composition"]
    base = client.post(primitives, json=dict(body, stock=True)).json()["composition"]
    assert len(edit["modules"]) > len(base["modules"])
    assert client.post(url + "/optimize", json=dict(body, scope="other")).status_code == 422
    wrong = dict(body, variant={"layout": identifier(SPEC, pattern)})
    for suffix in ("", "/check", "/svg", "/dxf"):
        assert client.post(url + suffix, json=wrong).status_code == 422
    assert client.post(primitives, json=dict(wrong, stock=True)).status_code == 422


def test_unavailable_standard_does_not_block_rivals(monkeypatch):
    from flexure_designer_gen3.builder import stage_optimize

    geometry = stage_optimize._geometry

    def reject(s, source, variant, kerf):
        if source == SOURCE and variant == StockVariant():
            raise ValueError("The opening closed.")
        return geometry(s, source, variant, kerf)

    def solve(s, p, profile, quick):
        report = _fake_solve(s, p, profile, quick)
        if topology(p) == topology(SOURCE):
            report["failed"] = ["bow"]
        return report

    monkeypatch.setattr(stage_optimize, "_geometry", reject)
    result = list(compete(SPEC, SOURCE, 0.25, "rotation", rivals(SPEC, SOURCE, []), solve=solve))[
        -1
    ]["result"]
    assert result["options"][0]["error"] == "The opening closed."
    assert result["control"] == 1
    assert result["architectures"][0]["status"] == "Outside limits"
    assert result["options"][result["recommended"]]["variant"]["layout"]


def test_preflight_observes_fixed_edge_and_ratio():
    client = TestClient(app)
    url = "/api/stage/plan"
    small = {"width": 35, "height": 35}
    assert client.post(url, json=small).status_code == 422
    assert client.post(url, json=dict(small, ratio=1)).json()["families"] == ["guide"]
    portrait = {"width": 55, "height": 90, "fixed": "left"}
    assert "mirror" in client.post(url, json=portrait).json()["families"]
    assert client.post(url, json=SPEC.model_dump()).json()["families"] == ["crank"]
