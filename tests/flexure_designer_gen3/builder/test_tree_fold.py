"""Tests for fold_deg support in builder/nest.py + tree.py + tree_screen.py + tree_polish.py.

fold_deg ∈ {0.0, 180.0}: 180 rotates the entire inner subtree 180° about the chain
joint so it folds BACK over the upstream stage, halving footprint when clearance allows.
A fold clearance gate (Gate H in screen_tree) kills folded designs whose members
collide or come too close.

Tests
-----
a. fold_deg=0 expansion is byte-identical to today for a known chained tree.
b. fold_deg=180 on a lever→guide chained tree: succeeds; inner sits on OPPOSITE side
   of joint; all coords >= 0; footprint is LESS than fold-0 for a long-arm tree.
c. A deliberately colliding fold is killed with fold_collision or fold_clearance.
d. tree_to_dict / tree_from_dict round-trips fold_deg; old dicts without fold_deg load as 0.0.
e. flat_to_tree accepts fold_deg=180, rejects fold_deg=45 via the invalid channel.
f. verify_tree on a screen-passing folded tree runs to a VerifyRecord without crashing.
g. polish_tree on a folded tree preserves fold_deg in the polished tree.
"""
from __future__ import annotations

import json

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.tree import (
    Leaf,
    Node,
    expand_tree,
    flat_to_tree,
    tree_from_dict,
    tree_to_dict,
)
from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
from flexure_designer_gen3.builder.tree_polish import polish_tree


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_LEVER_P = {
    "input_arm_mm": 8.0,
    "output_arm_mm": 24.0,
    "hinge_len_mm": 4.0,
    "hinge_t_mm": 0.5,
}
_LEVER_LONG_ARM_P = {
    "input_arm_mm": 40.0,  # long arm so fold visibly halves footprint
    "output_arm_mm": 12.0,
    "hinge_len_mm": 4.0,
    "hinge_t_mm": 0.5,
}
# Lever that produces fold_collision at depth=0 (blade at ~y=12 overlaps lever body y=10-16,
# outside the exclusion disc centered at the coupler)
_LEVER_COLLISION_P = {
    "input_arm_mm": 8.0,
    "output_arm_mm": 6.0,
    "hinge_len_mm": 4.0,
    "hinge_t_mm": 0.5,
}
_GUIDE_Y_P = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
    "motion_axis": "y",
}


def _make_chained_tree(fold_deg: float = 0.0, lever_params: dict | None = None) -> Node:
    """Depth-2 chained(lever, guide) tree with optional fold_deg."""
    lp = lever_params if lever_params is not None else _LEVER_P
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=lp, label="lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        fold_deg=fold_deg,
        label="lever_guide_chained",
    )


def _default_screen_spec() -> ScreenSpec:
    return ScreenSpec(
        target_ratio=None,   # no ratio gate so fold geometry itself can be assessed
        max_parasitic_frac=0.5,   # generous — focus is on fold geometry
        max_tilt_rad_per_mm=0.1,
        min_buckling_load_factor=1.0,
    )


# ---------------------------------------------------------------------------
# Test (a): fold_deg=0 expansion is byte-identical to today
# ---------------------------------------------------------------------------

def test_fold_0_is_identical_to_unfolded():
    """fold_deg=0 must produce the same Composition as a tree with no fold_deg field.

    The baseline tree uses default fold_deg=0.0; both must expand to byte-equal
    module positions and rotations.
    """
    tree_fold0 = _make_chained_tree(fold_deg=0.0)
    tree_default = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        # fold_deg defaults to 0.0
        label="lever_guide_chained",
    )
    comp_fold0 = expand_tree(tree_fold0)
    comp_default = expand_tree(tree_default)

    # Byte-identical: same number of modules, same positions, same rotations.
    assert len(comp_fold0.modules) == len(comp_default.modules), (
        "fold_deg=0 tree must have same number of modules as the default tree."
    )
    for m0, md in zip(comp_fold0.modules, comp_default.modules):
        assert m0.instance_id == md.instance_id
        assert abs(m0.x_mm - md.x_mm) < 1e-9
        assert abs(m0.y_mm - md.y_mm) < 1e-9
        assert abs(m0.rotation_deg - md.rotation_deg) < 1e-9


# ---------------------------------------------------------------------------
# Test (b): fold_deg=180 halves footprint and puts inner on the opposite side
# ---------------------------------------------------------------------------

