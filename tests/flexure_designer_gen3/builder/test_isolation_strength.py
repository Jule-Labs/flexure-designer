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


@pytest.mark.parametrize("length,target,reached", [(30, 0.8, 0.486), (60, 1.5, 0.674)])
def test_fixed_fixed_stretch_and_stroke_shortfall(length, target, reached):
    audit = resolve_model(MODULE_REGISTRY["fixed_fixed_blade"].audit_model)
    result = audit({"material": "Al6061T6", "length_mm": length, "thickness_mm": 0.5},
                   target_output_stroke_mm=target)
    assert result["converged"] and not result["ok"]
    assert result["actual_output_stroke_mm"] == pytest.approx(reached, abs=0.001)
    assert "stroke" in result["failure_reason"]
    assert result["bending_stress_proxy_in_plane_mpa"] < 276
    if length == 30:
        assert result["max_sum_stress_mpa"] == pytest.approx(287.3, abs=0.2)
        assert "yield" in result["failure_reason"]
    else:
        assert result["max_sum_stress_mpa"] < 276


@pytest.mark.parametrize("stock", [3.0, 4.0, 6.0])
def test_isolated_blade_cannot_confirm_plywood_grain(stock):
    from flexure_designer_gen3.builder.plywood import birch_4mm_3ply

    audit = resolve_model(MODULE_REGISTRY["fixed_guided_blade"].audit_model)
    result = audit({"material": birch_4mm_3ply().id, "out_of_plane_thickness_mm": stock},
                   target_output_stroke_mm=0.1)
    assert not result["ok"] and result["stress_ceiling_mpa"] is None
    assert "strength unavailable" in result["failure_reason"]
