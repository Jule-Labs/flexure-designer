"""Issue #45, stage 1: user-defined materials with per-property sources.

The numbers here are round test values, not data for a real material.
"""

import copy
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder import user_materials
from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.dynamics_fatigue import (
    dynamics_fatigue_report,
    fatigue_life_cycles,
    resonance_hz,
)
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import (
    MATERIALS,
    density_for_composition,
    material_props,
    user_plate_material,
    with_material,
)
from flexure_designer_gen3.builder.user_materials import user_material
from flexure_designer_gen3.server import app

client = TestClient(app)


def prop(value, status="estimated", source="test value", conditions=""):
    return {"value": value, "status": status, "source": source, "conditions": conditions}


def definition(**changes):
    """A stand-in sheet. Pass ``key=None`` to leave a property out."""
    data = {
        "name": "Test sheet", "stock": "one test lot", "thickness_mm": [3.0, 3.0],
        "E_mpa": prop(10000.0, "published", "test source, p. 1"),
        "nu": prop(0.3), "strain_limit_percent": prop(0.5, "measured", "test coupons"),
        "density_kg_m3": prop(700.0),
        "fatigue_mpa": prop(20.0, "measured", "test coupons", "1e5 cycles, R = -1"),
        **changes,
    }
    return {k: v for k, v in data.items() if v is not None}


def guide(material, stroke=0.1):
    """The parallel-guide example in ``material`` at a small stroke."""
    comp = with_material(get_example("parallel_guide"), material)
    return replace(comp, anchors=tuple(
        replace(a, max_stroke_mm=stroke) if a.role == "input" else a for a in comp.anchors))


def user_guide(stroke=0.1, **changes):
    return guide(user_material(definition(**changes)).id, stroke)


# --- Definition ------------------------------------------------------------------------


def test_id_is_fixed_by_the_values():
    a = user_material(definition())
    assert a.id == user_material(definition()).id
    assert a.id.startswith("user-test-sheet-")
    # The same name with other values, or another source, is another material.
    assert user_material(definition(E_mpa=prop(9000.0))).id != a.id
    assert user_material(definition(nu=prop(0.3, source="other"))).id != a.id
    assert material_props(a.id).E_mpa == 10000.0


@pytest.mark.parametrize("changes,message", [
    ({"E_mpa": None}, "E_mpa"),
    ({"name": " "}, "name"),
    ({"E_mpa": prop(0.0)}, "greater than 0"),
    ({"E_mpa": prop(float("nan"))}, "finite"),
    ({"E_mpa": prop("10000")}, "valid number"),
    ({"E_mpa": prop(1e4, source=" ")}, "source"),
    ({"E_mpa": prop(1e4, status="unknown")}, "status"),
    ({"nu": prop(0.5)}, "below 0.5"),
    ({"yield_mpa": prop(50.0)}, "not both"),
    ({"strain_limit_percent": prop(101.0)}, "percent"),
    ({"fatigue_mpa": prop(20.0)}, "conditions"),
    ({"thickness_mm": [4.0, 3.0]}, "thickness"),
    ({"youngs": 3}, "youngs"),
])
def test_invalid_definitions_are_refused(changes, message):
    with pytest.raises(ValueError, match="invalid user material") as exc:
        user_material(definition(**changes))
    assert message in str(exc.value)


def test_strain_limit_becomes_a_stress_limit_with_its_derivation():
    m = user_material(definition())
    assert m.strength_mpa == pytest.approx(50.0)  # 10 000 MPa × 0.5 %
    assert "E × strain limit" in m.strength_basis and "measured" in m.strength_basis
    y = user_material(definition(strain_limit_percent=None, yield_mpa=prop(42.0)))
    assert y.strength_mpa == 42.0 and y.strength_basis.startswith("yield stress, estimated")


def test_missing_properties_are_unknown_not_filled_in():
    m = user_material(definition(nu=None, density_kg_m3=None, strain_limit_percent=None,
                                 fatigue_mpa=None))
    props = material_props(m.id)
    assert (props.nu, props.yield_mpa, props.density_kg_m3) == (None, None, None)
    report = m.report()
    assert report["properties"]["nu"] == {"value": None, "status": "unknown"}
    assert len(report["unavailable"]) == 4


# --- The definition travels with the design --------------------------------------------


