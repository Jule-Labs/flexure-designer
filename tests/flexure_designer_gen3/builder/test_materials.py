"""Tests for print materials, density mappings, and material selection."""
import copy

import pytest
from flexure_designer_gen3.builder.materials import (
    MATERIALS, MATERIAL_DENSITY_KG_M3, COMPLIANT_MODULE_IDS, dominant_material,
    density_for_composition, with_material,
)
from flexure_designer_gen3.builder.examples import get_example


def test_print_materials_registered():
    """Verify PLA and PETG are registered with correct E moduli."""
    assert MATERIALS["pla"].E_mpa == pytest.approx(3500.0)
    assert MATERIALS["petg"].E_mpa == pytest.approx(2100.0)


def test_density_map_matches_single_registry():
    """Task 2 (one material registry): the blade modules no longer keep their
    own copies of the material table (fixed_guided_blade/fixed_fixed_blade
    used to each hand-carry a `_MATERIALS` dict that could drift out of sync
    with each other); MATERIALS in materials.py is now the ONLY table, and
    MATERIAL_DENSITY_KG_M3 is fully derived from it rather than hand-maintained."""
    from flexure_designer_gen3.builder.modules import fixed_fixed_blade, fixed_guided_blade

    assert not hasattr(fixed_guided_blade, "_MATERIALS")
    assert not hasattr(fixed_fixed_blade, "_MATERIALS")
    for name, mat in MATERIALS.items():
        assert MATERIAL_DENSITY_KG_M3[name] == mat.density_kg_m3


def test_with_material_switches_and_solves():
    """Verify with_material mutates modules and reflects in lowered model."""
    # get_example returns the module-level singleton; with_material mutates
    # in place, so copy to avoid tagging the shared example PLA process-wide.
    comp = copy.deepcopy(get_example("parallel_guide"))
    comp = with_material(comp, "pla")
    mats = {m.parameters.get("material") for m in comp.modules
            if "material" in (m.parameters or {}) or m.module_id == "fixed_guided_blade"}
    assert mats == {"pla"}
    assert density_for_composition(comp) == pytest.approx(1240.0)
    # The lowered model must reflect PLA E (~57x softer than steel).
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    lo = lower_composition_to_model(comp)
    blade_E = [e.E_mpa for e in lo.model.elements if e.family != "rigid_stub"]
    assert all(e == pytest.approx(3500.0) for e in blade_E)
    assert len(blade_E) > 0  # Ensure we actually checked some elements


def test_with_material_unknown_raises():
    """Verify with_material raises ValueError for unknown material names."""
    comp = get_example("parallel_guide")
    with pytest.raises(ValueError):
        with_material(comp, "unobtainium")


def test_with_material_tags_notch_hinge():
    """Task 2 (one material registry): notch_hinge is now a COMPLIANT_MODULE_IDS
    member (it reads E from the registry via material_E_mpa instead of hardcoding
    _E_MPA = 200_000.0), so with_material must tag it like any other compliant
    primitive. This reverses the pre-registry behavior where notch_hinge was
    excluded because it had no way to act on a "material" parameter."""
    comp = get_example("flexure_pivot")
    assert "notch_hinge" in COMPLIANT_MODULE_IDS
    orig_hinge_modules = [m for m in comp.modules if m.module_id == "notch_hinge"]
    assert orig_hinge_modules, "flexure_pivot example must contain a notch_hinge module"

    result = with_material(comp, "pla")

    # Assert on the RETURNED composition (the no-mutation contract: the
    # input is never touched, so callers must use the return value).
    result_hinge_modules = [m for m in result.modules if m.module_id == "notch_hinge"]
    assert result_hinge_modules
    for hinge in result_hinge_modules:
        assert hinge.parameters.get("material") == "pla"

    # The input composition's hinge modules must still be untouched
    # (no-mutation contract: with_material never edits its input).
    for hinge in orig_hinge_modules:
        assert "material" not in (hinge.parameters or {})


