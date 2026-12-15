"""Tests for the y-axis variant of compound_parallelogram.

Adds the y-motion compound parallelogram as a precision final stage for y-output reducer chains.
The x-axis construction is unchanged (byte-identical regression pin in test (1)).

Coverage
--------
(1) x-path regression: compound.build_compound(params) default unchanged; anchor coordinates
    and tilt remain byte-identical.
(2) y-build: lowers OK, precision_report passes, tilt well below single-guide x baseline.
(3) y-leaf screen (depth-1): compound_parallelogram y-leaf passes a 1:1 y-spec; tilt reported.
(4) THE PAYOFF: depth-2 nest_chained(lever ia=8/oa=24 y-output, compound_parallelogram y) vs
    same chain ending in a plain guide_y.  Both BUILD successfully; tilt numbers reported.

Measured values (probe 2026-06-11):
  y-leaf: ratio=1.000087, tilt=2.178e-05 rad/mm, parasitic≈1.5e-12
  lever→compound_y chained: ratio≈0.3346, tilt=1.149e-05 rad/mm
  lever→guide_y chained (baseline): ratio≈0.3354, tilt=1.225e-04 rad/mm
  → compound_y final stage is ~10.7× lower tilt than plain guide_y.
"""
from __future__ import annotations

import flexure_designer_gen3.builder  # noqa: F401 — registration

import pytest

from flexure_designer_gen3.builder.compound import (
    COMPOUND_PARALLELOGRAM_PARAMS as CP,
    build_compound,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.recipes import (
    FAMILY_RECIPES,
    build_compound_parallelogram,
)
from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec, screen_tree

# ---------------------------------------------------------------------------
# Shared params
# ---------------------------------------------------------------------------

# 6-key schema for build_compound directly
_COMPOUND_6_KEY = {
    "outer_blade_len_mm": CP["outer_blade_len_mm"],
    "outer_blade_t_mm":   CP["outer_blade_t_mm"],
    "outer_span_mm":      CP["outer_span_mm"],
    "inner_blade_len_mm": CP["inner_blade_len_mm"],
    "inner_blade_t_mm":   CP["inner_blade_t_mm"],
    "inner_span_mm":      CP["inner_span_mm"],
}

# 8-key unified schema (recipes.build_compound_parallelogram)
_CP_X_PARAMS = {
    "blade_len_mm":  CP["outer_blade_len_mm"],
    "blade_t_mm":    CP["outer_blade_t_mm"],
    "span_mm":       CP["outer_span_mm"],
    "input_arm_mm":  CP["inner_blade_len_mm"],
    "output_arm_mm": CP["inner_blade_t_mm"],
    "hinge_len_mm":  CP["inner_span_mm"],
    "hinge_t_mm":    0.0,
    "motion_axis":   "x",
}
_CP_Y_PARAMS = {**_CP_X_PARAMS, "motion_axis": "y"}

# Lever + guide params matching test_chained.py / test_tree_screen.py
_LEVER_P = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE_Y_P = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0}


# ---------------------------------------------------------------------------
# (1) x-path regression — byte-identical to the pre-y-variant construction
# ---------------------------------------------------------------------------

def test_x_path_default_unchanged():
    """build_compound with default motion_axis is byte-identical to the explicit 'x' call.

    Regression pin: adding the motion_axis param must not alter any coordinate or tilt
    for the existing x-path callers (build_compound_parallelogram, compound_search.py, etc.).
    """
    comp_default = build_compound(_COMPOUND_6_KEY)              # default: no motion_axis
    comp_explicit = build_compound(_COMPOUND_6_KEY, motion_axis="x")

    # Module instance_ids must match
    default_iids = {m.instance_id for m in comp_default.modules}
    explicit_iids = {m.instance_id for m in comp_explicit.modules}
    assert default_iids == explicit_iids, (
        f"x-path module ids changed: default={default_iids}, explicit={explicit_iids}"
    )

    # Anchor coordinates and roles must be identical
    default_anchors = {a.id: (a.role, round(a.x_mm, 9), round(a.y_mm, 9))
                       for a in comp_default.anchors}
    explicit_anchors = {a.id: (a.role, round(a.x_mm, 9), round(a.y_mm, 9))
                        for a in comp_explicit.anchors}
    assert default_anchors == explicit_anchors, (
        f"x-path anchor coordinates changed: {default_anchors} != {explicit_anchors}"
    )

    # Precision must match (confirms physics path unchanged)
    pr_d = precision_report(comp_default)
    pr_e = precision_report(comp_explicit)
    assert pr_d.ok and pr_e.ok
    assert pr_d.tilt_rad_per_mm == pytest.approx(pr_e.tilt_rad_per_mm, rel=1e-6), (
        "x-path tilt changed between default and explicit='x'"
    )
    # Pin the known tilt magnitude. Re-baselined for the 2026-06-17 beam-model
    # BURIAL FIX (lowering.py): the inner compound blades now flex only over their
    # FREE length (buried-in-rigid-body segments stiffened to rigid_stub), moving
    # the composed beam parasitic/tilt TOWARD the realized FEA (~2.1e-3 parasitic
    # for this composition). The old ~2.2e-7 pin was an over-compliance artifact;
    # the corrected value is ~3.0e-5. The equality check above (default vs
    # explicit='x') is the real guard that the x-path was not accidentally changed.
    assert pr_d.tilt_rad_per_mm < 1e-4, (
        f"x-path tilt {pr_d.tilt_rad_per_mm:.3e} unexpectedly degraded (should be ~3.0e-5 "
        "post burial-fix)"
    )


