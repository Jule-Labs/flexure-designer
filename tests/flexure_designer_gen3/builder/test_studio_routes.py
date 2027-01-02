"""Studio verification and export contract. Use a slow integration test for real meshes."""

from io import StringIO

import ezdxf
import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder import guide_evolution, guide_search, studio
from flexure_designer_gen3.builder.design_bench import DesignScorecard, Num
from flexure_designer_gen3.builder.lowering import _cb_flags, compliant_body_model
from flexure_designer_gen3.server import app

client = TestClient(app)
GUIDE = {
    "kind": "guide",
    "axis": "y",
    "width": 100,
    "height": 100,
    "x": 45,
    "y": 50,
    "span": 30,
    "reach": 26,
    "length": 14,
    "stroke": 1,
    "ratio": 1,
    "tolerance": 5,
    "max_force": 30,
    "min_cross": 200,
    "min_z": 3,
    "max_drift": 0.1,
    "max_stress": 750,
    "holes": [],
}
PAYLOAD = {"spec": GUIDE, "thickness": 0.35, "depth": 6, "arm": None}


def _card(*, verdict="pass", **overrides):
    values = {
        "G3.actuation_force_n": 28,
        "G2.k_realized_over_beam": 1.01,
        "G2.finite_stroke_parasitic": 0.00001,
        "G2.realized_parasitic_ratio": 0.00002,
        "G2.realized_ratio_in_over_out": 0.998,
        "G3.corrected_stress_mpa": 704,
        "G2.audit_signed_ratio": 0.999,
        **overrides,
    }
    inputs = {k: Num(v, "", "closed-form") for k, v in values.items() if v is not None}
    return DesignScorecard("studio", "full", verdict, inputs)


@pytest.fixture(autouse=True)
def clear_export_cache():
    studio_routes._plates.clear()
    yield
    studio_routes._plates.clear()


def test_studio_and_builder_are_both_available():
    assert "studio.js" in client.get("/studio").text
    assert 'href="/studio"' in client.get("/builder").text
    assert client.get("/static/studio.js").status_code == 200


def test_model_choice_is_local_even_on_error(monkeypatch):
    monkeypatch.setenv("FD_BEAM_BODY_MODEL", "A")
    with pytest.raises(RuntimeError), compliant_body_model():
        assert _cb_flags() == set("ABC")
        raise RuntimeError
    assert _cb_flags() == {"A"}


@pytest.mark.parametrize(
    "changes",
    [
        {"ratio": -1},
        {"stroke": True},
        {"extra_field": 2},
        {"max_force": "NaN"},
        {"holes": [{"x": 5, "y": 1, "diameter": -2}]},
    ],
)
def test_bad_brief_rejected(changes):
    r = client.post("/api/studio/search", json={**GUIDE, **changes})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"G3.corrected_stress_mpa": None}, "incomplete"),
        ({"G2.realized_parasitic_ratio": None}, "incomplete"),
        ({"G2.audit_signed_ratio": -1}, "fails"),
        ({"G2.realized_ratio_in_over_out": 1.2}, "fails"),
        ({"G2.realized_parasitic_ratio": 0.02}, "fails"),
        ({"G2.k_realized_over_beam": 1.5}, "fails"),
        ({"verdict": "error"}, "incomplete"),
        ({"verdict": "fail"}, "fails"),
    ],
)
def test_pass_needs_all_evidence(changes, expected):
    candidate = {"output_k": {"x": 5000, "y": 10, "z": 35}, "notes": [], "checks": []}
    studio._full_checks(studio.Brief(**GUIDE), candidate, _card(**changes))
    assert candidate["status"] == expected


def test_missing_z_floor_prevents_export_even_if_benchmark_passes(monkeypatch):
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _card())
    data = {**PAYLOAD, "depth": 3}
    r = client.post("/api/studio/verify", json=data)
    assert r.json()["status"] == "fails"
    assert client.post("/api/studio/export/dxf", json=data).status_code == 409


