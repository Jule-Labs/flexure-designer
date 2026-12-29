"""Issue #22: per-property sources, missing properties, annealed 304 and SAE 1008 sheet."""

from dataclasses import replace

import pytest

from flexure_designer_gen3.builder import audit, dynamics_fatigue, materials
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import (
    MATERIALS,
    PROPERTY_NAMES,
    FatigueReference,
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
        assert record is not None
        if prop == "fatigue_50pct_mpa":  # no supported endurance value; see the reference
            assert record.status == "unknown" and record.conditions
        else:
            assert record.status in ("measured", "published", "estimated") and record.source
    entry = m.to_dict()
    assert set(entry["properties"]) == set(PROPERTY_NAMES)
    assert entry["properties"]["fatigue_50pct_mpa"]["value"] is None
    assert entry["fatigue_reference"] == m.fatigue_reference.to_dict()


def test_304_values_and_estimated_fatigue():
    m = MATERIALS["ss304_annealed"]
    assert (m.E_mpa, m.nu, m.yield_mpa, m.density_kg_m3) == (200000.0, 0.28, 205.0, 7900.0)
    # 0.35 × the 515 MPa A240 minimum tensile strength, rounded down to the MPa.
    assert m.fatigue_50pct_mpa is None
    assert m.fatigue_reference.value_mpa == 180.0
    assert pytest.approx(180.25) == 0.35 * 515
    reference = m.fatigue_basis()["reference"]
    assert reference["status"] == "estimated" and "0.35 × 515 MPa" in reference["source"]
    assert "10⁷ cycles" in reference["conditions"]
    assert m.property_source("yield_mpa").status == "published"
    assert m.thickness_mm is None  # the data sheet gives no thickness range


def test_1008_fatigue_is_tied_to_its_test_conditions():
    m = MATERIALS["sae1008_hr"]
    assert m.thickness_mm == (1.7, 4.6) and m.condition == "hot rolled"
    assert m.property_source("E_mpa").status == "estimated"  # assumed in the paper
    basis = m.fatigue_basis()
    assert basis["status"] == "unavailable" and basis["value_mpa"] is None
    reference = basis["reference"]
    assert reference["status"] == "measured" and reference["value_mpa"] == 112.0
    for words in ("112-144 MPa", "at least 2 × 10⁵ cycles", "8.2 × 10⁵ cycles",
                  "zero mean stress", "strain control", "Not an endurance limit"):
        assert words in reference["conditions"]


def test_1008_range_from_the_archive_rows():
    # (reversals 2Nf, stress amplitude in MPa) of every archive row with strain amplitude
    # 0.001 or less, SAE FD+E archive, Parker. Cycles are reversals / 2.
    rows = [
        (360000, 146), (1339999, 117), (340000, 130), (560000, 113), (540000, 121),
        (1040000, 123), (410000, 144), (720000, 128), (1640000, 128), (538000, 143),
        (545000, 136), (848600, 141), (385540, 139), (577900, 137), (437560, 137),
        (442660, 138), (391840, 143), (688520, 139), (556200, 140), (688680, 112),
        (645360, 114), (773080, 121), (626440, 121), (663320, 115), (512900, 117),
        (689820, 114), (928980, 115), (508720, 121)]
    long = [(reversals / 2, mpa) for reversals, mpa in rows if reversals / 2 >= 2e5]
    stresses = [mpa for _, mpa in long]
    assert (len(long), min(stresses), max(stresses)) == (24, 112, 144)
    assert max(cycles for cycles, _ in long) == 8.2e5
    assert MATERIALS["sae1008_hr"].fatigue_reference.value_mpa == min(stresses)


def test_older_entries_report_not_recorded():
    basis = MATERIALS["spring_steel"].fatigue_basis()
    assert basis["status"] == "estimated" and basis["value_mpa"] == 600.0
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
    with pytest.raises(ValueError, match="its conditions"):
        FatigueReference(100.0, PropertySource("measured", "x"))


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
    assert life["note"].startswith("fatigue life unavailable")
    monkeypatch.setitem(materials.MATERIALS, "spring_steel", _no_fatigue("spring_steel"))
    assert fatigue_note("spring_steel") == (
        "Fatigue life is unavailable: this material has no supported endurance value.")


@pytest.mark.parametrize("name,reference_mpa,status", [
    ("sae1008_hr", 112.0, "measured"), ("ss304_annealed", 180.0, "estimated")])
def test_reference_data_gives_no_life_below_the_quoted_stress(name, reference_mpa, status):
    """The review case on #68: 0.1 mm on the parallel guide puts the equivalent reversed
    stress below the quoted value. That value is not an endurance limit, so no life."""
    comp = materials.with_material(get_example("parallel_guide"), name)
    life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert 0 < life["equiv_reversed_mpa"] < reference_mpa
    if name == "sae1008_hr":
        assert life["equiv_reversed_mpa"] == pytest.approx(94.94, abs=0.005)
    assert life["infinite"] is False and life["cycles"] is None
    assert life["endurance_mpa"] is None
    assert life["note"].startswith("fatigue life unavailable")
    # The stresses stay usable, and the data stays visible with its conditions.
    assert life["peak_stress_mpa"] > 0
    assert life["fatigue_basis"]["status"] == "unavailable"
    reference = life["fatigue_basis"]["reference"]
    assert (reference["value_mpa"], reference["status"]) == (reference_mpa, status)
    assert reference["source"] and "cycles" in reference["conditions"]

    report = dynamics_fatigue.dynamics_fatigue_report(
        comp, rated_stroke_mm=0.1, spec={"min_fatigue_cycles": 1e5})
    assert report["checks"]["fatigue"]["pass"] is None
    assert report["checks"]["fatigue"]["reason"]

    # A caller's own endurance limit is still used.
    own = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.1, endurance_mpa=100.0)
    assert own["infinite"] is True


