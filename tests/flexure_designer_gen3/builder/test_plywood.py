"""Issue #45, stage 2: the experimental isotropic plywood approximation."""

import copy
import math
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.dynamics_fatigue import (
    dynamics_fatigue_report,
    fatigue_life_cycles,
)
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.plywood import (
    birch_4mm_3ply,
    flexure_directions,
    material_reports,
    stock_problems,
)
from flexure_designer_gen3.builder.user_materials import user_material
from flexure_designer_gen3.server import app

client = TestClient(app)


def guide(material=None, *, sheet=3.6, stroke=0.1, example="parallel_guide"):
    """An example in plywood, with the given sheet thickness and input stroke in mm."""
    material = material or birch_4mm_3ply()
    comp = with_material(get_example(example), material.id)
    return replace(
        comp,
        modules=tuple(
            replace(m, parameters={**m.parameters, "out_of_plane_thickness_mm": sheet})
            if "material" in m.parameters else m for m in comp.modules),
        anchors=tuple(replace(a, max_stroke_mm=stroke) if a.role == "input" else a
                      for a in comp.anchors))


def edited(**changes):
    data = birch_4mm_3ply().definition()
    del data["id"]
    return user_material({k: v for k, v in {**data, **changes}.items() if v is not None})


def audit(comp):
    return audit_to_dict(audit_composition(comp))


def experimental_warning(result):
    (text,) = [w for w in result["composition_warnings"] if w.startswith("EXPERIMENTAL")]
    return text


# --- The stock ---------------------------------------------------------------------------


def test_the_stock_matches_the_handbook_and_names_its_pages():
    """Handbook of Finnish Plywood (2002): Tables 2-3, 3-1, 3-2 and 3-7, 4 mm row."""
    m = birch_4mm_3ply()
    assert (m.plies, m.sheet_plies, m.thickness_mm) == (3, 3, (3.5, 4.1))
    for prop, value, page in ((m.E_mpa, 10694.0, "Table 3-2, p. 19"),
                              (m.yield_mpa, 31.8, "Table 3-2, p. 19"),
                              (m.density_kg_m3, 680.0, "Table 3-1, p. 18"),
                              (m.panel_shear_mpa, 620.0, "Table 3-7, p. 20")):
        assert (prop.value, prop.status) == (value, "published")
        assert prop.source.endswith(page) and prop.conditions
    assert m.nu is None and m.fatigue_mpa is None  # no value for this stock was found


@pytest.mark.parametrize("changes,message", [
    ({"sheet_plies": None}, "sheet_plies"),
    ({"thickness_mm": None}, "sheet thickness"),
    ({"nu": {"value": 0.3, "status": "estimated", "source": "guess"}}, "Poisson"),
    ({"plies": None}, "needs plies"),
    ({"plies": 3.5}, "plies"),
    ({"plies": 1}, "plies"),
])
def test_incomplete_plywood_definitions_are_refused(changes, message):
    with pytest.raises(ValueError, match="invalid user material") as exc:
        edited(**changes)
    assert message in str(exc.value)


def test_stage_1_ids_do_not_change():
    """The id was recorded on main before the plywood fields existed (e660da5)."""
    old = user_material(
        name="Test sheet", thickness_mm=[3.0, 3.0],
        E_mpa={"value": 10000.0, "status": "published", "source": "s"})
    assert old.id == "user-test-sheet-43f19ed27630"
    assert "experimental" not in old.report()
    assert "panel_shear_mpa" not in old.report()["properties"]


@pytest.mark.parametrize("angle", [0.0, 37.25, 180.0, 361.0, -22.0])
def test_face_grain_angle_is_optional_and_accepts_any_finite_float(angle):
    m = edited(face_grain_angle_deg=angle)
    assert m.face_grain_angle_deg == angle


@pytest.mark.parametrize("angle", [True, "30", float("nan"), float("inf"), -float("inf")])
def test_face_grain_angle_requires_a_finite_float(angle):
    with pytest.raises(ValueError, match="invalid user material"):
        edited(face_grain_angle_deg=angle)