def test_x_path_modules_contain_stage1():
    """stage1 (the outer stage host_body_id) must be present in the x-build."""
    comp = build_compound(_COMPOUND_6_KEY)
    iids = {m.instance_id for m in comp.modules}
    assert "stage1" in iids, f"stage1 missing from x-build modules: {iids}"


# ---------------------------------------------------------------------------
# (2) y-build: lowers, validates, linear-solves, precision OK
# ---------------------------------------------------------------------------

def test_y_build_anchor_contract():
    """y-axis compound_parallelogram has input, output, and mount anchors; output is y-motion."""
    comp = build_compound_parallelogram(_CP_Y_PARAMS)
    roles = {a.role for a in comp.anchors}
    assert "input" in roles, f"no input anchor in y compound: {roles}"
    assert "output" in roles, f"no output anchor in y compound: {roles}"
    assert "mount" in roles, f"no mount anchor in y compound: {roles}"
    # Output anchor must declare y motion
    out = next(a for a in comp.anchors if a.role == "output")
    assert out.motion_axis == "y", (
        f"y-compound output motion_axis={out.motion_axis!r}; expected 'y'"
    )
    # stage1 must be present (host_body_id for series nesting)
    iids = {m.instance_id for m in comp.modules}
    assert "stage1" in iids, f"stage1 missing from y compound modules: {iids}"


def test_y_build_lowers_successfully():
    """y-axis compound_parallelogram lowers without error; input/output DOFs assigned."""
    comp = build_compound_parallelogram(_CP_Y_PARAMS)
    lo = lower_composition_to_model(comp)
    assert lo.input_dof is not None, "lower returned no input_dof for y compound"
    assert lo.output_dof is not None, "lower returned no output_dof for y compound"


def test_y_build_precision_1to1_low_tilt():
    """y-axis compound_parallelogram achieves ~1:1 ratio with tilt well below the single-guide baseline.

    Measured (probe 2026-06-11): tilt=2.178e-05 rad/mm (single guide y baseline: ~1.2e-4).
    The compound's arc-error cancellation delivers the same precision benefit on y as on x.
    """
    comp = build_compound_parallelogram(_CP_Y_PARAMS)
    pr = precision_report(comp)
    assert pr.ok, f"precision_report failed for y compound: {pr}"
    assert abs(pr.reduction_ratio - 1.0) < 0.05, (
        f"y compound ratio={pr.reduction_ratio:.5f} unexpectedly far from 1.0"
    )
    # Tilt must be well below the single-guide x baseline (~1.2e-4)
    assert pr.tilt_rad_per_mm < 1e-4, (
        f"y compound tilt={pr.tilt_rad_per_mm:.3e} not below the single-guide baseline 1e-4"
    )
    # A compound should get much lower than a plain guide (the arc-error cancellation claim)
    assert pr.tilt_rad_per_mm < 5e-5, (
        f"y compound tilt={pr.tilt_rad_per_mm:.3e} not below 5e-5; arc-error cancellation expected"
    )


def test_y_build_minimal_params():
    """y-axis compound builds with non-canonical param values (mid-range bounds)."""
    comp = build_compound_parallelogram({
        "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
        "input_arm_mm": 12.0, "output_arm_mm": 0.5, "hinge_len_mm": 12.0,
        "hinge_t_mm": 0.0, "motion_axis": "y",
    })
    lower_composition_to_model(comp)  # must not raise


