"""Issue #22: per-property sources, missing properties, annealed 304 and SAE 1008 sheet."""

import pytest

from flexure_designer_gen3.builder import audit, dynamics_fatigue, materials
from flexure_designer_gen3.builder.materials import (
    MATERIALS,
    PROPERTY_NAMES,
    Material,
    PropertySource,
)
from flexure_designer_gen3.builder.studio import Brief, fatigue_note, search


@pytest.mark.parametrize("name", ["ss304_annealed", "sae1008_hr"])
def test_new_entries_record_every_property(name):
    m = MATERIALS[name]
    assert m.grade and m.condition
    for prop in PROPERTY_NAMES:
        record = m.property_source(prop)
        assert record is not None and record.status in ("measured", "published", "estimated")
        assert record.source
    entry = m.to_dict()
    assert set(entry["properties"]) == set(PROPERTY_NAMES)


def test_304_values_and_estimated_fatigue():
    m = MATERIALS["ss304_annealed"]
    assert (m.E_mpa, m.nu, m.yield_mpa, m.density_kg_m3) == (200000.0, 0.28, 205.0, 7900.0)
    # 0.35 × the 515 MPa A240 minimum tensile strength, rounded down to the MPa.
    assert m.fatigue_50pct_mpa == 180.0
    assert pytest.approx(180.25) == 0.35 * 515
    basis = m.fatigue_basis()
    assert basis["status"] == "estimated" and "0.35 × 515 MPa" in basis["source"]
    assert "10⁷ cycles" in basis["conditions"]
    assert m.property_source("yield_mpa").status == "published"
    assert m.thickness_mm is None  # the data sheet gives no thickness range


def test_1008_fatigue_is_tied_to_its_test_conditions():
    m = MATERIALS["sae1008_hr"]
    assert m.thickness_mm == (1.7, 4.6) and m.condition == "hot rolled"
    assert m.property_source("E_mpa").status == "estimated"  # assumed in the paper
    basis = m.fatigue_basis()
    assert basis["status"] == "measured" and basis["value_mpa"] == 112.0
    for words in ("8.2 × 10⁵ cycles", "zero mean stress", "strain control",
                  "Not an endurance limit"):
        assert words in basis["conditions"]


def test_older_entries_report_not_recorded():
    basis = MATERIALS["spring_steel"].fatigue_basis()
    assert basis["status"] == "not recorded" and basis["value_mpa"] == 750.0
    assert MATERIALS["spring_steel"].to_dict()["properties"]["E_mpa"] == {
        "value": 200000.0, "status": "not recorded"}


def _no_fatigue(name="test_no_fatigue"):
    return Material(name, 200000.0, 0.3, 300.0, None, 7850.0, False, "test entry",
                    provenance={"fatigue_50pct_mpa": PropertySource("unknown", "")})


def test_registry_accepts_a_missing_fatigue_value_only_when_marked():
    assert _no_fatigue().fatigue_basis()["status"] == "unavailable"
    with pytest.raises(ValueError, match="mark a missing fatigue value"):
        Material("x", 1.0, 0.3, 1.0, None, 1.0, False, "")
    with pytest.raises(ValueError, match="needs a known status"):
        Material("x", 1.0, 0.3, 1.0, 5.0, 1.0, False, "",
                 provenance={"fatigue_50pct_mpa": PropertySource("unknown", "")})
    with pytest.raises(ValueError, match="needs a source"):
        PropertySource("published", " ")
    with pytest.raises(ValueError, match="unknown property status"):
        PropertySource("typical", "x")


def test_missing_fatigue_reads_as_unavailable(monkeypatch):
    from flexure_designer_gen3.builder.recipes import build_lever

    monkeypatch.setitem(materials.MATERIALS, "test_no_fatigue", _no_fatigue())
    lever = build_lever({"input_arm_mm": 5.0, "output_arm_mm": 20.0, "hinge_len_mm": 6.0,
                         "hinge_t_mm": 0.5})
    comp = materials.with_material(lever, "test_no_fatigue")
    assert audit._fatigue_ceiling_mpa(comp) is None
    assert audit.fatigue_basis(comp)[0]["status"] == "unavailable"
    life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.5)
    assert life["cycles"] is None and not life["infinite"]
    assert life["note"].startswith("fatigue unavailable")
    monkeypatch.setitem(materials.MATERIALS, "spring_steel", _no_fatigue("spring_steel"))
    assert fatigue_note("spring_steel").startswith("Fatigue is unavailable")


def test_point_design_labels_the_304_fatigue_estimate():
    assert fatigue_note("spring_steel") is None
    spec = Brief(
        kind="auto", axis="y", width=150.0, height=90.0, stroke=1.0, ratio=1.0, tolerance=5.0,
        max_force=1000.0, min_cross=1.0, min_z=1.0, max_drift=5.0, max_stress=205.0,
        material_id="ss304_annealed", process="laser", stock_depth_mm=3.0,
        points={"a": {"x": 100.0, "y": 65.0}, "b": {"x": 100.0, "y": 25.0},
                "input": {"x": 70.0, "y": 45.0}, "output": {"x": 125.0, "y": 45.0}})
    best = search(spec)["candidates"][0]
    assert best["stock"]["E_mpa"] == 200000.0
    fatigue = best["stock"]["material"]["properties"]["fatigue_50pct_mpa"]
    assert fatigue["status"] == "estimated"
    assert any(n.startswith("The material's fatigue strength, 180 MPa, is an estimate")
               for n in best["notes"])