def test_face_grain_angle_is_rejected_for_non_plywood():
    data = {"name": "Steel", "thickness_mm": [1.0, 1.0],
            "E_mpa": {"value": 200000, "status": "published", "source": "s"},
            "face_grain_angle_deg": 0.0}
    with pytest.raises(ValueError, match="invalid user material"):
        user_material(data)


def test_the_stock_travels_with_the_design():
    saved = composition_to_dict(guide())
    assert composition_to_dict(composition_from_dict(copy.deepcopy(saved))) == saved
    saved["user_materials"][0]["sheet_plies"] = 6
    with pytest.raises(ValueError, match="does not match its definition"):
        composition_from_dict(saved)


# --- Results on the source stock ---------------------------------------------------------


def test_results_show_the_status_assumption_and_limits():
    result = audit(guide())
    text = experimental_warning(result)
    for part in ("along the face grain", "Shear:", "E/G is 17", "Out of plane:", "3-ply sheet",
                 "3.5 to 4.1 mm", "Fatigue life and margin are unavailable for plywood"):
        assert part in text
    (m,) = result["user_materials"]
    assert m["experimental"] is True and m["stock_problems"] == []
    assert len(m["limitations"]) == 4
    assert m["grain_direction"].startswith("Cut the sheet with its face grain at 90°")


def test_plywood_is_checked_but_never_audit_valid():
    result = audit(guide())
    assert result["coupled_converged"] is True
    assert 0 < result["max_sum_stress_mpa"] < result["stress_ceiling_mpa"] == 31.8
    assert result["manufacturability_gate"]["passed"] is True
    assert result["badge"] == "preview-valid"
    # The same design in steel is audit-valid, so plywood alone withholds the badge.
    steel = with_material(guide(), "spring_steel")
    assert audit(steel)["badge"] == "audit-valid"


def test_stress_above_the_limit_fails():
    assert audit(guide(stroke=2.0))["badge"] == "audit-failed"