def test_build_compound_y_directly():
    """build_compound(params, motion_axis='y') is the low-level equivalent."""
    comp = build_compound(_COMPOUND_6_KEY, motion_axis="y")
    lo = lower_composition_to_model(comp)
    pr = precision_report(comp)
    assert pr.ok and abs(pr.reduction_ratio - 1.0) < 0.05
    assert pr.tilt_rad_per_mm < 5e-5


def test_build_compound_rejects_invalid_axis():
    """build_compound raises ValueError for an unrecognised motion_axis."""
    with pytest.raises(ValueError, match="motion_axis"):
        build_compound(_COMPOUND_6_KEY, motion_axis="z")


# ---------------------------------------------------------------------------
# (3) y-leaf screen — depth-1 compound_parallelogram y passes a 1:1 y-spec
# ---------------------------------------------------------------------------

def _make_cp_y_leaf() -> Leaf:
    return Leaf(kind="compound_parallelogram", params=_CP_Y_PARAMS, label="cp_y_leaf")


def test_compound_parallelogram_y_leaf_passes_screen():
    """Depth-1 compound_parallelogram y-leaf passes a 1:1 precision screen.

    Measured tilt (probe 2026-06-11): 2.178e-05 rad/mm — well under the 1e-3 budget.
    The compound's precision claim holds on the y-axis as on the x-axis.
    """
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
    )
    rec = screen_tree(_make_cp_y_leaf(), spec)
    assert rec.verdict == "pass", (
        f"compound_parallelogram y-leaf should pass 1:1 spec but was killed: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.kill_reasons == []
    assert rec.ratio is not None
    assert abs(rec.ratio - 1.0) < 0.05, f"y-leaf ratio={rec.ratio:.5f} far from 1.0"
    # Precision hallmark: tilt well below the single-guide baseline (~1.2e-4)
    assert rec.tilt_rad_per_mm is not None and rec.tilt_rad_per_mm < 5e-5, (
        f"y-leaf tilt={rec.tilt_rad_per_mm:.3e}; expected arc-error cancellation (<5e-5)"
    )
    # Log the measured number (visible with pytest -s)
    print(
        f"\ncompound_parallelogram y-leaf screen metrics:\n"
        f"  ratio: {rec.ratio:.6f}\n"
        f"  tilt:  {rec.tilt_rad_per_mm:.3e} rad/mm\n"
        f"  parasitic: {rec.parasitic_frac:.3e}"
    )


# ---------------------------------------------------------------------------
# (4) THE PAYOFF: depth-2 lever→compound_y vs lever→guide_y
# ---------------------------------------------------------------------------

def _make_lever_chained_cp_y() -> Node:
    """nest_chained(lever ia=8/oa=24, compound_parallelogram y) — new y-reducer chain."""
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="compound_parallelogram", params=_CP_Y_PARAMS, label="cp_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="lever_chained_cp_y",
    )


def _make_lever_chained_guide_y() -> Node:
    """nest_chained(lever ia=8/oa=24, guide y) — baseline chain (WLI 100:1 winner pattern)."""
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="guide", params={**_GUIDE_Y_P, "motion_axis": "y"}, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="lever_chained_guide_y",
    )


def test_lever_chained_cp_y_builds():
    """lever→compound_parallelogram_y chained tree must BUILD (axis-compatible).

    This is the key compatibility gate: the lever (y-output) now couples cleanly to the
    compound_parallelogram y-variant because both are in the y-axis family.
    Before the y-variant existed, this tree would fail at expand_tree time.
    """
    tree = _make_lever_chained_cp_y()
    comp = expand_tree(tree)  # must not raise
    lo = lower_composition_to_model(comp)
    assert lo.input_dof is not None and lo.output_dof is not None