def test_with_material_does_not_mutate_input():
    """New no-mutation contract: with_material must return a deep copy and
    leave the input composition's blade modules untouched (no "material" key
    added to the original)."""
    comp = get_example("parallel_guide")
    blade_modules = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert blade_modules, "parallel_guide example must contain fixed_guided_blade modules"
    for blade in blade_modules:
        assert "material" not in (blade.parameters or {})

    result = with_material(comp, "pla")

    # The returned copy is tagged...
    result_blades = [m for m in result.modules if m.module_id == "fixed_guided_blade"]
    assert result_blades
    for blade in result_blades:
        assert blade.parameters.get("material") == "pla"

    # ...but the original input composition's modules are NOT.
    for blade in blade_modules:
        assert "material" not in (blade.parameters or {})

    # And the returned composition must be a distinct object from the input.
    assert result is not comp


def test_dominant_material_tie_break_deterministic():
    """A 1-1 material tie must resolve deterministically to the
    lexicographically-smallest material name, rather than depending on
    nondeterministic set/dict iteration order (Codex #3)."""
    comp = copy.deepcopy(get_example("parallel_guide"))
    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert len(blades) == 2, "test assumes exactly 2 blade modules to construct a 1-1 tie"

    # Tag directly via the parameters dict to construct an exact 1-1 tie.
    blades[0].parameters["material"] = "pla"
    blades[1].parameters["material"] = "petg"

    # "petg" < "pla" lexicographically -- must win regardless of encounter order.
    assert dominant_material(comp) == "petg"

    # Swap tagging order; result must be unchanged (order-independent).
    blades[0].parameters["material"], blades[1].parameters["material"] = (
        blades[1].parameters["material"], blades[0].parameters["material"]
    )
    assert dominant_material(comp) == "petg"


def test_with_material_string_param_survives_serialization_boundary():
    """Final-review Important: `_module_from_dict` used to coerce EVERY parameter to
    float, which crashed with `ValueError: could not convert string to float: 'pla'` on
    the string `material` param `with_material` writes -- e.g. POSTing a PLA composition
    to /api/builder/measurements/capture. Round-trip a materialed composition through the
    same to_dict/from_dict path the server uses and check the lowered model still sees
    PLA's E (not steel's, and not a crash)."""
    from flexure_designer_gen3.builder.composition import (
        composition_from_dict, composition_to_dict,
    )
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.builder.serpentine import build_serpentine

    comp = with_material(build_serpentine(None), "pla")
    d = composition_to_dict(comp)
    # the "material" parameter must round-trip as the STRING "pla", not crash / coerce to float.
    material_params = [m["parameters"].get("material") for m in d["modules"]
                        if "material" in m["parameters"]]
    assert material_params, "expected at least one module tagged with a material parameter"
    assert all(v == "pla" for v in material_params)

    roundtripped = composition_from_dict(d)  # the server's `_builder_comp_from_dict` path
    lo = lower_composition_to_model(roundtripped)
    blade_E = [e.E_mpa for e in lo.model.elements if e.family != "rigid_stub"]
    assert blade_E
    assert all(e == pytest.approx(3500.0) for e in blade_E)


def test_out_of_plane_material_e_includes_print_materials():
    """out_of_plane._MATERIAL_E must be derived from the live materials
    registry, not a stale hand-copied dict, so pla/petg are present."""
    from flexure_designer_gen3.builder import out_of_plane

    assert out_of_plane._MATERIAL_E["pla"] == pytest.approx(3500.0)
    assert out_of_plane._MATERIAL_E["petg"] == pytest.approx(2100.0)


def test_unknown_material_requires_explicit_density_fallback():
    comp = copy.deepcopy(get_example("parallel_guide"))
    for module in comp.modules:
        module.parameters["material"] = "unlisted"
    with pytest.raises(ValueError, match="unlisted"):
        density_for_composition(comp)
    assert density_for_composition(comp, default=1234.0) == 1234.0