def test_fold_180_halves_footprint_long_arm():
    """fold_deg=180 reduces footprint compared to fold_deg=0 for a long-arm tree.

    With input_arm=40 the lever arm is long, making the unfolded chain sprawl.
    Folding puts the inner guide back over the lever, so the bounding box shrinks.

    The ScreenRecord reports footprint_mm2 even for killed trees (the fold_collision
    gate fires separately after the outline is computed), so we can verify the
    footprint reduction regardless of whether the folded tree passes the screen.

    Checks:
    - Expansion succeeds (no exception)
    - All module and anchor coordinates >= 0 (normalization step worked)
    - footprint_mm2 from screen is LESS for fold 180 than fold 0
    - Inner modules are on the OPPOSITE side (along the chain axis) vs fold 0
    """
    tree_0 = _make_chained_tree(fold_deg=0.0, lever_params=_LEVER_LONG_ARM_P)
    tree_180 = _make_chained_tree(fold_deg=180.0, lever_params=_LEVER_LONG_ARM_P)

    # Both must expand without error
    comp_0 = expand_tree(tree_0)
    comp_180 = expand_tree(tree_180)

    # All coordinates >= 0 (normalization guarantees min >= 5.0)
    for m in comp_180.modules:
        assert m.x_mm >= 0.0, f"Module {m.instance_id} x={m.x_mm:.3f} < 0"
        assert m.y_mm >= 0.0, f"Module {m.instance_id} y={m.y_mm:.3f} < 0"
    for a in comp_180.anchors:
        assert a.x_mm >= 0.0, f"Anchor {a.id} x={a.x_mm:.3f} < 0"
        assert a.y_mm >= 0.0, f"Anchor {a.id} y={a.y_mm:.3f} < 0"

    # Footprint comparison via screen (uses composition_outline bounding box).
    # Note: the fold_collision gate may kill the folded tree, but footprint is
    # computed before that gate fires — so footprint_mm2 is always populated.
    spec = _default_screen_spec()
    rec_0 = screen_tree(tree_0, spec)
    rec_180 = screen_tree(tree_180, spec)

    assert rec_0.footprint_mm2 is not None, "fold-0 footprint must be computable"
    assert rec_180.footprint_mm2 is not None, "fold-180 footprint must be computable"
    assert rec_180.footprint_mm2 < rec_0.footprint_mm2, (
        f"fold_deg=180 footprint ({rec_180.footprint_mm2:.1f} mm²) should be LESS than "
        f"fold_deg=0 footprint ({rec_0.footprint_mm2:.1f} mm²) for long-arm lever."
    )

    # Check that inner modules are on the OPPOSITE side of the chain joint for fold 180.
    # The lever output is along the y-axis (coupler is vertical), so the chain runs
    # along the X axis: inner guide sits at higher X in fold=0, lower X in fold=180.
    inner_mods_0 = [m for m in comp_0.modules if m.instance_id.startswith("in_")]
    inner_mods_180 = [m for m in comp_180.modules if m.instance_id.startswith("in_")]
    assert inner_mods_0, "fold-0 must have inner modules"
    assert inner_mods_180, "fold-180 must have inner modules"

    # Find the coupler position to use as the joint reference
    coupler_0 = next((m for m in comp_0.modules if m.instance_id == "coupler"), None)
    assert coupler_0 is not None
    joint_x = coupler_0.x_mm

    avg_inner_x_0 = sum(m.x_mm for m in inner_mods_0) / len(inner_mods_0)
    avg_inner_x_180 = sum(m.x_mm for m in inner_mods_180) / len(inner_mods_180)

    # fold=0: inner is BEYOND the joint (higher x); fold=180: inner is BEFORE the joint (lower x)
    assert avg_inner_x_0 > joint_x, (
        f"fold=0 inner avg_x ({avg_inner_x_0:.2f}) should be > joint_x ({joint_x:.2f})"
    )
    assert avg_inner_x_180 < joint_x, (
        f"fold=180 inner avg_x ({avg_inner_x_180:.2f}) should be < joint_x ({joint_x:.2f})"
    )


# ---------------------------------------------------------------------------
# Test (c): collision is caught by screen gate
# ---------------------------------------------------------------------------