@pytest.mark.parametrize("name", ["sae1008_hr", "ss304_annealed"])
def test_no_life_at_any_stress_without_a_life_model(name):
    comp = materials.with_material(get_example("parallel_guide"), name)
    for stroke in (0.15, 0.25, 2.0):  # between the reference and yield, and past yield
        life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=stroke)
        assert life["cycles"] is None and life["infinite"] is False
        assert life["peak_stress_mpa"] > 0


@pytest.mark.parametrize("name", ["sae1008_hr", "ss304_annealed"])
def test_audit_keeps_the_static_check_and_leaves_fatigue_unavailable(name):
    comp = materials.with_material(get_example("parallel_guide"), name)
    comp = replace(comp, anchors=tuple(
        replace(a, max_stroke_mm=0.1) if a.role == "input" else a for a in comp.anchors))
    result = audit.audit_to_dict(audit.audit_composition(comp))
    assert result["coupled_converged"] is True
    assert result["stress_ceiling_mpa"] == MATERIALS[name].yield_mpa
    reference = MATERIALS[name].fatigue_reference
    assert 0 < result["max_sum_stress_mpa"] <= result["stress_ceiling_mpa"]
    assert result["fatigue_ceiling_mpa"] is None and result["fatigue_margin_ok"] is None
    assert not any("fatigue" in w for w in result["composition_warnings"])
    assert result["fatigue_basis"][0]["reference"]["value_mpa"] == reference.value_mpa


def test_a_prediction_record_keeps_the_stress_without_a_life():
    from flexure_designer_gen3.builder.measurements import capture_prediction

    record = capture_prediction(
        materials.with_material(get_example("parallel_guide"), "sae1008_hr"))
    assert record["predicted"]["peak_stress_mpa"] > 0
    assert record["predicted"]["fatigue_life_cycles"] is None


def test_coupon_caveat_does_not_need_an_endurance_value():
    from flexure_designer_gen3.builder.coupon import _endurance_text

    none = _endurance_text({"material": "sae1008_hr", "fatigue_endurance_mpa": None})
    assert "no supported\nendurance value for sae1008_hr" in none
    pla = _endurance_text({"material": "pla", "fatigue_endurance_mpa": 15.0})
    assert pla == ("the material registry's own PLACEHOLDER fatigue\n(endurance) strength for "
                   "pla is only 15 MPa,\nwell below that full-stroke stress. ")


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
    assert best["stock"]["material"]["fatigue_reference"]["status"] == "estimated"
    note = next(n for n in best["notes"] if n.startswith("Fatigue life is unavailable"))
    assert "For reference only: 180 MPa, an estimate" in note
    assert "For reference only: 112 MPa, measured" in fatigue_note("sae1008_hr")