def _check_download(data):
    r = client.post("/api/studio/export/dxf", json=data)
    assert r.status_code == 200
    doc = ezdxf.read(StringIO(r.text))
    assert doc.units == ezdxf.units.MM
    polys = list(doc.modelspace())
    assert len(polys) > 4 and all(e.closed for e in polys)
    points = [p for e in polys for p in e.get_points("xy")]
    assert max(x for x, y in points) == pytest.approx(data["spec"]["width"])
    assert max(y for x, y in points) == pytest.approx(data["spec"]["height"])
    svg = client.post("/api/studio/export/svg", json=data)
    assert svg.status_code == 200 and 'fill-rule="evenodd"' in svg.text


def test_verification_is_bound_to_inputs_and_revoked_on_recheck(monkeypatch):
    url = "/api/studio/export/svg"
    assert client.post(url, json=PAYLOAD).status_code == 409
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _card())
    assert client.post("/api/studio/verify", json=PAYLOAD).json()["status"] == "pass"
    _check_download(PAYLOAD)
    assert client.post(url, json={**PAYLOAD, "depth": 5}).status_code == 409
    assert client.post(url, json={**PAYLOAD, "spec": {**GUIDE, "x": 44}}).status_code == 409
    assert client.post(url, json={**PAYLOAD, "status": "pass"}).status_code == 422
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _card(verdict="error"))
    assert client.post("/api/studio/verify", json=PAYLOAD).json()["status"] == "incomplete"
    assert client.post(url, json=PAYLOAD).status_code == 409


@pytest.mark.slow
def test_guide_end_to_end():
    r = client.post("/api/studio/verify", json=PAYLOAD)
    assert r.json()["status"] == "pass", r.json()["notes"]
    _check_download(PAYLOAD)


def test_bad_ratio_bands_and_zero_slot_limit():
    for changes in ({"kind": "reducer", "ratio": 1.1, "tolerance": 90}, {"tolerance": 1e-20}):
        assert client.post("/api/studio/search", json={**GUIDE, **changes}).status_code == 422
    checks = studio._checks(studio.Brief(**GUIDE), {"x": 3000, "y": 1, "z": 4}, 1, 25, 400, 0.01)
    assert studio._rank(checks)[0] == 0
    checks.append(studio._check("slots", "Fusing gaps", 2, "<=", 0, "", "Geometry"))
    assert studio._rank(checks)[0] == 1


def test_absolute_stiffness_and_rotation_are_independent_requirements():
    s = studio.Brief(
        **GUIDE, max_travel_n_mm=9, min_z_n_mm=31, min_cross_n_mm=2500, max_rotation_deg=0.01
    )
    assert s.requirements().parasitic_rotation_max_rad == pytest.approx(0.000174532925)
    candidate = {"output_k": {"x": 3000, "y": 10, "z": 30}, "notes": [], "checks": []}
    studio._full_checks(s, candidate, _card())
    assert candidate["status"] == "incomplete"  # no rotation reading
    studio._full_checks(s, candidate, _card(**{"G2.output_rotation_rad": 0.001}))
    by_key = {row["key"]: row for row in candidate["checks"]}
    assert candidate["status"] == "fails"
    assert by_key["k_travel"]["ok"] is False
    assert by_key["k_cross"]["ok"] is True
    assert by_key["k_z"]["ok"] is False
    assert by_key["rotation"]["ok"] is False


@pytest.mark.parametrize(("family", "has_interior_slug"), [("compound", True), ("direct", False)])
def test_guide_family_composition_notes(monkeypatch, family, has_interior_slug):
    req = guide_evolution.control(17)
    comp = guide_search.build(req.selection, family)
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *args, **kwargs: _card(verdict="fail"))
    measured, _ = studio._verify_composition(req.selection, comp)
    assert measured["status"] == "fails"
    assert "interior slug" not in measured["notes"][0]
    notes = " ".join(measured["notes"]).lower()
    assert ("interior slug" in notes) is has_interior_slug