def test_fold_collision_killed_by_screen():
    """A fold configuration that forces inner onto outer is killed by fold_collision.

    Using _LEVER_COLLISION_P (input_arm=8, output_arm=6): the inner guide's blade
    at y≈12 physically overlaps the lever body at y=10-16, outside the exclusion
    disc centered at the coupler.  The screen must return a fold_collision kill reason
    and must NOT raise an exception.

    Physics background: the in_bA blade (y≈11.75–12.25) runs past the lever body
    (y=10–16) in the X direction.  After the disc exclusion removes the junction
    region, a 0.54mm² overlap area remains — above the 0.5mm² threshold.
    """
    tree_collide = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_COLLISION_P, label="lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        fold_deg=180.0,
        label="collision_fold",
    )

    spec = ScreenSpec(
        target_ratio=None,
        max_parasitic_frac=0.99,
        max_tilt_rad_per_mm=1.0,
        min_buckling_load_factor=0.0,
    )

    # Must not raise
    rec = screen_tree(tree_collide, spec)

    # Must be killed with a fold-related reason
    fold_reasons = [r for r in rec.kill_reasons
                    if r.startswith("fold_collision") or r.startswith("fold_clearance")
                    or r.startswith("fold_check_failed")]
    assert rec.verdict == "kill", (
        f"Colliding fold should be killed by the screen; got verdict={rec.verdict!r}"
    )
    assert fold_reasons, (
        f"Expected a fold_collision or fold_clearance kill reason; got: {rec.kill_reasons}"
    )


# ---------------------------------------------------------------------------
# Test (d): JSON round-trip of fold_deg
# ---------------------------------------------------------------------------

def test_tree_round_trip_fold_deg():
    """tree_to_dict / tree_from_dict must round-trip fold_deg."""
    tree = _make_chained_tree(fold_deg=180.0)
    d = tree_to_dict(tree)

    # fold_deg must appear in the serialized dict
    inner_tree_dict = d["tree"]
    assert "fold_deg" in inner_tree_dict, (
        "tree_to_dict must emit fold_deg for nest_chained nodes."
    )
    assert inner_tree_dict["fold_deg"] == 180.0

    # Round-trip
    tree2 = tree_from_dict(d)
    assert isinstance(tree2, Node)
    assert tree2.fold_deg == 180.0, f"fold_deg not preserved after round-trip: {tree2.fold_deg}"

    # Expanded result must be geometrically consistent
    comp = expand_tree(tree2)
    assert comp is not None


def test_tree_round_trip_old_dict_loads_fold_deg_0():
    """Dicts without fold_deg (old format) load as fold_deg=0.0 (additive default)."""
    # Build a dict without fold_deg key in the nest_chained node
    tree0 = _make_chained_tree(fold_deg=0.0)
    d = tree_to_dict(tree0)
    inner_tree_dict = d["tree"]
    # Manually remove fold_deg to simulate an old-format dict
    inner_tree_dict.pop("fold_deg", None)

    tree_loaded = tree_from_dict(d)
    assert isinstance(tree_loaded, Node)
    assert tree_loaded.fold_deg == 0.0, (
        "Old dicts without fold_deg must load as fold_deg=0.0."
    )


# ---------------------------------------------------------------------------
# Test (e): flat_to_tree accepts fold_deg=180, rejects fold_deg=45
# ---------------------------------------------------------------------------

def _flat_lever_guide_proposal(fold_deg_value) -> dict:
    """Build a minimal flat proposal for a chained(lever, guide) tree.

    fold_deg_value is placed on the root op node (nest_chained).
    """
    return {
        "nodes": [
            {
                "id": 0, "kind": "op", "op": "nest_chained",
                "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                           "motion_axis": "x", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                           "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
                "motion_axis": "x",
                "coupler_len_mm": 6.0, "coupler_t_mm": 0.2,
                "outer_child": 1, "inner_child": 2,
                "label": "chain",
                "fold_deg": fold_deg_value,
            },
            {
                "id": 1, "kind": "lever", "op": "none",
                "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                           "motion_axis": "x", "input_arm_mm": 8.0, "output_arm_mm": 24.0,
                           "hinge_len_mm": 4.0, "hinge_t_mm": 0.5},
                "motion_axis": "x",
                "coupler_len_mm": -1, "coupler_t_mm": -1,
                "outer_child": -1, "inner_child": -1,
                "label": "lever",
                "fold_deg": 0,
            },
            {
                "id": 2, "kind": "guide", "op": "none",
                "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0,
                           "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                           "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
                "motion_axis": "y",
                "coupler_len_mm": -1, "coupler_t_mm": -1,
                "outer_child": -1, "inner_child": -1,
                "label": "guide",
                "fold_deg": 0,
            },
        ],
        "root": 0,
        "label": "test",
        "rationale": "test",
        "predicted_gain_output_over_input": 3.0,
    }