# --- Mixed materials (second review on #68) ---------------------------------------------


def _mixed_guide(name, blade="left_blade", stroke=None):
    """The parallel guide in spring steel with one blade changed to ``name``."""
    comp = materials.with_material(get_example("parallel_guide"), "spring_steel")
    comp = replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "material": name})
        if m.instance_id == blade else m for m in comp.modules))
    if stroke is not None:
        comp = replace(comp, anchors=tuple(
            replace(a, max_stroke_mm=stroke) if a.role == "input" else a
            for a in comp.anchors))
    return comp


@pytest.mark.parametrize("name", ["ss304_annealed", "sae1008_hr"])
@pytest.mark.parametrize("blade", ["left_blade", "right_blade"])
def test_one_blade_without_an_endurance_value_blocks_the_life(name, blade):
    """The review case: spring steel wins the dominant-material tie, but one blade has no
    supported endurance value, so there is no life for the design."""
    comp = _mixed_guide(name, blade)
    if name == "ss304_annealed":  # the reviewed case: the tie goes to spring steel
        assert materials.dominant_material(comp) == "spring_steel"
    life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert life["infinite"] is False and life["cycles"] is None
    assert life["endurance_mpa"] is None
    # The stresses are still there.
    assert life["peak_stress_mpa"] > 0 and life["equiv_reversed_mpa"] > 0
    # The result says which flexure and which material block it.
    assert life["note"].startswith("fatigue life unavailable")
    assert name in life["note"] and blade in life["note"]
    (blocked,) = life["fatigue_unavailable"]
    assert (blocked["material"], blocked["instance_ids"]) == (name, [blade])
    assert blocked["fatigue_basis"]["status"] == "unavailable"
    assert blocked["fatigue_basis"]["reference"] == MATERIALS[name].fatigue_reference.to_dict()

    report = dynamics_fatigue.dynamics_fatigue_report(
        comp, rated_stroke_mm=0.1, spec={"min_fatigue_cycles": 1e5})
    assert report["checks"]["fatigue"]["pass"] is None
    assert report["checks"]["fatigue"]["reason"]
    assert "no fatigue-life estimate" in report["fidelity"]


@pytest.mark.parametrize("name", ["ss304_annealed", "sae1008_hr"])
def test_audit_of_a_mixed_design_names_the_blocking_flexure(name):
    result = audit.audit_to_dict(audit.audit_composition(_mixed_guide(name, stroke=0.1)))
    assert result["coupled_converged"] is True
    # The static check uses the weaker blade.
    assert result["stress_ceiling_mpa"] == MATERIALS[name].yield_mpa
    assert result["fatigue_ceiling_mpa"] is None and result["fatigue_margin_ok"] is None
    (blocked,) = result["fatigue_unavailable"]
    assert (blocked["material"], blocked["instance_ids"]) == (name, ["left_blade"])
    assert {b["material"] for b in result["fatigue_basis"]} == {name, "spring_steel"}


def test_mixed_design_with_supported_values_keeps_its_life():
    """Only a missing endurance value blocks the life; two supported values do not."""
    comp = _mixed_guide("Ti6Al4V")
    life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert life["fatigue_unavailable"] == []
    assert life["infinite"] is True or life["cycles"] is not None
    assert audit._fatigue_ceiling_mpa(comp) == MATERIALS["Ti6Al4V"].fatigue_50pct_mpa


@pytest.mark.parametrize("name,modulus,nominal_yield,xy,z", [
    ("pla", 3500.0, 50.0, "3426.9", "3064.9"),
    ("petg", 2100.0, 47.0, "2116.8", "1898.7"),
])
def test_print_references_preserve_isotropic_estimates(name, modulus, nominal_yield, xy, z):
    props = MATERIALS[name].to_dict()["properties"]
    assert props["E_mpa"]["value"] == modulus
    assert props["yield_mpa"]["value"] == nominal_yield
    for record in (props["E_mpa"], props["yield_mpa"]):
        assert record["status"] == "estimated"
        assert "PolyLite" in record["source"] and "wiki.polymaker.com" in record["source"]
        assert "X-Y" in record["conditions"] and "Z" in record["conditions"]
    assert xy in props["E_mpa"]["conditions"] and z in props["E_mpa"]["conditions"]
    strength = props["yield_mpa"]["conditions"].lower()
    assert "tensile strength" in strength and "yield" in strength