def test_studio_restore_reports_the_compound_guide_cutout():
    selection = guide_evolution.control(17).selection
    response = client.post("/api/studio/restore", json=selection.model_dump(mode="json"))
    assert response.status_code == 200
    candidate = response.json()["candidates"][0]
    assert not candidate["verified"]
    assert any("1 interior slug" in note for note in candidate["notes"])


def test_removed_material_needs_positive_evidence_before_calling_it_a_slug():
    report = {"components_dropped": 1, "dropped_polys": [object()], "dropped_mechanism_area_mm2": 0}
    gate = {"geometry_passed": True, "checks_run": ["dropped_piece"]}
    assert "interior slug" in studio._removal_note(report, gate)
    two = dict(report, components_dropped=2, dropped_polys=[object(), object()])
    assert "2 interior slugs" in studio._removal_note(two, gate)
    assert "Review" in studio._removal_note(dict(report, components_dropped=2), gate)
    assert "Review" in studio._removal_note(report, None)
    assert "Review" in studio._removal_note(report, dict(gate, checks_run=[]))
    assert "Review" in studio._removal_note(report, dict(gate, geometry_passed=False))
    failed = dict(gate, failures=[{"check_id": "dropped_piece"}])
    assert "Review" in studio._removal_note(report, failed)
    assert "Review" in studio._removal_note(dict(report, dropped_mechanism_area_mm2=1), gate)


@pytest.mark.slow
def test_reducer_end_to_end():
    spec = {
        **GUIDE,
        "kind": "reducer",
        "width": 250,
        "height": 70,
        "x": 60,
        "y": 24,
        "span": 98,
        "reach": 60,
        "length": 41.3,
        "ratio": 15,
        "tolerance": 10,
        "max_force": 5,
        "min_cross": 5,
        "min_z": 0.5,
        "max_drift": 5,
        "max_rotation_deg": 0.15,
    }
    result = client.post("/api/studio/search", json=spec).json()
    best = result["candidates"][0]
    data = {"spec": spec, **{k: best[k] for k in ("thickness", "arm", "depth")}}
    checked = client.post("/api/studio/verify", json=data).json()
    assert checked["status"] == "pass", checked["notes"]
    assert checked["anchors"] == best["anchors"]
    _check_download(data)


@pytest.mark.parametrize("fmt,technique", [("svg", "slot_plate_fdm"), ("dxf", "slot_plate_edm")])
def test_builder_reports_invalid_hole_instead_of_substituting_a_corner(fmt, technique):
    comp = studio.Selection.model_validate(PAYLOAD).build()
    body = studio.composition_to_dict(comp)
    body["mounting_holes"] = [{"id": "off_plate", "x_mm": -20, "y_mm": 4, "diameter_mm": 3.2}]
    r = client.post(f"/api/builder/export/{fmt}?technique={technique}", json=body)
    assert r.status_code == 422 and "off_plate" in r.json()["detail"]


def _folded(ratio=15):
    spec = {k: v for k, v in GUIDE.items() if k not in ("x", "y", "span", "reach", "length")}
    return dict(
        spec,
        kind="auto",
        width=130,
        height=52,
        ratio=ratio,
        tolerance=10,
        max_force=5,
        min_cross=5,
        min_z=0.5,
        max_drift=5,
        points={
            "a": {"x": 109, "y": 13},
            "b": {"x": 69, "y": 38},
            "input": {"x": 39, "y": 19},
            "output": {"x": 13, "y": 34},
        },
    )


@pytest.mark.parametrize(
    "edits",
    [
        {"x": 80},
        {"points": None},
        {"kind": "guide"},
        {"kind": "reducer"},
        {"width": 90},
        {"ratio": 1},
        {"axis": "x"},
    ],
)
def test_points_cannot_be_ignored_or_mixed_with_legacy_dimensions(edits):
    assert client.post("/api/studio/search", json={**_folded(), **edits}).status_code == 422


