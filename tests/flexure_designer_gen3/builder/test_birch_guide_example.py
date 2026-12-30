"""Check the portable experimental birch guide against the guided-beam estimate."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.plywood import birch_4mm_3ply


def test_birch_guide_project():
    path = Path(__file__).resolve().parents[3] / "examples/plywood-parallel-guide-4mm.flexure.json"
    project = json.loads(path.read_text(encoding="utf-8"))
    design = project["designs"][project["active"]]
    assert project["units"] == "mm" and design["route"] == "/builder"
    data = design["data"]
    settings = data["settings"]["analysis"]
    assert settings["fields"]["fab-technique"] == "slot_plate_laser"
    assert settings["realizedProcess"] == "laser"
    saved = data["composition"]
    stock = birch_4mm_3ply()
    assert saved["user_materials"] == [stock.definition()]
    comp = composition_from_dict(saved)
    assert composition_to_dict(comp) == saved
    blades = [m.parameters for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert len(blades) == 2
    for blade in blades:
        assert blade["material"] == stock.id
        assert blade["out_of_plane_thickness_mm"] == 3.6

    result = audit_to_dict(audit_composition(comp, process=settings["realizedProcess"]))
    material, = result["user_materials"]
    assert material["experimental"] and not material["stock_problems"]
    assert "90°" in material["grain_direction"]
    assert result["badge"] == "preview-valid"
    assert result["coupled_stroke_matched"] and result["declared_input_stroke_mm"] == 1
    # Two 90 mm guided leaves in parallel, F = 2 E h t³ δ / L³.
    force = 2 * 10694 * 3.6 * 2**3 * 1 / 90**3
    assert result["coupled_actuation_force_n"] == pytest.approx(force, rel=0.01)
    assert result["max_sum_stress_mpa"] == pytest.approx(8.03, abs=0.01)