@pytest.mark.parametrize("name,limit", [("pla", 15.0), ("petg", 14.0)])
def test_print_margin_keeps_placeholder_basis_and_warns_once(name, limit):
    comp = materials.with_material(get_example("parallel_guide"), name)
    comp = replace(comp, anchors=tuple(
        replace(a, max_stroke_mm=0.1) if a.role == "input" else a for a in comp.anchors))
    result = audit.audit_to_dict(audit.audit_composition(comp))
    assert result["fatigue_ceiling_mpa"] == limit
    assert result["fatigue_margin_ok"] is True
    basis, = result["fatigue_basis"]
    assert basis["status"] == "estimated" and "placeholder" in basis["source"]
    assert "orientation unspecified" in basis["conditions"]
    warning, = [w for w in result["composition_warnings"] if "creep" in w]
    assert name.upper() in warning and "orientation" in warning
    assert "stress relaxation" in warning and "placeholder" in warning


def test_print_warning_checks_each_blade_and_skips_steel():
    for name in ("pla", "spring_steel"):
        result = audit.audit_composition(_mixed_guide(name, blade="right_blade"))
        warnings = [w for w in result.composition_warnings if "creep" in w]
        if name == "pla":
            assert len(warnings) == 1 and "PLA" in warnings[0]
        else:
            assert not warnings


@pytest.mark.parametrize("name", ["pla", "petg", "mixed"])
@pytest.mark.parametrize("stroke", [0.1, 2.0])
def test_placeholder_fatigue_is_screening_only(name, stroke):
    comp = (_mixed_guide("petg") if name == "mixed"
            else materials.with_material(get_example("parallel_guide"), name))
    report = dynamics_fatigue.dynamics_fatigue_report(
        comp, rated_stroke_mm=stroke, spec={"min_fatigue_cycles": 1000})
    check = report["checks"]["fatigue"]
    assert check["pass"] is None
    assert "placeholder" in check["reason"]
    assert "placeholder" in report["fidelity"]
    assert check["cycles"] == report["fatigue"]["cycles"]
    assert check["infinite"] or check["cycles"] is not None


def test_placeholder_report_preserves_static_yield_warning():
    comp = materials.with_material(get_example("parallel_guide"), "pla")
    report = dynamics_fatigue.dynamics_fatigue_report(
        comp, rated_stroke_mm=20.0, cycle_ratio_R=0.0,
        spec={"min_fatigue_cycles": 1e5})
    check = report["checks"]["fatigue"]
    assert check["pass"] is None
    assert "PLA fatigue data are placeholders" in check["reason"]
    assert "mean stress ≥ yield — static failure regime" in check["reason"]
    assert report["fatigue"]["mean_stress_mpa"] >= report["fatigue"]["yield_mpa"]


def test_supported_steel_fatigue_report_still_assesses_pass():
    comp = materials.with_material(get_example("parallel_guide"), "spring_steel")
    report = dynamics_fatigue.dynamics_fatigue_report(
        comp, rated_stroke_mm=0.1, spec={"min_fatigue_cycles": 1000})
    assert report["checks"]["fatigue"]["pass"] is True


def test_mixed_fatigue_uses_weakest_anchors():
    comp = _mixed_guide("petg", "left_blade")
    life = dynamics_fatigue.fatigue_life_cycles(comp, rated_stroke_mm=0.1)
    assert life["material"] == "mixed"
    assert life["yield_mpa"] == MATERIALS["petg"].yield_mpa
    assert life["endurance_mpa"] == MATERIALS["petg"].fatigue_50pct_mpa
    assert {row["material"] for row in life["fatigue_bases"]} == {"spring_steel", "petg"}


@pytest.mark.parametrize("key", ["Al6061T6", "Ti6Al4V", "PEEK", "spring_steel"])
def test_estimated_anchors_have_conditions(key):
    basis = MATERIALS[key].fatigue_basis()
    assert basis["status"] == "estimated" and basis["source"] and basis["conditions"]