def test_suggest_leaves_motion_ports_and_mounting_holes_untouched():
    spec = _folded()
    spec["points"]["a"]["x"] = 200
    spec["holes"] = [{"x": 6, "y": 6, "diameter": 3.2}, {"x": 124, "y": 46, "diameter": 3.2}]
    assert client.post("/api/studio/search", json=spec).status_code == 422
    response = client.post("/api/studio/suggest", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()
    points = result["points"]
    assert points["a"]["x"] < spec["width"]
    for role in ("input", "output"):
        assert points[role] == spec["points"][role]
    assert result["candidates"][0]["status"] == "candidate"
    for c in result["candidates"]:
        assert c["layout"] == "Folded two-lever reducer"
        assert [(a["x"], a["y"]) for a in c["anchors"]] == [
            (points[k]["x"], points[k]["y"]) for k in ("a", "b", "input", "output")
        ]
        holes = c["composition"]["mounting_holes"]
        assert [(h["x_mm"], h["y_mm"]) for h in holes] == [(6, 6), (124, 46)]


def test_incompatible_motion_ports_cannot_be_fixed_by_moving_supports():
    spec = _folded()
    spec["points"]["output"]["y"] = spec["points"]["input"]["y"]
    response = client.post("/api/studio/suggest", json=spec)
    assert response.status_code == 422 and "travel" in response.json()["detail"]


@pytest.mark.slow
@pytest.mark.parametrize("ratio", [15, 10])
def test_folded_presets_verify_meshes_and_export_exact_plate(ratio):
    spec = _folded(ratio)
    result = client.post("/api/studio/search", json=spec).json()
    best = result["candidates"][0]
    assert best["layout"] == "Folded two-lever reducer"
    data = {"spec": spec, **{k: best[k] for k in ("thickness", "arm", "depth")}}
    assert client.post("/api/studio/export/dxf", json=data).status_code == 409
    checked = client.post("/api/studio/verify", json=data).json()
    assert checked["status"] == "pass", checked["notes"]
    assert checked["anchors"] == best["anchors"]
    assert checked["path"] == best["path"]
    _check_download(data)
    spec["points"]["a"]["x"] -= 1
    assert client.post("/api/studio/export/dxf", json=data).status_code == 409


def _motion_targets():
    return {k: v for k, v in _folded().items() if k not in ("kind", "points")}


def test_automatic_routes_never_discard_constraints():
    targets = _motion_targets()
    motion = {**targets, "input": {"x": 39, "y": 19}, "output": {"x": 13, "y": 34}}
    # An explicit port must never get silently replaced during automatic layout.
    for url, data in [
        ("design", motion),
        ("design", {**targets, "width": 25}),
        ("optimize", targets),
        ("optimize", {**motion, "a": {"x": 50, "y": 20}}),
        ("optimize", {**motion, "output": motion["input"]}),
        ("optimize", {**motion, "output": {"x": 1, "y": 20}}),
    ]:
        response = client.post("/api/studio/" + url, json=data)
        assert response.status_code == 422 and response.json()["detail"]


def test_restore_recomputes_exact_off_grid_size_without_granting_export():
    design = {"spec": _folded(), "thickness": 0.5, "arm": 3.817, "depth": 3}
    response = client.post("/api/studio/restore", json=design)
    assert response.status_code == 200
    [candidate] = response.json()["candidates"]
    assert candidate["arm"] == design["arm"]
    assert not candidate["verified"]
    assert client.post("/api/studio/export/dxf", json=design).status_code == 409
    assert client.post("/api/studio/restore", json={**design, "verified": True}).status_code == 422


@pytest.mark.slow
def test_automatic_folds_require_only_targets_and_can_verify_and_export():
    targets = _motion_targets()
    response = client.post("/api/studio/design", json=targets)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["tried"] > result["layouts_tried"] > 1
    best = result["candidates"][0]
    assert best["layout"] == "Folded two-lever reducer"
    assert best["status"] == "candidate"
    assert 0 < best["footprint_mm2"] < targets["width"] * targets["height"]
    data = {
        "spec": dict(targets, points=best["points"], kind="auto"),
        **{k: best[k] for k in ("thickness", "arm", "depth")},
    }
    restored = client.post("/api/studio/restore", json=data).json()["candidates"][0]
    assert restored["composition"] == best["composition"]
    checked = client.post("/api/studio/verify", json=data).json()
    assert checked["status"] == "pass", checked["notes"]
    assert checked["path"] == best["path"]
    _check_download(data)


def test_mirrored_handoff_draws_the_same_lever_in_builder():
    import json

    spec = _folded()
    for point in spec["points"].values():
        point["x"] = spec["width"] - point["x"]
    selection = studio.Selection(spec=spec, arm=3.82, thickness=0.5, depth=3)
    comp = selection.build()
    for lever in (comp.modules[0], comp.modules[-1]):
        response = client.get(
            "/api/builder/geometry",
            params={
                "module_id": lever.module_id,
                "x_mm": lever.x_mm,
                "y_mm": lever.y_mm,
                "rotation_deg": lever.rotation_deg,
                "mirror_x": lever.mirror_x,
                "params_json": json.dumps(lever.parameters),
            },
        )
        assert response.status_code == 200
        xs = [x for ring in response.json()["outline"] for x, _ in ring]
        if lever.rotation_deg == 0:
            assert max(xs) == pytest.approx(spec["points"]["input"]["x"])
        else:
            assert max(xs) == pytest.approx(spec["points"]["output"]["x"])


@pytest.fixture
def aluminum_guide():
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    project = json.loads(path.read_text())
    return {"spec": project["spec"], **project["size"]}


def test_stock_constraints_and_legacy_defaults(aluminum_guide):
    legacy = studio.Brief(**GUIDE)
    assert (legacy.material_id, legacy.process, legacy.stock_depth_mm) == (
        "spring_steel",
        "wire_edm",
        None,
    )
    spec = studio.Brief(**aluminum_guide["spec"])
    assert spec.requirements().stress_fraction_max == pytest.approx(0.5)
    assert {(s.depth, s.thickness) for s in studio._sizes(spec)} == {(3, 0.6), (3, 0.8)}
    for changes in ({"material_id": "brass"}, {"process": "mill"}, {"max_stress": 400}):
        body = {**aluminum_guide["spec"], **changes}
        assert client.post("/api/studio/search", json=body).status_code == 422
    wrong = {**aluminum_guide, "depth": 6}
    assert client.post("/api/studio/restore", json=wrong).status_code == 422


def test_material_drives_beam_and_process_changes_root(aluminum_guide):
    def restore(**overrides):
        data = {**aluminum_guide, "spec": {**aluminum_guide["spec"], **overrides}}
        return client.post("/api/studio/restore", json=data).json()["candidates"][0]

    laser = restore()
    steel = restore(material_id="spring_steel")
    edm = restore(process="wire_edm")
    assert laser["stock"]["web_between_loops_mm"] == pytest.approx(0.6)
    # Issue #11: the stage slot no longer thins the outer blade roots (0.55 mm before the fix).
    assert edm["stock"]["web_between_loops_mm"] == pytest.approx(0.6)
    assert laser["status"] == "candidate"
    assert laser["output_k"]["y"] / steel["output_k"]["y"] == pytest.approx(69 / 200, rel=0.01)
    assert all(
        m["parameters"]["material"] == "Al6061T6"
        for m in laser["composition"]["modules"]
        if m["module_id"] == "fixed_guided_blade"
    )
    # The EDM outline failed the 0.6 mm laser floor only through the issue #11 root step. With the
    # full root width its narrowest web is the 0.6 mm blade, so it now meets that floor too.
    for process, passed in (("wire_edm", True), ("laser", True)):
        result = client.post(
            "/api/builder/validate", params={"process": process}, json=edm["composition"]
        ).json()["manufacturability_gate"]
        assert result["process"] == process
        assert result["passed"] == passed
    overlay = client.post(
        "/api/builder/manufacturability_overlay?process=laser", json=edm["composition"]
    )
    assert overlay.status_code == 204  # nothing to mark


def test_stock_changes_require_fresh_verification(aluminum_guide, monkeypatch):
    monkeypatch.setattr(
        studio, "bounded_evaluate", lambda *a, **kw: _card(**{"G3.corrected_stress_mpa": 68})
    )
    data = aluminum_guide
    assert client.post("/api/studio/verify", json=data).json()["status"] == "pass"
    _check_download(data)
    for changes in ({"material_id": "spring_steel"}, {"process": "wire_edm"}):
        changed = {**data, "spec": {**data["spec"], **changes}}
        assert client.post("/api/studio/export/dxf", json=changed).status_code == 409
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _card(verdict="error"))
    client.post("/api/studio/verify", json=data)