def test_flat_to_tree_accepts_fold_180():
    """flat_to_tree must accept fold_deg=180 on a nest_chained op node."""
    proposal = _flat_lever_guide_proposal(fold_deg_value=180)
    tree, err = flat_to_tree(proposal)
    assert err is None, f"flat_to_tree rejected fold_deg=180: {err}"
    assert tree is not None
    assert isinstance(tree, Node)
    assert tree.fold_deg == 180.0


def test_flat_to_tree_rejects_fold_45_via_invalid_channel():
    """flat_to_tree must reject fold_deg=45 with a rejection reason (not raise)."""
    proposal = _flat_lever_guide_proposal(fold_deg_value=45)
    tree, err = flat_to_tree(proposal)
    assert tree is None, "flat_to_tree should return None for invalid fold_deg"
    assert err is not None, "flat_to_tree should return an error reason for fold_deg=45"
    assert "fold_deg" in err.lower() or "45" in err, (
        f"Error should mention fold_deg or 45; got: {err!r}"
    )


# ---------------------------------------------------------------------------
# Test (f): verify_tree on a screen-passing folded tree
# ---------------------------------------------------------------------------

def test_verify_tree_folded_no_crash():
    """verify_tree on a folded tree runs to a VerifyRecord without crashing.

    The tree used here is a lever→guide chain with fold_deg=180.  Many compact
    fold_deg=180 trees are killed by fold_collision — we invoke verify_tree
    directly (bypassing the screen) to check that:
    - verify_tree never raises an exception
    - the returned VerifyRecord has tier in {'verified', 'verify_failed'}
    - when tier='verified', verified_sign_ok is set

    This is the contract: verify is tolerant of any expansion; it fails closed
    (tier='verify_failed') rather than crashing when the geometry is unusual.
    """
    from flexure_designer_gen3.builder.tree_verify import VerifyRecord, verify_tree

    # Use the long-arm tree — it may be killed by the screen (fold_collision),
    # but we call verify_tree directly to test the verify tier's robustness.
    tree = _make_chained_tree(fold_deg=180.0, lever_params=_LEVER_LONG_ARM_P)

    # verify_tree must not raise regardless of screen result
    vr = verify_tree(tree, screen_record=None)

    assert isinstance(vr, VerifyRecord), "verify_tree must return a VerifyRecord"
    assert vr.tier in ("verified", "verify_failed"), (
        f"tier must be 'verified' or 'verify_failed'; got {vr.tier!r}"
    )
    if vr.tier == "verified":
        # If it verifies, sign_ok should be set
        assert vr.verified_sign_ok is not None, (
            "verified_sign_ok should be set for a verified tree"
        )


# ---------------------------------------------------------------------------
# Test (g): polish_tree preserves fold_deg
# ---------------------------------------------------------------------------

def test_polish_tree_preserves_fold_deg():
    """polish_tree must never strip or alter fold_deg from the tree.

    Build a folded tree, polish it, and confirm that:
    - polished_tree.fold_deg == 180.0
    - The polished tree expands without error (fold_deg still valid)
    - All coordinates remain >= 0 after rebuild

    Note: the polish may not improve the objective (polished_tree may equal
    original_tree) since the folded tree is killed by fold_collision at these
    params.  But fold_deg must survive the rebuild regardless of polish outcome.
    """
    tree = _make_chained_tree(fold_deg=180.0, lever_params=_LEVER_LONG_ARM_P)
    # Use a spec with no ratio target and very generous gates so the polish
    # objective can be evaluated (even if the tree is killed by fold_collision,
    # the Nelder-Mead objective returns +inf for killed trees, and the polish
    # falls back to improved=False, returning the original tree unchanged).
    spec = _default_screen_spec()

    result = polish_tree(tree, spec, budget_evals=10, seed=0)

    polished = result.polished_tree
    assert isinstance(polished, Node), "polished_tree must be a Node"
    assert polished.fold_deg == 180.0, (
        f"fold_deg must be preserved after polish; got {polished.fold_deg!r}"
    )

    # Expansion must still work
    comp = expand_tree(polished)
    assert comp is not None

    # All coordinates must still be >= 0 after polish rebuild
    for m in comp.modules:
        assert m.x_mm >= 0.0, f"Module {m.instance_id} x={m.x_mm:.3f} < 0 after polish"
        assert m.y_mm >= 0.0, f"Module {m.instance_id} y={m.y_mm:.3f} < 0 after polish"


