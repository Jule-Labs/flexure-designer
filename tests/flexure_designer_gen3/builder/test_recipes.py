"""Tests for the family recipes (builder/recipes.py) — Phase 3a vocabulary."""
import flexure_designer_gen3.builder  # noqa: F401 — registration

from flexure_designer_gen3.builder.compound import (
    COMPOUND_PARALLELOGRAM_PARAMS, SYMMETRIC_BASELINE_TILT,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.recipes import FAMILY_RECIPES, build_guide, build_lever


def test_guide_recipe_builds_and_guides():
    c = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0})
    lower_composition_to_model(c)
    pr = precision_report(c)
    assert pr.ok and abs(pr.reduction_ratio - 1.0) < 0.05


def test_lever_recipe_amplifies():
    c = build_lever({"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5})
    lower_composition_to_model(c)
    pr = precision_report(c)
    assert pr.ok
    assert 0.2 < pr.reduction_ratio < 0.5  # |in/out| ~ 8/24 = 0.33 -> amplifies ~3x


def test_recipe_reproduces_compound():
    p = COMPOUND_PARALLELOGRAM_PARAMS
    outer = build_guide({"blade_len_mm": p["outer_blade_len_mm"], "blade_t_mm": p["outer_blade_t_mm"],
                         "span_mm": p["outer_span_mm"]})
    inner = build_guide({"blade_len_mm": p["inner_blade_len_mm"], "blade_t_mm": p["inner_blade_t_mm"],
                         "span_mm": p["inner_span_mm"]})
    comp = nest(outer, inner, "stage", placement=None)
    pr = precision_report(comp)
    assert pr.ok
    assert pr.tilt_rad_per_mm < SYMMETRIC_BASELINE_TILT
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py): inner
    # blades flex only over their FREE length (buried-in-rigid segments stiffened),
    # so tilt moves from the over-compliance artifact ~2.2e-7 toward the realized
    # FEA (verify_realized parasitic ~2.1e-3). Corrected tilt ~3.0e-5; still far
    # below SYMMETRIC_BASELINE_TILT (1.196e-4), so the compound symmetry hallmark
    # holds. Pin updated from 5e-7 to the corrected magnitude.
    assert pr.tilt_rad_per_mm < 1e-4  # reproduces compound symmetry (~3.0e-5 post burial-fix)
    assert abs(pr.reduction_ratio - 1.0) < 0.05


def test_build_lever_reducer_anchors_inside_envelope():
    """build_lever with a large input_arm (reducer lever, ia=35) must produce
    anchor x-coordinates that lie within the envelope rectangle.

    Without the fix, the input anchor lands at px−ia = 20−35 = −15 mm, which is
    outside the envelope (x starts at 0), causing audit_composition to fail with
    "point outside envelope".  The fix shifts px to max(px, ia+5) = 40 so the
    input anchor lands at 40−35 = 5 mm (safely inside).
    """
    c = build_lever({"input_arm_mm": 35.0, "output_arm_mm": 7.0,
                     "hinge_len_mm": 5.0, "hinge_t_mm": 0.5})
    env = c.envelope  # EnvelopeRect(width, height) — origin at (0, 0)
    for anchor in c.anchors:
        assert 0.0 <= anchor.x_mm <= env.width_mm, (
            f"anchor '{anchor.anchor_id}' x={anchor.x_mm:.3f} outside envelope "
            f"width {env.width_mm:.3f}: reducer lever pivot fix not working"
        )
        assert 0.0 <= anchor.y_mm <= env.height_mm, (
            f"anchor '{anchor.anchor_id}' y={anchor.y_mm:.3f} outside envelope "
            f"height {env.height_mm:.3f}"
        )


def test_build_lever_small_ia_byte_identical():
    """build_lever with a small input_arm (ia=8, well below the 15 mm threshold)
    must produce byte-identical envelope and anchor coordinates as before the fix.

    Expected values (old formula, px fixed at 20.0):
      ia=8, oa=24, hl=4, ht=0.5
      px=20.0 (unchanged — max(20, 8+5)=20)
      yp = py + hl = 10 + 4 = 14.0
      envelope: width = 2*(20+24)+10 = 98.0, height = 14+20 = 34.0
      base anchor:  (20.0, 10.0)
      lin anchor:   (20−8, 14) = (12.0, 14.0)
      lout anchor:  (20+24, 14) = (44.0, 14.0)
    """
    c = build_lever({"input_arm_mm": 8.0, "output_arm_mm": 24.0,
                     "hinge_len_mm": 4.0, "hinge_t_mm": 0.5})
    assert c.envelope.width_mm == 98.0, (
        f"envelope width changed for small ia; expected 98.0, got {c.envelope.width_mm}"
    )
    assert c.envelope.height_mm == 34.0, (
        f"envelope height changed for small ia; expected 34.0, got {c.envelope.height_mm}"
    )
    by_id = {a.id: a for a in c.anchors}
    assert by_id["base"].x_mm == 20.0 and by_id["base"].y_mm == 10.0, (
        f"base anchor moved: {by_id['base']}"
    )
    assert by_id["lin"].x_mm == 12.0 and by_id["lin"].y_mm == 14.0, (
        f"lin anchor moved: {by_id['lin']}"
    )
    assert by_id["lout"].x_mm == 44.0 and by_id["lout"].y_mm == 14.0, (
        f"lout anchor moved: {by_id['lout']}"
    )


def test_family_recipes_registry():
    mids = {
        "guide": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0},
        "lever": {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5},
        "compound_parallelogram": {
            "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
            "input_arm_mm": 12.0, "output_arm_mm": 0.5, "hinge_len_mm": 12.0,
            "hinge_t_mm": 0.0, "motion_axis": "x",
        },
    }
    for key, recipe in FAMILY_RECIPES.items():
        comp = recipe.build(mids[key])
        iids = {m.instance_id for m in comp.modules}
        assert recipe.host_body_id in iids, f"{key}: host {recipe.host_body_id!r} not a module"
        # For compound_parallelogram, midpoint of bounds requires careful inner_span < outer_span-2.
        # Use the mids fixture directly (which already satisfies the constraint) for cp.
        if key != "compound_parallelogram":
            recipe.build({k: (lo + hi) / 2 for k, (lo, hi) in recipe.param_bounds.items()})