def test_round_trip_does_not_need_this_process(monkeypatch):
    comp = user_guide()
    saved = composition_to_dict(comp)
    assert [d["name"] for d in saved["user_materials"]] == ["Test sheet"]
    monkeypatch.setattr(user_materials, "_KNOWN", {})  # another process or a restart
    again = composition_from_dict(copy.deepcopy(saved))
    assert composition_to_dict(again) == saved
    assert audit_to_dict(audit_composition(again))["stress_ceiling_mpa"] == pytest.approx(50.0)


def test_registry_designs_keep_their_saved_form():
    assert "user_materials" not in composition_to_dict(get_example("parallel_guide"))


def test_edited_or_missing_definitions_are_refused():
    saved = composition_to_dict(user_guide())
    edited = copy.deepcopy(saved)
    edited["user_materials"][0]["E_mpa"]["value"] = 20000.0
    with pytest.raises(ValueError, match="does not match its definition"):
        composition_from_dict(edited)
    # Refused even though this process has seen the definition.
    with pytest.raises(ValueError, match="no definition in user_materials"):
        composition_from_dict({k: v for k, v in saved.items() if k != "user_materials"})
    with pytest.raises(ValueError, match="needs its id"):
        composition_from_dict({**saved, "user_materials": [definition()]})
    r = client.post("/api/builder/validate", json=edited)
    assert r.status_code == 400 and "does not match" in r.json()["detail"]


def test_an_unknown_user_material_never_reads_as_steel():
    with pytest.raises(ValueError, match="no definition loaded"):
        material_props("user-nothing-000000000000")
    with pytest.raises(ValueError, match="Unknown material"):
        with_material(get_example("parallel_guide"), "user-nothing-000000000000")


# --- Results ---------------------------------------------------------------------------


def test_force_scales_with_E_and_motion_does_not():
    """An independent check: at an imposed stroke with one linear E, the shape is the same
    and force and stress scale with E."""
    user = audit_to_dict(audit_composition(user_guide(), match_stroke=True))
    steel = audit_to_dict(audit_composition(guide("spring_steel"), match_stroke=True))
    scale = 10000.0 / MATERIALS["spring_steel"].E_mpa
    for key in ("coupled_actuation_force_n", "max_sum_stress_mpa"):
        assert user[key] == pytest.approx(steel[key] * scale, rel=1e-3)
    assert user["coupled_amplification"] == pytest.approx(steel["coupled_amplification"], rel=1e-3)


def test_audit_flags_the_material_and_uses_its_limit():
    result = audit_to_dict(audit_composition(user_guide()))
    assert result["badge"] == "audit-valid"
    assert result["stress_ceiling_mpa"] == pytest.approx(50.0)
    (m,) = result["user_materials"]
    assert m["user_supplied"] is True
    assert m["properties"]["E_mpa"] == prop(10000.0, "published", "test source, p. 1")
    warning = next(w for w in result["composition_warnings"] if w.startswith("User-supplied"))
    assert "not checked" in warning and "isotropic" in warning
    assert audit_to_dict(audit_composition(guide("spring_steel")))["user_materials"] == []


def test_audit_fails_above_the_user_limit():
    weak = user_guide(strain_limit_percent=prop(0.001))
    assert audit_to_dict(audit_composition(weak))["badge"] == "audit-failed"


def test_without_strength_the_motion_stands_but_is_not_audit_valid():
    result = audit_to_dict(audit_composition(user_guide(strain_limit_percent=None)))
    assert result["coupled_converged"] is True and result["max_sum_stress_mpa"] > 0
    assert result["stress_ceiling_mpa"] is None
    assert result["badge"] == "preview-valid"
    assert any("Strength is unavailable" in w for w in result["composition_warnings"])


def test_fatigue_data_is_shown_but_gives_no_life_or_margin():
    """As reviewed on #68: a stress below the quoted value is not infinite life."""
    comp = user_guide()
    life = fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert 0 < life["alt_stress_mpa"] < 20.0
    assert life["infinite"] is False and life["cycles"] is None
    assert life["endurance_mpa"] is None and "unavailable" in life["note"]
    report = dynamics_fatigue_report(comp, spec={"min_fatigue_cycles": 1e5})
    assert report["checks"]["fatigue"]["pass"] is None
    assert report["checks"]["fatigue"]["reason"]
    audit = audit_to_dict(audit_composition(comp))
    assert audit["fatigue_ceiling_mpa"] is None and audit["fatigue_margin_ok"] is None
    assert any("For reference only: 20 MPa, measured (1e5 cycles, R = -1)" in w
               for w in audit["composition_warnings"])


