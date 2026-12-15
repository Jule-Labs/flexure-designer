"""Chained nesting (nest mode='chained') + the Y-motion guide recipe — Phase 4."""
import flexure_designer_gen3.builder  # noqa: F401 — registration
import pytest

from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import derive_coupler_thickness_mm, nest
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.recipes import build_guide, build_lever

_LEVER = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0}


def test_build_guide_y_variant_guides_in_y():
    c = build_guide(_GUIDE, motion_axis="y")
    lower_composition_to_model(c)
    pr = precision_report(c)
    assert pr.ok and abs(pr.reduction_ratio - 1.0) < 0.05


def test_chained_lever_guide_amplifies_cleanly():
    comp = nest(build_lever(_LEVER), build_guide(_GUIDE, motion_axis="y"), mode="chained")
    lower_composition_to_model(comp)
    pr = precision_report(comp)
    assert pr.ok
    assert 0.25 < pr.reduction_ratio < 0.42   # ~3x amplify (lever ratio passed through the guide)
    assert pr.tilt_rad_per_mm < 5e-3           # coupler decoupled the arc (rigid was ~3.7e-2)


def test_chained_axis_mismatch_errors():
    with pytest.raises(ValueError):
        nest(build_lever(_LEVER), build_guide(_GUIDE, motion_axis="x"), mode="chained")


def test_series_mode_unchanged():
    o = build_guide({"blade_len_mm": CP["outer_blade_len_mm"], "blade_t_mm": CP["outer_blade_t_mm"],
                     "span_mm": CP["outer_span_mm"]})
    i = build_guide({"blade_len_mm": CP["inner_blade_len_mm"], "blade_t_mm": CP["inner_blade_t_mm"],
                     "span_mm": CP["inner_span_mm"]})
    pr = precision_report(nest(o, i, "stage"))  # series default — regression guard for the refactor
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py): nested
    # guide-guide inner blades now flex only over their FREE length, moving tilt
    # from the over-compliance artifact ~2.2e-7 to ~3.0e-5 (toward the realized FEA
    # parasitic ~2.1e-3). This test guards that series mode still SOLVES cleanly
    # (ok=True, unity ratio, small tilt) — the absolute pin is widened to the
    # corrected value, not loosened to hide a regression.
    assert pr.ok and pr.tilt_rad_per_mm < 1e-4


# ---------------------------------------------------------------------------
# New tests: coupler_length_mm / coupler_thickness_mm params + derive helper
# ---------------------------------------------------------------------------

def test_explicit_coupler_params_honored():
    """Explicit coupler params produce a different (but still valid) composition."""
    outer = build_lever(_LEVER)
    inner = build_guide(_GUIDE, motion_axis="y")
    # Use a noticeably different thickness and length to ensure they are wired through.
    comp_custom = nest(outer, inner, mode="chained",
                       coupler_len_mm=10.0, coupler_t_mm=0.6)
    lower_composition_to_model(comp_custom)
    pr = precision_report(comp_custom)
    assert pr.ok
    # Find the coupler ModuleInstance and confirm the params were applied.
    coupler_mods = [m for m in comp_custom.modules if m.instance_id == "coupler"]
    assert len(coupler_mods) == 1
    cp = coupler_mods[0].parameters
    assert abs(cp["length_mm"] - 10.0) < 1e-9
    assert abs(cp["thickness_mm"] - 0.6) < 1e-9


def test_omitting_coupler_params_gives_default_geometry():
    """Omitting coupler params must produce the same geometry as passing the explicit defaults."""
    outer = build_lever(_LEVER)
    inner = build_guide(_GUIDE, motion_axis="y")
    comp_default = nest(outer, inner, mode="chained")
    comp_explicit = nest(outer, inner, mode="chained",
                         coupler_len_mm=6.0, coupler_t_mm=0.2)
    # Compare coupler module parameters directly.
    def _coupler_params(comp):
        mods = [m for m in comp.modules if m.instance_id == "coupler"]
        assert mods, "coupler module missing"
        return mods[0].parameters

    assert _coupler_params(comp_default) == _coupler_params(comp_explicit)
    # Also verify overall anchor and module counts match.
    assert len(comp_default.modules) == len(comp_explicit.modules)
    assert len(comp_default.anchors) == len(comp_explicit.anchors)


def test_derive_coupler_thickness_mm_positive_finite():
    """derive_coupler_thickness_mm returns a finite positive value and the nest converges."""
    outer = build_lever(_LEVER)
    t_derived = derive_coupler_thickness_mm(outer, coupler_length_mm=6.0)
    assert isinstance(t_derived, float)
    assert 0.0 < t_derived <= 5.0, f"derived thickness out of range: {t_derived}"

    # The nest using the derived thickness must lower + produce a valid precision report.
    inner = build_guide(_GUIDE, motion_axis="y")
    comp = nest(outer, inner, mode="chained", coupler_t_mm=t_derived)
    lower_composition_to_model(comp)
    pr = precision_report(comp)
    assert pr.ok, f"precision_report failed with derived coupler thickness {t_derived:.4f} mm"