@pytest.mark.slow
def test_aluminum_guide_full_plate(aluminum_guide):
    result = client.post("/api/studio/verify", json=aluminum_guide).json()
    assert result["status"] == "pass", result["notes"]
    measured = {c["key"]: c["value"] for c in result["checks"]}
    assert measured["force"] == pytest.approx(1.145, rel=0.02)
    assert measured["stress"] == pytest.approx(67.58, rel=0.02)
    _check_download(aluminum_guide)


def test_print_stock_search_and_restore():
    stiffness = {}
    for material, modulus, ceiling in (("pla", 3500, 50), ("petg", 2100, 47)):
        spec = dict(GUIDE, material_id=material, process="fdm", stock_depth_mm=3,
                    stroke=0.1, max_stress=23)
        bad = dict(spec, max_stress=ceiling + 1)
        assert client.post("/api/studio/search", json=bad).status_code == 422
        req = studio.Brief(**spec).requirements()
        assert req.material_id == material and req.process == "fdm"
        assert req.stress_fraction_max == pytest.approx(23 / ceiling)
        candidate = client.post("/api/studio/search", json=spec).json()["candidates"][0]
        stock = candidate["stock"]
        assert stock["floor_mm"] == 0.8
        assert stock["E_mpa"] == modulus
        assert stock["process"] == "fdm" and stock["material_id"] == material
        assert candidate["thickness"] >= stock["floor_mm"]
        assert any("creep" in note for note in candidate["notes"])
        blades = [m for m in candidate["composition"]["modules"]
                  if m["module_id"] == "fixed_guided_blade"]
        assert blades and all(m["parameters"]["material"] == material for m in blades)
        selection = {"spec": spec, "thickness": candidate["thickness"], "depth": 3}
        restored = client.post("/api/studio/restore", json=selection).json()["candidates"][0]
        assert restored["stock"] == stock
        assert not restored["verified"]
        stiffness[material] = restored["output_k"]["y"]
    assert stiffness["pla"] / stiffness["petg"] == pytest.approx(3500 / 2100, rel=0.01)


@pytest.mark.slow
def test_printed_guide_full_plate_keeps_failed_limits():
    spec = dict(GUIDE, material_id="petg", process="fdm", stock_depth_mm=3,
                stroke=0.1, max_stress=23)
    selection = {"spec": spec, "thickness": 0.8, "depth": 3}
    result = client.post("/api/studio/verify", json=selection).json()
    checks = {c["key"]: c for c in result["checks"]}
    assert checks["ratio"]["source"] == "Plate (linear)"
    assert checks["force"]["value"] == pytest.approx(0.162, rel=0.03)
    assert result["status"] == "fails"
    assert client.post("/api/studio/export/dxf", json=selection).status_code == 409