@pytest.mark.parametrize("fatigue", [None, prop(20.0, "measured", "test coupons", "1e5 cycles")])
def test_one_user_material_blade_blocks_the_life_and_is_named(fatigue):
    """Second review on #68, for user materials: a spring-steel guide with one blade in a
    user material has no life and no fatigue margin, and the result names that blade,
    with or without user fatigue data."""
    sheet = user_material(definition(fatigue_mpa=fatigue))
    comp = guide("spring_steel")
    comp = replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "material": sheet.id})
        if m.instance_id == "left_blade" else m for m in comp.modules))
    life = fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert life["infinite"] is False and life["cycles"] is None
    assert life["endurance_mpa"] is None and life["peak_stress_mpa"] > 0
    assert "left_blade" in life["note"] and sheet.id in life["note"]
    (blocked,) = life["fatigue_unavailable"]
    assert (blocked["material"], blocked["instance_ids"]) == (sheet.id, ["left_blade"])
    assert blocked["user_supplied"] is True
    report = dynamics_fatigue_report(comp, spec={"min_fatigue_cycles": 1e5})
    assert report["checks"]["fatigue"]["pass"] is None
    assert report["checks"]["fatigue"]["reason"]
    audit = audit_to_dict(audit_composition(comp))
    assert audit["fatigue_ceiling_mpa"] is None and audit["fatigue_margin_ok"] is None
    assert [b["instance_ids"] for b in audit["fatigue_unavailable"]] == [["left_blade"]]


def test_frequency_uses_the_given_density_or_is_unavailable():
    comp = user_guide()
    assert density_for_composition(comp) == 700.0
    assert resonance_hz(comp, payload_kg=0.0) == pytest.approx(
        resonance_hz(comp, payload_kg=0.0, density_kg_m3=700.0))
    bare = user_guide(density_kg_m3=None)
    assert resonance_hz(bare) is None
    assert dynamics_fatigue_report(bare)["resonance_hz"] is None
    with pytest.raises(ValueError, match="no density"):
        density_for_composition(bare)


def test_out_of_plane_needs_poisson_and_density():
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane

    full = verify_out_of_plane(user_guide())
    assert full["ok"] and full["nu_used"] == 0.3 and full["density_kg_m3_used"] == 700.0
    no_density = verify_out_of_plane(user_guide(density_kg_m3=None))
    assert no_density["ok"] and no_density["oop_min_mode_hz"] is None
    assert no_density["oop_stiffness_n_per_mm"] == pytest.approx(full["oop_stiffness_n_per_mm"])
    no_nu = verify_out_of_plane(user_guide(nu=None))
    assert not no_nu["ok"] and "Poisson" in no_nu["error"]


def test_blade_proxy_uses_the_user_modulus():
    from flexure_designer_gen3.builder.out_of_plane import blade_out_of_plane_report

    blade = {"length_mm": 30.0, "thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0}
    user = blade_out_of_plane_report({**blade, "material": user_material(definition()).id})
    assert user["E_mpa"] == 10000.0


def test_plate_solves_get_the_user_material():
    plate = user_plate_material(user_guide())
    assert (plate.E_mpa, plate.poisson_ratio) == (10000.0, 0.3)
    assert user_plate_material(guide("spring_steel")) is None
    with pytest.raises(ValueError, match="Poisson"):
        user_plate_material(user_guide(nu=None))


def test_warns_about_another_thickness_and_mixed_materials():
    warnings = audit_composition(user_guide(thickness_mm=[4.0, 4.0])).composition_warnings
    assert any("values are for 4 mm sheet, but the design uses 3 mm" in w for w in warnings)
    comp = user_guide()
    first = next(i for i, m in enumerate(comp.modules) if "material" in m.parameters)
    mixed = replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "material": "spring_steel"}) if i == first else m
        for i, m in enumerate(comp.modules)))
    assert any("more than one material" in w
               for w in audit_composition(mixed).composition_warnings)