def test_build_compound_parallelogram_builds():
    """build_compound_parallelogram produces a valid Composition with input/output anchors."""
    from flexure_designer_gen3.builder.recipes import build_compound_parallelogram
    params = {
        "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
        "input_arm_mm": 12.0, "output_arm_mm": 0.5, "hinge_len_mm": 12.0,
        "hinge_t_mm": 0.0, "motion_axis": "x",
    }
    comp = build_compound_parallelogram(params)
    roles = {a.role for a in comp.anchors}
    assert "input" in roles, f"no input anchor in compound_parallelogram result: {roles}"
    assert "output" in roles, f"no output anchor in compound_parallelogram result: {roles}"
    assert "mount" in roles, f"no mount anchor in compound_parallelogram result: {roles}"
    # host body "stage1" must be among the module instance_ids
    iids = {m.instance_id for m in comp.modules}
    assert "stage1" in iids, f"stage1 not in modules: {iids}"


def test_build_compound_parallelogram_y_axis_builds():
    """build_compound_parallelogram accepts motion_axis='y' and produces a valid Composition.

    y-axis variant: horizontal blades, stage moves in y.  Anchor roles (input/output/mount)
    and host body 'stage1' must be present — same contract as the x-axis build.
    """
    from flexure_designer_gen3.builder.recipes import build_compound_parallelogram
    params = {
        "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
        "input_arm_mm": 12.0, "output_arm_mm": 0.5, "hinge_len_mm": 12.0,
        "hinge_t_mm": 0.0, "motion_axis": "y",
    }
    comp = build_compound_parallelogram(params)
    roles = {a.role for a in comp.anchors}
    assert "input" in roles, f"no input anchor in y-axis compound result: {roles}"
    assert "output" in roles, f"no output anchor in y-axis compound result: {roles}"
    assert "mount" in roles, f"no mount anchor in y-axis compound result: {roles}"
    iids = {m.instance_id for m in comp.modules}
    assert "stage1" in iids, f"stage1 not in y-axis compound modules: {iids}"
    # Input/output anchors must be y-axis motion
    out_anchor = next(a for a in comp.anchors if a.role == "output")
    assert out_anchor.motion_axis == "y", (
        f"y-axis compound output anchor motion_axis={out_anchor.motion_axis!r}, expected 'y'"
    )