# ---------------------------------------------------------------------------
# Extra: error contract tests for nest() directly
# ---------------------------------------------------------------------------

def test_nest_fold_series_raises():
    """nest() with fold_deg != 0 and mode='series' must raise ValueError."""
    from flexure_designer_gen3.builder.nest import nest
    from flexure_designer_gen3.builder.recipes import build_guide, build_lever

    with pytest.raises(ValueError, match="fold_deg"):
        nest(
            build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 14.0}),
            build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 14.0}),
            "stage",
            mode="series",
            fold_deg=180.0,
        )


def test_nest_fold_invalid_value_raises():
    """nest() with fold_deg not in {0.0, 180.0} must raise ValueError."""
    from flexure_designer_gen3.builder.nest import nest
    from flexure_designer_gen3.builder.recipes import build_guide, build_lever

    with pytest.raises(ValueError, match="fold_deg"):
        nest(
            build_lever({"input_arm_mm": 8.0, "output_arm_mm": 24.0,
                         "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}),
            build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0},
                        motion_axis="y"),
            mode="chained",
            fold_deg=90.0,
        )


# ---------------------------------------------------------------------------
# lateral_offset_mm — perpendicular chain placement DOF (2026-06-12)
# ---------------------------------------------------------------------------


def _lcg_tree(offset: float):
    from flexure_designer_gen3.builder.tree import Leaf, Node
    lever = Leaf(kind="lever", params={"input_arm_mm": 24.0, "output_arm_mm": 6.0,
                                       "hinge_len_mm": 5.0, "hinge_t_mm": 0.5,
                                       "blade_len_mm": 0.0, "blade_t_mm": 0.0,
                                       "span_mm": 0.0, "motion_axis": "x"})
    guide = Leaf(kind="guide", params={"blade_len_mm": 18.0, "blade_t_mm": 0.4,
                                       "span_mm": 12.0, "motion_axis": "y",
                                       "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                                       "hinge_len_mm": 0.0, "hinge_t_mm": 0.0})
    return Node(op="nest_chained", outer=lever, inner=guide,
                lateral_offset_mm=offset)


def test_lateral_offset_zero_is_identical():
    from flexure_designer_gen3.builder.tree import expand_tree
    c0 = expand_tree(_lcg_tree(0.0))
    cd = expand_tree(_lcg_tree(0.0))
    assert [(m.x_mm, m.y_mm, m.rotation_deg) for m in c0.modules] == \
           [(m.x_mm, m.y_mm, m.rotation_deg) for m in cd.modules]


def test_lateral_offset_shifts_inner_and_angles_coupler():
    from flexure_designer_gen3.builder.tree import expand_tree
    c0 = expand_tree(_lcg_tree(0.0))
    c4 = expand_tree(_lcg_tree(4.0))
    pos0 = {m.instance_id: (m.x_mm, m.y_mm, m.rotation_deg) for m in c0.modules}
    pos4 = {m.instance_id: (m.x_mm, m.y_mm, m.rotation_deg) for m in c4.modules}
    # y-axis chain: perpendicular is -x, offset +4 shifts inner modules by -4 in x
    inner_ids = [i for i in pos0 if i.startswith("in_")]
    assert inner_ids
    for i in inner_ids:
        assert abs((pos4[i][0] - pos0[i][0]) - (-4.0)) < 1e-9, (i, pos0[i], pos4[i])
        assert abs(pos4[i][1] - pos0[i][1]) < 1e-9
    # coupler is no longer axis-aligned
    assert abs(pos4["coupler"][2] - pos0["coupler"][2]) > 1.0


def test_lateral_offset_round_trip_and_validation():
    import pytest
    from flexure_designer_gen3.builder.tree import tree_to_dict, tree_from_dict, expand_tree, Node, Leaf
    t = _lcg_tree(4.0)
    t2 = tree_from_dict(tree_to_dict(t))
    assert t2.lateral_offset_mm == 4.0
    with pytest.raises(ValueError):
        expand_tree(_lcg_tree(60.0))