def test_preview_colours_use_the_user_limit():
    from flexure_designer_gen3.builder.drive_path import compute_drive_path
    from flexure_designer_gen3.builder.fe_preview import fe_preview

    assert fe_preview(user_guide(), 0.1)["stress_ref"]["yield_mpa"] == pytest.approx(50.0)
    assert fe_preview(user_guide(strain_limit_percent=None), 0.1)["stress_ref"]["yield_mpa"] is None
    assert fe_preview(guide("pla"), 0.1)["stress_ref"]["yield_mpa"] == 1500.0  # unchanged
    assert compute_drive_path(user_guide())["yield_mpa"] == pytest.approx(50.0)


def test_batch_yield_is_capped_by_the_user_strength():
    from flexure_designer_gen3.builder.tolerance import tolerance_analysis

    def run(comp):
        return tolerance_analysis(comp, n_samples=3, require_gate=False,
                                  spec={"max_stress_mpa": 1500.0, "require_gate_pass": False})

    assert run(user_guide())["spec"]["max_stress_mpa"] == pytest.approx(50.0)
    unknown = run(user_guide(strain_limit_percent=None))
    assert not unknown["ok"] and "strength unavailable" in unknown["note"]
    assert run(guide("spring_steel"))["spec"]["max_stress_mpa"] == 1500.0


def test_a_prediction_record_keeps_the_sources():
    from flexure_designer_gen3.builder.measurements import capture_prediction

    record = capture_prediction(user_guide(density_kg_m3=None))
    assert record["user_materials"][0]["properties"]["E_mpa"]["source"] == "test source, p. 1"
    assert record["density_kg_m3"] is None and record["predicted"]["resonance_hz"] is None
    assert record["predicted"]["input_stiffness_n_per_mm"] > 0
    assert "user_materials" not in capture_prediction(guide("spring_steel"))


# --- API -------------------------------------------------------------------------------


def test_material_routes():
    listing = client.get("/api/builder/materials").json()
    assert {m["id"] for m in listing["materials"]} == set(MATERIALS)
    assert "notch_hinge" in listing["compliant_module_ids"]
    r = client.post("/api/builder/materials", json=definition())
    assert r.status_code == 200
    body = r.json()
    assert body["definition"]["id"] == body["report"]["id"] == user_material(definition()).id
    assert body["report"]["stress_limit_mpa"] == pytest.approx(50.0)
    # A stored definition is accepted as it is.
    assert client.post("/api/builder/materials", json=body["definition"]).json() == body
    bad = client.post("/api/builder/materials", json=definition(E_mpa=None))
    assert bad.status_code == 422 and "E_mpa" in bad.json()["detail"]


def test_exports_name_the_material_as_user_supplied():
    import io
    import zipfile

    payload = composition_to_dict(user_guide())
    r = client.post("/api/builder/export/3mf", json=payload)
    assert r.status_code == 200
    model = zipfile.ZipFile(io.BytesIO(r.content)).read("3D/3dmodel.model").decode()
    assert 'name="Test sheet (user-supplied)"' in model
    r = client.post("/api/builder/export/stl", json=payload)
    assert "user-test-sheet-" in r.headers["content-disposition"]


def test_modal_route_refuses_to_use_steel_defaults():
    for missing, word in (("density_kg_m3", "density"), ("nu", "Poisson")):
        payload = composition_to_dict(user_guide(**{missing: None}))
        body = client.post("/api/builder/modal", json=payload).json()
        assert body["ok"] is False and word in body["note"]


def test_modal_route_passes_the_user_values(monkeypatch):
    from flexure_designer_gen3.builder import modal_realized

    seen = {}

    def fake(comp, payload_kg, **kw):
        seen.update(kw)
        raise RuntimeError("stop before meshing")

    from flexure_designer_gen3.server import _solve_modal

    monkeypatch.setattr(modal_realized, "verify_modal", fake)
    _solve_modal(composition_to_dict(user_guide()))
    assert seen["density_kg_m3"] == 700.0 and seen["material"].E_mpa == 10000.0
    _solve_modal(composition_to_dict(guide("spring_steel")))
    assert seen["density_kg_m3"] == 7850.0 and seen["material"] is None


def test_isolated_blade_requires_known_strength():
    from flexure_designer_gen3.builder.modules.fixed_guided_blade import _audit

    name = user_material(definition(strain_limit_percent=None)).id
    result = _audit({"material": name}, target_output_stroke_mm=0.01)
    assert result["converged"] and not result["ok"]
    assert result["stress_ceiling_mpa"] is None
    assert "strength unavailable" in result["failure_reason"]