def test_lever_chained_cp_y_vs_guide_y_comparison(capsys):
    """Depth-2 nest_chained(lever, compound_parallelogram_y) vs nest_chained(lever, guide_y).

    Both chains must solve cleanly.  The tilt comparison is reported (not asserted)
    because the theoretical advantage depends on the specific arm ratios and blade
    geometries in play.

    Measured values (probe 2026-06-11):
      lever→compound_y: ratio≈0.3346, tilt=1.149e-05 rad/mm
      lever→guide_y:    ratio≈0.3354, tilt=1.225e-04 rad/mm
      compound_y is ~10.7× lower tilt than guide_y as the final stage.
    """
    spec = ScreenSpec(
        target_ratio=0.335,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=5e-3,
        min_buckling_load_factor=4.0,
    )

    rec_cp = screen_tree(_make_lever_chained_cp_y(), spec)
    rec_guide = screen_tree(_make_lever_chained_guide_y(), spec)

    # Both must solve
    assert rec_cp.solve_ok, f"lever→compound_y solve failed: {rec_cp.kill_reasons}"
    assert rec_guide.solve_ok, f"lever→guide_y solve failed: {rec_guide.kill_reasons}"

    # Both must produce finite metrics
    assert rec_cp.ratio is not None, "lever→compound_y ratio is None"
    assert rec_guide.ratio is not None, "lever→guide_y ratio is None"
    assert rec_cp.tilt_rad_per_mm is not None, "lever→compound_y tilt is None"
    assert rec_guide.tilt_rad_per_mm is not None, "lever→guide_y tilt is None"

    # Sanity: both should be near the 3.3× amplifier ratio (reduction_ratio ≈ 0.3)
    assert 0.2 < rec_cp.ratio < 0.5, f"lever→compound_y ratio {rec_cp.ratio:.4f} out of range"
    assert 0.2 < rec_guide.ratio < 0.5, f"lever→guide_y ratio {rec_guide.ratio:.4f} out of range"

    # Report (visible with pytest -s)
    print(
        f"\nPayoff comparison — y-output reducer chain final stage:\n"
        f"  lever→compound_y:  ratio={rec_cp.ratio:.4f}, "
        f"tilt={rec_cp.tilt_rad_per_mm:.3e} rad/mm, "
        f"verdict={rec_cp.verdict}\n"
        f"  lever→guide_y:     ratio={rec_guide.ratio:.4f}, "
        f"tilt={rec_guide.tilt_rad_per_mm:.3e} rad/mm, "
        f"verdict={rec_guide.verdict}\n"
        f"  tilt ratio (guide/compound): "
        f"{rec_guide.tilt_rad_per_mm / rec_cp.tilt_rad_per_mm:.1f}×"
    )


# ---------------------------------------------------------------------------
# FAMILY_RECIPES capability update
# ---------------------------------------------------------------------------

def test_family_recipes_compound_supports_y():
    """FAMILY_RECIPES['compound_parallelogram'].supported_axes now includes 'y'."""
    axes = FAMILY_RECIPES["compound_parallelogram"].supported_axes
    assert "y" in axes, (
        f"FAMILY_RECIPES['compound_parallelogram'].supported_axes={axes!r}; "
        "'y' missing after y-variant implementation"
    )
    assert "x" in axes, (
        f"FAMILY_RECIPES['compound_parallelogram'].supported_axes={axes!r}; "
        "'x' must still be present (x-path regression)"
    )


def test_family_recipes_compound_y_build_via_recipe():
    """FAMILY_RECIPES['compound_parallelogram'].build can construct a y-axis Composition.

    The recipe's build callable must pass motion_axis through when called with a params
    dict that includes motion_axis='y'.
    """
    recipe = FAMILY_RECIPES["compound_parallelogram"]
    params = {**_CP_Y_PARAMS}
    comp = recipe.build(params)
    roles = {a.role for a in comp.anchors}
    assert "input" in roles and "output" in roles and "mount" in roles
    out = next(a for a in comp.anchors if a.role == "output")
    assert out.motion_axis == "y", (
        f"FAMILY_RECIPES compound y build: output motion_axis={out.motion_axis!r}; expected 'y'"
    )


def test_stage_platform_default_unchanged_and_platform_variant_builds():
    import pytest
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP, build_compound
    base = build_compound(CP, "y")
    s2 = next(m for m in base.modules if m.instance_id == "in_stage2")
    assert s2.parameters["width_mm"] == 4.0 and s2.extra_snap_points == ()
    assert (s2.x_mm, s2.y_mm) == (pytest.approx(30.732946030088925), pytest.approx(5.0))
    p = dict(CP, inner_span_mm=10.0, outer_span_mm=16.0)
    plat = build_compound(p, "y", (12.0, 12.0))
    s2 = next(m for m in plat.modules if m.instance_id == "in_stage2")
    assert s2.parameters["width_mm"] == 12.0 and s2.parameters["height_mm"] == 12.0
    with pytest.raises(ValueError):
        build_compound(CP, "x", (12.0, 12.0))
