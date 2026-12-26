"""Phase 5 — material library presets.

Covers:
  * The registry lookup helper (case/punctuation tolerance).
  * ``Material.from_preset()`` programmatic builder.
  * The ``material: { preset: ... }`` YAML shortcut and per-field overrides.
  * Sanity ranges on every entry in the preset table — catches typos in the
    numeric literals.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.materials import (
    MATERIAL_PRESETS,
    get_material_preset,
    list_material_presets,
)
from flexure_designer.spec import Material, load_spec


def test_get_material_preset_returns_known() -> None:
    p = get_material_preset("aluminum_6061_t6")
    assert p.name == "aluminum_6061_t6"
    assert p.young_modulus_gpa == pytest.approx(69.0)
    assert p.poisson_ratio == pytest.approx(0.33)
    assert p.yield_mpa == pytest.approx(276.0)
    assert p.density_kg_m3 == pytest.approx(2700.0)
    assert p.fatigue_endurance_mpa > 0


def test_get_material_preset_unknown_raises() -> None:
    with pytest.raises(ValueError, match="Unknown material preset"):
        get_material_preset("unobtainium")


def test_get_material_preset_case_insensitive() -> None:
    p1 = get_material_preset("Aluminum-6061-T6")
    p2 = get_material_preset("aluminum 6061 t6")
    p3 = get_material_preset("ALUMINUM_6061_T6")
    assert p1 is p2 is p3
    assert p1.name == "aluminum_6061_t6"


def test_list_material_presets_sorted() -> None:
    names = list_material_presets()
    assert names == sorted(names)
    # canonical entries we promise to ship
    for required in ("steel_4140", "aluminum_6061_t6", "titanium_ti_6al_4v", "petg"):
        assert required in names


def test_material_from_preset() -> None:
    m = Material.from_preset("steel_aisi_1018")
    assert m.name == "steel_aisi_1018"
    assert m.young_modulus_gpa == pytest.approx(200.0)
    assert m.poisson_ratio == pytest.approx(0.30)
    assert m.yield_mpa == pytest.approx(250.0)
    assert m.density_kg_m3 == pytest.approx(7850.0)
    assert m.fatigue_endurance_mpa == pytest.approx(125.0)


def test_material_from_preset_normalises_names() -> None:
    m = Material.from_preset("Steel-AISI-1018")
    assert m.name == "steel_aisi_1018"


def _spec_yaml(material_block: str) -> str:
    """Wrap a material YAML snippet into a minimal valid spec."""
    return f"""
project: {{ name: mat-test }}
units: mm
plate:
  outline: [[0,0],[80,0],[80,80],[0,80]]
  thickness: 5
  material:
{material_block}
regions:
  fixed_mount:   {{ shape: rectangle, xy: [10, 0],  size: [60, 8] }}
  moving_platform: {{ shape: rectangle, xy: [10, 72], size: [60, 8], payload_mass_g: 0 }}
  actuator_pad:  {{ shape: circle, center: [40, 68], radius: 4 }}
fab:
  method: fdm_3d_print
  min_web_thickness: 1.2
  min_cut_radius: 0.4
motion:
  intended_dof: x
  target_stroke: 1.0
  max_actuator_force_n: 5
fitness:
  parasitic_ratio_min: 50
  yield_safety_factor: 2.0
optimizer:
  population: 10
  generations: 5
"""


def test_load_spec_with_preset(tmp_path: Path) -> None:
    yaml_path = tmp_path / "preset.yaml"
    yaml_path.write_text(_spec_yaml("    preset: petg"))
    spec = load_spec(yaml_path)
    mat = spec.plate.material
    assert mat.name == "petg"
    assert mat.young_modulus_gpa == pytest.approx(2.1)
    assert mat.poisson_ratio == pytest.approx(0.40)
    assert mat.yield_mpa == pytest.approx(47.0)
    assert mat.density_kg_m3 == pytest.approx(1270.0)
    assert mat.fatigue_endurance_mpa == pytest.approx(14.0)


def test_load_spec_preset_with_override(tmp_path: Path) -> None:
    yaml_path = tmp_path / "preset_override.yaml"
    yaml_path.write_text(
        _spec_yaml(
            """
    preset: aluminum_6061_t6
    yield_mpa: 250.0
    name: aluminum_6061_destrained
"""
        )
    )
    spec = load_spec(yaml_path)
    mat = spec.plate.material
    # overrides win
    assert mat.name == "aluminum_6061_destrained"
    assert mat.yield_mpa == pytest.approx(250.0)
    # non-overridden values come from preset
    assert mat.young_modulus_gpa == pytest.approx(69.0)
    assert mat.density_kg_m3 == pytest.approx(2700.0)
    assert mat.fatigue_endurance_mpa == pytest.approx(96.0)


def test_load_spec_preset_unknown_rejected(tmp_path: Path) -> None:
    yaml_path = tmp_path / "bad_preset.yaml"
    yaml_path.write_text(_spec_yaml("    preset: not_a_real_alloy"))
    with pytest.raises(Exception, match="Unknown material preset"):
        load_spec(yaml_path)


def test_existing_material_block_still_works(tmp_path: Path) -> None:
    """No regression: a fully-explicit material block still loads."""
    yaml_path = tmp_path / "explicit.yaml"
    yaml_path.write_text(
        _spec_yaml(
            """
    name: customPolymer
    young_modulus_gpa: 1.5
    poisson_ratio: 0.42
    yield_mpa: 35.0
"""
        )
    )
    spec = load_spec(yaml_path)
    mat = spec.plate.material
    assert mat.name == "customPolymer"
    assert mat.young_modulus_gpa == pytest.approx(1.5)
    # not specified, not from a preset -> stays None
    assert mat.fatigue_endurance_mpa is None
    assert mat.density_kg_m3 is None


def test_all_presets_have_realistic_values() -> None:
    """Sanity-check every preset to catch typos in the table."""
    for key, p in MATERIAL_PRESETS.items():
        assert key == p.name, f"{key!r} key/name mismatch: {p.name!r}"
        assert 1.0 < p.young_modulus_gpa < 500.0, (
            f"{key}: young_modulus_gpa {p.young_modulus_gpa} out of range"
        )
        assert 0.0 < p.poisson_ratio < 0.5, (
            f"{key}: poisson_ratio {p.poisson_ratio} out of range"
        )
        assert 1.0 < p.yield_mpa < 2000.0, (
            f"{key}: yield_mpa {p.yield_mpa} out of range"
        )
        assert 500.0 < p.density_kg_m3 < 25000.0, (
            f"{key}: density_kg_m3 {p.density_kg_m3} out of range"
        )
        assert 0.0 < p.fatigue_endurance_mpa < p.yield_mpa, (
            f"{key}: fatigue_endurance_mpa {p.fatigue_endurance_mpa} should be "
            f"positive and below yield {p.yield_mpa}"
        )
