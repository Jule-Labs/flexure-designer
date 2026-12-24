"""Static yield in each live primitive audit is independent of convergence."""

import pytest

from flexure_designer_gen3.builder import MODULE_REGISTRY, resolve_model


@pytest.mark.parametrize("module,params,stroke", [
    ("fixed_guided_blade", {}, 5.0),
    ("fixed_fixed_blade", {"length_mm": 30.0}, 2.0),
    ("notch_hinge", {}, 0.2),
    ("lever", {"hinge_thickness_mm": 1.0}, 2.0),
    ("cross_spring_pivot", {}, 0.2),
])
def test_aluminium_yield_limits_isolated_audit(module, params, stroke):
    audit = resolve_model(MODULE_REGISTRY[module].audit_model)
    params = {**params, "material": "Al6061T6"}
    small = audit(params, target_output_stroke_mm=0.005)
    assert small["ok"] and small["bending_stress_proxy_in_plane_mpa"] < 276
    large = audit(params, target_output_stroke_mm=stroke)
    assert large["converged"] and not large["ok"]
    assert large["stress_ceiling_mpa"] == 276
    assert 276 < large["bending_stress_proxy_in_plane_mpa"] < 1500
    assert "yield" in large["failure_reason"]