def test_force_and_stress_match_the_guided_beam_formulas():
    """Independent check on two guided blades in parallel: F = 2 E h t³ δ / L³ and
    σ = 3 E t δ / L², with L the 15 mm between the rigid bodies (20 mm blades, 2.5 mm inside
    the body at each end)."""
    comp = guide(stroke=0.02)
    blades = [m.parameters for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert [(b["thickness_mm"], b["length_mm"]) for b in blades] == [(0.5, 20.0)] * 2
    result = audit(comp)
    e, h, t, length, stroke = 10694.0, 3.6, 0.5, 15.0, 0.02
    assert result["coupled_actuation_force_n"] == pytest.approx(
        2 * e * h * t**3 * stroke / length**3, rel=0.01)
    assert result["max_bending_stress_mpa"] == pytest.approx(
        3 * e * t * stroke / length**2, rel=0.02)


# --- Outside the source stock ------------------------------------------------------------


@pytest.mark.parametrize("material,sheet,message", [
    (None, 3.0, "values are for 3.5 to 4.1 mm sheet, but the design uses 3 mm"),
    (None, 6.4, "but the design uses 6.4 mm"),
    ({"sheet_plies": 6}, 3.6, "values are for 3-ply sheet, but the sheet to be cut has 6 plies"),
])
def test_another_thickness_or_ply_count_warns_and_has_no_strength_check(material, sheet, message):
    comp = guide(edited(**material) if material else None, sheet=sheet)
    result = audit(comp)
    text = experimental_warning(result)
    assert message in text and "extrapolated" in text
    assert result["stress_ceiling_mpa"] is None and result["badge"] == "preview-valid"
    (m,) = result["user_materials"]
    assert m["stress_limit_mpa"] is None and len(m["stock_problems"]) == 1
    # The other results withhold the limit too.
    report = dynamics_fatigue_report(comp)
    assert report["material"]["yield_mpa"] is None
    assert report["user_materials"][0]["stock_problems"] == m["stock_problems"]


def test_batch_yield_is_refused_outside_the_stock():
    from flexure_designer_gen3.builder.tolerance import tolerance_analysis

    out = tolerance_analysis(guide(sheet=3.0), n_samples=3, require_gate=False)
    assert not out["ok"] and "3.5 to 4.1 mm sheet" in out["note"]


@pytest.mark.parametrize("sheet", [3.5, 4.1])
def test_sampled_sheet_outside_stock_cannot_pass_yield(sheet):
    from flexure_designer_gen3.builder.tolerance import tolerance_analysis

    # These six draws include three positive and three negative sheet offsets.
    out = tolerance_analysis(guide(sheet=sheet), seed=0, n_samples=6, require_gate=False)
    assert out["ok"] and out["n_samples"] == 6
    assert out["n_solved"] == 3
    assert out["fail_breakdown"] == {"stock": 3}
    assert out["yield_frac"] == pytest.approx(0.5)


def test_all_draws_outside_stock_preserve_failure_without_yield_estimate():
    from flexure_designer_gen3.builder.tolerance import tolerance_analysis

    # The first draw increases the sheet thickness above the upper limit.
    out = tolerance_analysis(guide(sheet=4.1), seed=0, n_samples=1, require_gate=False)
    assert not out["ok"]
    assert out["n_samples"] == 1 and out["n_solved"] == 0
    assert out["fail_breakdown"] == {"stock": 1}
    assert out.get("yield_frac") is None


def test_flexures_in_two_directions_cannot_all_follow_the_grain():
    stock = birch_4mm_3ply()
    comp = guide()
    assert flexure_directions(comp, stock.id) == [90.0]
    assert stock_problems(comp) == []
    crossed = guide(example="precision_xy")
    assert flexure_directions(crossed, stock.id) == [0.0, 90.0]
    (problem,) = stock_problems(crossed)
    assert "span more than 1°" in problem
    assert audit(crossed)["stress_ceiling_mpa"] is None


def test_face_grain_alignment_is_modulo_180_with_inclusive_one_degree_tolerance():
    m = edited(face_grain_angle_deg=90.0)
    aligned = guide(m)
    assert stock_problems(aligned) == []
    assert stock_problems(guide(edited(face_grain_angle_deg=269.0))) == []
    assert stock_problems(guide(edited(face_grain_angle_deg=-89))) == []
    (problem,) = stock_problems(guide(edited(face_grain_angle_deg=88.99)))
    assert "more than 1°" in problem


@pytest.mark.parametrize("center_first", [False, True])
@pytest.mark.parametrize("grain", [None, 90.0])
def test_grain_check_is_independent_of_module_order(center_first, grain):
    comp = guide(edited(face_grain_angle_deg=grain))
    left, right, stage = comp.modules
    blades = []
    mounts = []
    for blade, angle, mount in zip((left, right), (89.25, 90.75), comp.anchors[:2], strict=True):
        length = blade.parameters["length_mm"]
        x = blade.x_mm - length * math.cos(math.radians(angle))
        y = 25.0 - length * math.sin(math.radians(angle))
        blades.append(replace(blade, x_mm=x, y_mm=y, rotation_deg=angle))
        mounts.append(replace(mount, x_mm=x, y_mm=y))
    center = replace(left, instance_id="center_blade", x_mm=20.0, y_mm=10.0,
                     parameters={**left.parameters, "length_mm": 15.0})
    mounts.append(replace(comp.anchors[0], id="baseC", x_mm=20.0, y_mm=10.0))
    if center_first:
        blades.insert(0, center)
    else:
        blades.append(center)
    stage = replace(stage, extra_snap_points=({"id": "center", "local_x_mm": 0.0,
                                               "local_y_mm": 0.0},))
    comp = replace(comp, modules=(*blades, stage), anchors=(*mounts, *comp.anchors[2:]))
    if grain is None:
        assert stock_problems(comp)
        assert audit(comp)["stress_ceiling_mpa"] is None
    else:
        assert stock_problems(comp) == []
        assert audit(comp)["stress_ceiling_mpa"] == 31.8


@pytest.mark.parametrize("grain", [None, 90.0])
@pytest.mark.parametrize("axes", [[], [("blade", float("nan"))]])
def test_grain_needs_readable_blade_axes(monkeypatch, grain, axes):
    from flexure_designer_gen3.builder import plywood

    monkeypatch.setattr(plywood, "_blade_angles", lambda *_: axes)
    comp = guide(edited(face_grain_angle_deg=grain))
    assert "cannot be checked" in stock_problems(comp)[0]
    assert plywood.material_reports(comp)[0]["stress_limit_mpa"] is None
    assert plywood.material_reports(comp)[0]["grain_offsets_deg"] is None
    assert audit(comp)["stress_ceiling_mpa"] is None


def test_inferred_grain_wraps_and_checks_unrounded_span():
    from flexure_designer_gen3.builder.plywood import _directions

    assert _directions([179.5, 0.0, 0.5]) == [0.0]
    assert _directions([0.5, 0.0, 179.5]) == [0.0]
    assert len(_directions([0.0, 179.499, 0.5])) == 2


def test_mismatched_face_grain_withholds_strength_and_survives_save_load():
    comp = guide(edited(face_grain_angle_deg=0.0))
    result = audit(comp)
    assert result["stress_ceiling_mpa"] is None
    assert result["user_materials"][0]["stress_limit_mpa"] is None
    saved = composition_to_dict(comp)
    assert saved["user_materials"][0]["face_grain_angle_deg"] == 0.0
    loaded = composition_from_dict(copy.deepcopy(saved))
    assert audit(loaded)["stress_ceiling_mpa"] is None


@pytest.mark.parametrize("grain", [90.0, -90.0, 270.0, 450.0])
def test_face_grain_report_names_each_misaligned_precision_xy_blade(grain):
    comp = guide(edited(face_grain_angle_deg=grain), example="precision_xy")
    text = material_reports(comp)[0]["grain_direction"]
    for module in ("bTL", "bBL", "bTR", "bBR"):
        assert text.count(f"{module} (90°)") == 1
    assert "top_bA" not in text and "top_bB" not in text


def test_face_grain_offsets_include_aligned_blades_and_are_sorted():
    comp = guide(edited(face_grain_angle_deg=90.0), example="precision_xy")
    offsets = material_reports(comp)[0]["grain_offsets_deg"]
    assert list(offsets) == sorted(offsets)
    assert offsets == {"bBL": pytest.approx(90.0), "bBR": pytest.approx(90.0),
                       "bTL": pytest.approx(90.0), "bTR": pytest.approx(90.0),
                       "top_bA": pytest.approx(0.0), "top_bB": pytest.approx(0.0)}


def test_face_grain_check_preserves_module_ids_containing_namespace_separator():
    comp = guide(edited(face_grain_angle_deg=90.0))
    comp = replace(comp, modules=(replace(comp.modules[0], instance_id="left::blade"),
                                  *comp.modules[1:]))
    report = material_reports(comp)[0]
    assert report["grain_offsets_deg"] == {"left::blade": pytest.approx(0.0),
                                           "right_blade": pytest.approx(0.0)}
    assert stock_problems(comp) == []


def test_face_grain_offsets_keep_unrounded_maximum_per_blade_module(monkeypatch):
    from flexure_designer_gen3.builder import plywood

    monkeypatch.setattr(plywood, "_blade_angles", lambda *_: [
        ("pivot", 179.5), ("pivot", 15.0), ("pivot", 150.0), ("aligned", 0.0)])
    comp = guide(edited(face_grain_angle_deg=0.0))
    offsets = material_reports(comp)[0]["grain_offsets_deg"]
    assert list(offsets) == ["aligned", "pivot"]
    assert offsets == {"aligned": pytest.approx(0.0), "pivot": pytest.approx(30.0)}


@pytest.mark.parametrize("grain,offset", [(91.0, 1.0), (91.01, 1.01)])
def test_face_grain_offsets_preserve_unrounded_parallel_guide_angles(grain, offset):
    offsets = material_reports(guide(edited(face_grain_angle_deg=grain)))[0]["grain_offsets_deg"]
    assert offsets == {"left_blade": pytest.approx(offset), "right_blade": pytest.approx(offset)}


def test_unspecified_face_grain_has_no_offsets():
    comp = guide(edited(face_grain_angle_deg=None))
    assert material_reports(comp)[0]["grain_offsets_deg"] is None


def test_multiple_beam_directions_report_worst_offset_once(monkeypatch):
    from flexure_designer_gen3.builder import plywood

    axes = [("pivot", 179.5), ("pivot", 15.0), ("pivot", 150.0), ("pivot", 15.0)]
    monkeypatch.setattr(plywood, "_blade_angles", lambda *_: axes)
    comp = guide(edited(face_grain_angle_deg=0.0))
    text = material_reports(comp)[0]["grain_direction"]
    assert text.count("pivot") == 1
    assert "pivot (30°)" in text


@pytest.mark.parametrize("grain,offset", [(91.0, None), (91.01, "1.01"), (91.000001, "1.000001")])
def test_face_grain_report_checks_unrounded_angle_against_parallel_guide(grain, offset):
    text = material_reports(guide(edited(face_grain_angle_deg=grain)))[0]["grain_direction"]
    for blade in ("left_blade", "right_blade"):
        if offset is None:
            assert blade not in text
        else:
            assert f"{blade} ({offset}°)" in text


# --- Checks that plywood cannot have -----------------------------------------------------


def test_no_fatigue_life_at_a_low_stress():
    life = fatigue_life_cycles(guide(stroke=0.001), rated_stroke_mm=0.001)
    assert life["infinite"] is False and life["cycles"] is None
    assert "plywood" in life["note"]
    result = audit(guide())
    assert result["fatigue_ceiling_mpa"] is None and result["fatigue_margin_ok"] is None


def test_out_of_plane_and_plate_checks_are_unavailable():
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane

    oop = verify_out_of_plane(guide())
    assert not oop["ok"] and "plywood" in oop["error"]
    # One plywood flexure among steel ones is enough.
    comp = with_material(guide(), "spring_steel")
    first = next(i for i, m in enumerate(comp.modules) if "material" in m.parameters)
    mixed = replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "material": birch_4mm_3ply().id}) if i == first
        else m for i, m in enumerate(comp.modules)))
    assert not verify_out_of_plane(mixed)["ok"]
    assert audit(mixed)["badge"] != "audit-valid"
    payload = composition_to_dict(guide())
    modal = client.post("/api/builder/modal", json=copy.deepcopy(payload)).json()
    assert modal["ok"] is False and "plywood" in modal["note"]
    ratio = client.post("/api/builder/plate_ratio", json={"composition": payload}).json()
    assert ratio["ok"] is False and ratio["plate_ratio"] is None and "plywood" in ratio["reason"]
    assert ratio["beam_ratio"] == pytest.approx(1.0, rel=1e-3)


# --- Other results and the API -----------------------------------------------------------


def test_other_results_carry_the_experimental_status():
    import io
    import zipfile

    from flexure_designer_gen3.builder.force_curve import force_displacement_curve
    from flexure_designer_gen3.builder.measurements import capture_prediction

    comp = guide()
    notes = force_displacement_curve(comp)["notes"]
    assert any(n.startswith("EXPERIMENTAL plywood") for n in notes)
    assert capture_prediction(comp)["user_materials"][0]["experimental"] is True
    assert dynamics_fatigue_report(comp)["fidelity"].startswith("EXPERIMENTAL")
    r = client.post("/api/builder/export/3mf", json=composition_to_dict(comp))
    model = zipfile.ZipFile(io.BytesIO(r.content)).read("3D/3dmodel.model").decode()
    assert 'name="Birch plywood 4 mm, 3-ply (experimental)"' in model


def test_the_material_route_lists_the_stock():
    listing = client.get("/api/builder/materials").json()
    assert listing["plywood_stocks"] == [birch_4mm_3ply().definition()]
    (stock,) = listing["plywood_stocks"]
    r = client.post("/api/builder/materials", json=stock)
    assert r.status_code == 200 and r.json()["report"]["experimental"] is True
