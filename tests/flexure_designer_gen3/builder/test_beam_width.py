"""Finite-width bending limits are advisory and preserve the beam result."""

import pytest

from flexure_designer_gen3.builder import ModuleInstance
from flexure_designer_gen3.builder.audit import _audit_module, audit_composition
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, with_material


@pytest.mark.parametrize("module", sorted(COMPLIANT_MODULE_IDS))
def test_isotropic_limit_for_each_primitive(module):
    member = ModuleInstance("beam", module, 0, 0, parameters={"material": "Al6061T6"})
    band = _audit_module(member).evidence["beam_width_band"]
    assert band["width_over_thickness"] == pytest.approx(7.5 if module == "notch_hinge" else 6)
    assert band["beam_E_mpa"] == 69000
    assert band["constrained_E_mpa"] == pytest.approx(69000 / (1 - 0.33**2))


def test_wide_guide_warns_with_material_specific_limit():
    guide = with_material(get_example("parallel_guide"), "petg")
    for member in guide.modules:
        if member.module_id == "fixed_guided_blade":
            member.parameters.update(thickness_mm=0.4, out_of_plane_thickness_mm=4.0)
    warnings = audit_composition(guide).composition_warnings
    assert any("wide flexure" in w and "19.0%" in w for w in warnings)