def test_build_compound_parallelogram_rejects_invalid_axis():
    """build_compound_parallelogram raises ValueError for an unrecognised motion_axis."""
    from flexure_designer_gen3.builder.recipes import build_compound_parallelogram
    import pytest
    params = {
        "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
        "input_arm_mm": 12.0, "output_arm_mm": 0.5, "hinge_len_mm": 12.0,
        "hinge_t_mm": 0.0, "motion_axis": "z",
    }
    with pytest.raises(ValueError, match="motion_axis"):
        build_compound_parallelogram(params)


def test_build_compound_parallelogram_precision():
    """build_compound_parallelogram achieves ~1:1 ratio with very low tilt."""
    from flexure_designer_gen3.builder.recipes import build_compound_parallelogram
    # Use the COMPOUND_PARALLELOGRAM_PARAMS mapped through the unified schema.
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
    params = {
        "blade_len_mm":  CP["outer_blade_len_mm"],
        "blade_t_mm":    CP["outer_blade_t_mm"],
        "span_mm":       CP["outer_span_mm"],
        "input_arm_mm":  CP["inner_blade_len_mm"],
        "output_arm_mm": CP["inner_blade_t_mm"],
        "hinge_len_mm":  CP["inner_span_mm"],
        "hinge_t_mm":    0.0,
        "motion_axis":   "x",
    }
    comp = build_compound_parallelogram(params)
    pr = precision_report(comp)
    assert pr.ok, f"precision_report failed: {pr}"
    assert abs(pr.reduction_ratio - 1.0) < 0.05, f"ratio={pr.reduction_ratio} not ~1.0"
    # Tilt should still be dramatically better than a single guide (~1.2e-4 baseline).
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py): corrected
    # tilt ~3.0e-5 (was over-compliance-artifact ~2.2e-7), moving toward the realized
    # FEA. Still ~4x below the single-guide baseline.
    assert pr.tilt_rad_per_mm < 1e-4, f"tilt={pr.tilt_rad_per_mm} not below 1e-4"


def test_family_recipes_lever_bounds_cover_100_to_1_regime():
    """FAMILY_RECIPES["lever"] param_bounds must cover the 100:1 reducer regime.

    Q-GCS-6(a): single-stage 100:1 reduction (input_arm 100 / output_arm 1) is
    audit-valid at coupled fidelity. The recipe bounds must permit this.
    """
    lever_recipe = FAMILY_RECIPES["lever"]
    input_lo, input_hi = lever_recipe.param_bounds["input_arm_mm"]
    output_lo, output_hi = lever_recipe.param_bounds["output_arm_mm"]

    # The 100:1 regime requires input_arm_hi >= 100 and output_arm_lo <= 1.0.
    assert input_hi >= 100.0, (
        f"input_arm_mm upper bound {input_hi} < 100.0; "
        f"100:1 reducer regime not covered"
    )
    assert output_lo <= 1.0, (
        f"output_arm_mm lower bound {output_lo} > 1.0; "
        f"100:1 reducer regime not covered"
    )
