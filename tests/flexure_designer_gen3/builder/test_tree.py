"""Tests for builder/tree.py — P1 of the generative composition search spec.

Exit criterion: the known recipe winners reproduce exactly as depth-2 trees.

Coverage:
  REPRODUCTION — compound parallelogram (nest_series) and lever→guide chain
    (nest_chained) expanded from Trees equal the Compositions built directly
    via nest().
  JSON round-trip — tree → dict → tree → expand equals the direct build;
    the dict survives json.dumps / json.loads.
  Guards — unknown leaf kind, unknown op, and depth-4 tree are all rejected
    with informative errors.
  Physics smoke — expand one tree, lower + linear-solve, assert it converges.
"""
import json

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.recipes import build_guide, build_lever
from flexure_designer_gen3.builder.tree import (
    LEAF_BUILDERS,
    Leaf,
    Node,
    expand_tree,
    flat_to_tree,
    flat_proposal_to_tree_dict,
    tree_from_dict,
    tree_from_json,
    tree_to_dict,
    tree_to_json,
)
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# ---------------------------------------------------------------------------
# Shared fixture params
# ---------------------------------------------------------------------------

_CP_OUTER = {
    "blade_len_mm": CP["outer_blade_len_mm"],
    "blade_t_mm": CP["outer_blade_t_mm"],
    "span_mm": CP["outer_span_mm"],
}
_CP_INNER = {
    "blade_len_mm": CP["inner_blade_len_mm"],
    "blade_t_mm": CP["inner_blade_t_mm"],
    "span_mm": CP["inner_span_mm"],
}

_LEVER_P = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE_Y_P = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y"}


# ---------------------------------------------------------------------------
# REPRODUCTION tests (P1 exit criterion)
# ---------------------------------------------------------------------------

def test_reproduce_compound_parallelogram():
    """Depth-2 nest_series tree must expand to the same Composition as nest() directly.

    Mirror of test_recipes.py::test_recipe_reproduces_compound — the reference
    build uses build_guide(outer) + build_guide(inner) + nest(..., 'stage', placement=None).
    """
    # Direct build (reference)
    direct = nest(
        build_guide(_CP_OUTER),
        build_guide(_CP_INNER),
        "stage",
        placement=None,
    )

    # Tree build
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        host_body_id="stage",
    )
    expanded = expand_tree(tree)

    assert expanded == direct, (
        "Expanded compound parallelogram tree does not equal direct nest() build. "
        f"Expanded label: {expanded.label!r}, direct label: {direct.label!r}"
    )


def test_reproduce_chained_lever_guide():
    """Depth-2 nest_chained tree must expand to the same Composition as nest() directly.

    Mirror of test_chained.py::test_chained_lever_guide_amplifies_cleanly — the
    reference build uses build_lever + build_guide(motion_axis='y') + nest(mode='chained').
    """
    _GUIDE_Y_PARAMS = {k: v for k, v in _GUIDE_Y_P.items() if k != "motion_axis"}

    # Direct build (reference) — motion_axis passed explicitly
    direct = nest(
        build_lever(_LEVER_P),
        build_guide(_GUIDE_Y_PARAMS, motion_axis="y"),
        mode="chained",
        placement=None,
    )

    # Tree build — motion_axis is encoded in params dict, consumed by _build_guide_leaf
    tree = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
    )
    expanded = expand_tree(tree)

    assert expanded == direct, (
        "Expanded chained lever→guide tree does not equal direct nest() build. "
        f"Expanded label: {expanded.label!r}, direct label: {direct.label!r}"
    )


# ---------------------------------------------------------------------------
# JSON round-trip tests
# ---------------------------------------------------------------------------

def test_json_roundtrip_nest_series():
    """tree → dict → tree → expand gives the same Composition (nest_series)."""
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER),
        inner=Leaf(kind="guide", params=_CP_INNER),
        host_body_id="stage",
    )
    direct = expand_tree(tree)
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    via_rt = expand_tree(restored)
    assert via_rt == direct


def test_json_roundtrip_nest_chained():
    """tree → dict → tree → expand gives the same Composition (nest_chained)."""
    tree = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
    )
    direct = expand_tree(tree)
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    via_rt = expand_tree(restored)
    assert via_rt == direct


def test_json_dumps_loads_roundtrip():
    """tree_to_json → json.dumps(→ no-op) → json.loads → tree_from_json is lossless."""
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="my_outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="my_inner"),
        host_body_id="stage",
        label="compound_test",
    )
    json_str = tree_to_json(tree)
    # Survive a full json.dumps/loads cycle (e.g., for network transport)
    json_str2 = json.dumps(json.loads(json_str))
    restored = tree_from_json(json_str2)
    assert expand_tree(restored) == expand_tree(tree)


def test_version_field_present():
    """tree_to_dict must include 'version': 1 at the top level."""
    tree = Leaf(kind="guide", params=_CP_OUTER)
    d = tree_to_dict(tree)
    assert d.get("version") == 1


def test_version_mismatch_rejected():
    """tree_from_dict rejects dicts with a wrong version field."""
    tree = Leaf(kind="guide", params=_CP_OUTER)
    d = tree_to_dict(tree)
    d["version"] = 99
    with pytest.raises(ValueError, match="version"):
        tree_from_dict(d)


# ---------------------------------------------------------------------------
# Guard tests (proposer hallucination guard)
# ---------------------------------------------------------------------------

def test_unknown_leaf_kind_rejected():
    """An unknown leaf kind must raise ValueError naming valid options."""
    tree = Leaf(kind="banana_flexure", params={})
    with pytest.raises(ValueError, match="Valid kinds"):
        expand_tree(tree)


def test_unknown_op_rejected_at_expand():
    """An unknown op inside a Node must raise ValueError."""
    # We can't build a Node with a bad op via the dataclass (frozen=True uses str),
    # so we test via from_dict instead.
    d = {
        "version": 1,
        "tree": {
            "type": "node",
            "op": "invented_op",
            "outer": {"type": "leaf", "kind": "guide", "params": _CP_OUTER},
            "inner": {"type": "leaf", "kind": "guide", "params": _CP_INNER},
        },
    }
    with pytest.raises(ValueError, match="Valid ops"):
        tree_from_dict(d)


def test_unknown_leaf_kind_rejected_at_from_dict():
    """tree_from_dict rejects unknown leaf kinds (hallucination guard)."""
    d = {
        "version": 1,
        "tree": {"type": "leaf", "kind": "nonexistent_primitive", "params": {}},
    }
    with pytest.raises(ValueError, match="Valid kinds"):
        tree_from_dict(d)


def test_depth_4_tree_rejected():
    """A tree with depth 4 must raise ValueError from expand_tree."""
    leaf = Leaf(kind="guide", params=_CP_OUTER)
    # Build depth 4: Node(Node(Node(Leaf, Leaf), Leaf), Leaf)
    depth2 = Node(op="nest_series", outer=leaf, inner=leaf, host_body_id="stage")
    depth3 = Node(op="nest_series", outer=depth2, inner=leaf, host_body_id="stage")
    depth4 = Node(op="nest_series", outer=depth3, inner=leaf, host_body_id="stage")
    with pytest.raises(ValueError, match="depth"):
        expand_tree(depth4)


def test_depth_3_tree_allowed():
    """A tree with depth exactly 3 must NOT raise (boundary case)."""
    leaf = Leaf(kind="guide", params=_CP_OUTER)
    depth2 = Node(op="nest_series", outer=leaf, inner=leaf, host_body_id="stage")
    depth3 = Node(op="nest_series", outer=depth2, inner=leaf, host_body_id="stage")
    # Should not raise; may fail physics but not the depth guard
    try:
        expand_tree(depth3)
    except ValueError as e:
        if "depth" in str(e).lower():
            raise AssertionError(f"Depth 3 should not be rejected by the cap: {e}") from e
        # Other ValueErrors (physics/geometry) are acceptable here


def test_nest_series_missing_host_body_id_rejected():
    """nest_series without host_body_id must raise a helpful error."""
    tree = Node(op="nest_series", outer=Leaf(kind="guide", params=_CP_OUTER),
                inner=Leaf(kind="guide", params=_CP_INNER), host_body_id=None)
    with pytest.raises(ValueError, match="host_body_id"):
        expand_tree(tree)


# ---------------------------------------------------------------------------
# Leaf builder registry smoke
# ---------------------------------------------------------------------------

def test_leaf_builders_registry_entries():
    """LEAF_BUILDERS must contain 'guide', 'lever', and 'compound_parallelogram'."""
    assert "guide" in LEAF_BUILDERS
    assert "lever" in LEAF_BUILDERS
    assert "compound_parallelogram" in LEAF_BUILDERS


def test_leaf_guide_builds():
    """Guide leaf builder produces a Composition matching build_guide directly."""
    comp = LEAF_BUILDERS["guide"](_CP_OUTER)
    ref = build_guide(_CP_OUTER)
    assert comp == ref


def test_leaf_lever_builds():
    """Lever leaf builder produces a Composition matching build_lever directly."""
    comp = LEAF_BUILDERS["lever"](_LEVER_P)
    ref = build_lever(_LEVER_P)
    assert comp == ref


def test_leaf_guide_y_motion_axis():
    """Guide leaf with motion_axis='y' in params routes correctly."""
    comp = LEAF_BUILDERS["guide"](_GUIDE_Y_P)
    params_without_axis = {k: v for k, v in _GUIDE_Y_P.items() if k != "motion_axis"}
    ref = build_guide(params_without_axis, motion_axis="y")
    assert comp == ref


# ---------------------------------------------------------------------------
# Physics smoke test
# ---------------------------------------------------------------------------

def test_expanded_tree_is_solvable():
    """Expand a compound-parallelogram tree, lower it, and linear-solve it.

    Proves that trees produced by expand_tree are valid Compositions that can
    be lowered to a solvable FE model — not just constructible.
    """
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER),
        inner=Leaf(kind="guide", params=_CP_INNER),
        host_body_id="stage",
    )
    comp = expand_tree(tree)
    lo = lower_composition_to_model(comp)  # raises if graph is disconnected
    res = solve_linear_frame(
        lo.model,
        loads=lo.base_loads,
        fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    assert res.displacements_mm is not None
    assert len(res.displacements_mm) > 0


# ---------------------------------------------------------------------------
# flat_to_tree tests
# ---------------------------------------------------------------------------
# Helpers — shared flat-format fixtures

def _null_params() -> dict:
    return {
        "blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0, "motion_axis": "x",
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }


def _lever_params(in_mm: float = 8.0, out_mm: float = 24.0) -> dict:
    return {
        "blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0, "motion_axis": "x",
        "input_arm_mm": in_mm, "output_arm_mm": out_mm,
        "hinge_len_mm": 5.0, "hinge_t_mm": 0.5,
    }


def _guide_params(axis: str = "y") -> dict:
    return {
        "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": axis,
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }


def _flat_leaf(node_id: int, kind: str, params: dict, label: str = "") -> dict:
    return {
        "id": node_id, "kind": kind, "op": "none", "params": params,
        "motion_axis": params.get("motion_axis", "x"),
        "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
        "outer_child": -1, "inner_child": -1, "label": label,
    }


def _flat_op(
    node_id: int, op: str, outer_child: int, inner_child: int,
    coupler_len: float = -1.0, coupler_t: float = -1.0, label: str = "",
) -> dict:
    return {
        "id": node_id, "kind": "op", "op": op, "params": _null_params(),
        "motion_axis": "x",
        "coupler_len_mm": coupler_len, "coupler_t_mm": coupler_t,
        "outer_child": outer_child, "inner_child": inner_child, "label": label,
    }


# --- CONTEXT-PACK EXAMPLE A: depth-3 chained(lever, chained(lever, guide)) ---

_DEPTH3_FLAT = {
    "nodes": [
        _flat_op(0, "nest_chained", outer_child=1, inner_child=2,
                 coupler_len=6.0, coupler_t=0.3, label="outer_chain"),
        _flat_leaf(1, "lever", _lever_params(), label="first_lever"),
        _flat_op(2, "nest_chained", outer_child=3, inner_child=4,
                 coupler_len=6.0, coupler_t=0.3, label="inner_chain"),
        _flat_leaf(3, "lever", _lever_params(), label="second_lever"),
        _flat_leaf(4, "guide", _guide_params("y"), label="final_guide"),
    ],
    "root": 0,
    "label": "two_lever_cascade_9x",
    "rationale": "Two levers chained into a guide; ~9x predicted.",
    "predicted_gain_output_over_input": 9.0,
}


def test_flat_to_tree_depth3_roundtrip():
    """The depth-3 chained(lever, chained(lever, guide)) flat example converts to a tree
    whose tree_to_dict round-trips through tree_from_dict successfully (depth-3 exit criterion).
    """
    tree, err = flat_to_tree(_DEPTH3_FLAT)
    assert tree is not None, f"flat_to_tree rejected depth-3 example: {err}"
    assert err is None

    # tree_to_dict → tree_from_dict round-trip must be lossless.
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    assert tree_to_dict(restored) == d, "tree_to_dict round-trip is not lossless"

    # Must be a 3-node binary structure: root Node → (Leaf, Node) → (Leaf, Leaf).
    from flexure_designer_gen3.builder.tree import Node as TNode, Leaf as TLeaf
    assert isinstance(tree, TNode), "root must be a Node"
    assert isinstance(tree.outer, TLeaf), "root.outer must be a Leaf (first lever)"
    assert isinstance(tree.inner, TNode), "root.inner must be a Node (inner chain)"
    assert isinstance(tree.inner.outer, TLeaf), "inner.outer must be a Leaf (second lever)"
    assert isinstance(tree.inner.inner, TLeaf), "inner.inner must be a Leaf (guide)"


def test_flat_to_tree_depth3_expand_does_not_raise():
    """The depth-3 flat example converts to a tree that expand_tree accepts (no depth error)."""
    tree, err = flat_to_tree(_DEPTH3_FLAT)
    assert tree is not None, f"flat_to_tree rejected: {err}"
    # expand_tree may raise physics errors but must NOT raise a depth-cap error.
    try:
        expand_tree(tree)
    except ValueError as exc:
        if "depth" in str(exc).lower() and "cap" in str(exc).lower():
            raise AssertionError(f"Depth-3 tree unexpectedly rejected by depth cap: {exc}") from exc


def test_flat_to_tree_depth2_compound_parallelogram():
    """Depth-2 compound parallelogram flat example converts correctly."""
    flat = {
        "nodes": [
            _flat_op(0, "nest_series", outer_child=1, inner_child=2,
                     coupler_len=-1.0, coupler_t=-1.0, label="compound_para"),
            _flat_leaf(1, "guide", _guide_params("y"), label="outer_guide"),
            _flat_leaf(2, "guide", _guide_params("y"), label="inner_guide"),
        ],
        "root": 0,
        "label": "compound_parallelogram",
        "rationale": "Two guides in series.",
        "predicted_gain_output_over_input": 1.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is not None, f"flat_to_tree rejected depth-2 flat: {err}"

    from flexure_designer_gen3.builder.tree import Node as TNode
    assert isinstance(tree, TNode)
    assert tree.op == "nest_series"
    # Round-trip through tree_from_dict.
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    assert tree_to_dict(restored) == d


def test_flat_to_tree_depth4_rejected():
    """A flat proposal whose tree has depth 4 must be rejected with a depth message."""
    # depth-4: op0(leaf1, op2(leaf3, op4(leaf5, leaf6)))
    flat = {
        "nodes": [
            _flat_op(0, "nest_series", 1, 2, label="d4_root"),
            _flat_leaf(1, "guide", _guide_params(), label="leaf1"),
            _flat_op(2, "nest_series", 3, 4, label="d3_op"),
            _flat_leaf(3, "guide", _guide_params(), label="leaf3"),
            _flat_op(4, "nest_series", 5, 6, label="d2_op"),
            _flat_leaf(5, "guide", _guide_params(), label="leaf5"),
            _flat_leaf(6, "guide", _guide_params(), label="leaf6"),
        ],
        "root": 0,
        "label": "too_deep",
        "rationale": "depth 4",
        "predicted_gain_output_over_input": 1.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is None, f"Expected rejection for depth-4 flat, got tree: {tree}"
    assert err is not None
    assert "depth" in err.lower(), f"Error message should mention 'depth': {err!r}"


def test_flat_to_tree_bad_child_index_rejected():
    """An op node with outer_child outside [0, n-1] must be rejected."""
    flat = {
        "nodes": [
            _flat_op(0, "nest_chained", outer_child=1, inner_child=99,
                     coupler_len=6.0, coupler_t=0.3),
            _flat_leaf(1, "lever", _lever_params()),
        ],
        "root": 0,
        "label": "bad_child",
        "rationale": "bad",
        "predicted_gain_output_over_input": 0.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is None, "Expected rejection for out-of-range child index"
    assert err is not None
    assert "99" in err or "out of range" in err, f"Error message unexpected: {err!r}"


def test_flat_to_tree_cycle_rejected():
    """A flat proposal with a cycle must be rejected."""
    # op0 → (leaf1, op2); op2 → (leaf3, op0) — op0 and op2 form a cycle.
    flat = {
        "nodes": [
            _flat_op(0, "nest_chained", outer_child=1, inner_child=2,
                     coupler_len=6.0, coupler_t=0.3, label="op0"),
            _flat_leaf(1, "lever", _lever_params(), label="leaf1"),
            _flat_op(2, "nest_chained", outer_child=3, inner_child=0,
                     coupler_len=6.0, coupler_t=0.3, label="op2"),  # points back to op0
            _flat_leaf(3, "lever", _lever_params(), label="leaf3"),
        ],
        "root": 0,
        "label": "cycle",
        "rationale": "cycle",
        "predicted_gain_output_over_input": 0.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is None, "Expected rejection for cyclic flat proposal"
    assert err is not None
    assert "cycle" in err.lower(), f"Error message should mention 'cycle': {err!r}"


def test_flat_to_tree_self_reference_rejected():
    """An op node with outer_child == self must be rejected."""
    flat = {
        "nodes": [
            _flat_op(0, "nest_series", outer_child=0, inner_child=1,
                     label="self_ref"),
            _flat_leaf(1, "guide", _guide_params()),
        ],
        "root": 0,
        "label": "self_ref",
        "rationale": "self",
        "predicted_gain_output_over_input": 0.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is None, "Expected rejection for self-referencing node"
    assert err is not None
    assert "self" in err.lower() or "self-reference" in err.lower(), (
        f"Error message should mention self-reference: {err!r}"
    )


def test_flat_to_tree_unknown_kind_rejected():
    """A flat proposal with an unknown leaf kind must be rejected."""
    flat = {
        "nodes": [
            _flat_leaf(0, "hallucinated_primitive", _null_params()),
        ],
        "root": 0,
        "label": "bad_kind",
        "rationale": "bad",
        "predicted_gain_output_over_input": 0.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is None, "Expected rejection for unknown kind"
    assert err is not None


def test_flat_proposal_to_tree_dict_success():
    """flat_proposal_to_tree_dict returns a version-1 tree dict for a valid flat proposal."""
    d = flat_proposal_to_tree_dict(_DEPTH3_FLAT)
    assert d.get("version") == 1
    assert "tree" in d
    # Must survive tree_from_dict (the hallucination guard).
    restored = tree_from_dict(d)
    assert tree_to_dict(restored) == d


def test_flat_proposal_to_tree_dict_raises_on_invalid():
    """flat_proposal_to_tree_dict raises ValueError for an invalid flat proposal."""
    bad_flat = {
        "nodes": [],
        "root": 0,
        "label": "empty",
        "rationale": "empty",
        "predicted_gain_output_over_input": 0.0,
    }
    import pytest
    with pytest.raises(ValueError, match="flat_to_tree"):
        flat_proposal_to_tree_dict(bad_flat)


# ---------------------------------------------------------------------------
# compound_parallelogram leaf kind tests
# ---------------------------------------------------------------------------

# Canonical compound params mapped through the unified 8-key schema.
# blade_len_mm → outer_blade_len, blade_t_mm → outer_blade_t, span_mm → outer_span,
# input_arm_mm → inner_blade_len, output_arm_mm → inner_blade_t, hinge_len_mm → inner_span.
_CP_LEAF_PARAMS = {
    "blade_len_mm":   CP["outer_blade_len_mm"],
    "blade_t_mm":     CP["outer_blade_t_mm"],
    "span_mm":        CP["outer_span_mm"],
    "input_arm_mm":   CP["inner_blade_len_mm"],
    "output_arm_mm":  CP["inner_blade_t_mm"],
    "hinge_len_mm":   CP["inner_span_mm"],
    "hinge_t_mm":     0.0,
    "motion_axis":    "x",
}


def test_compound_parallelogram_leaf_builds():
    """compound_parallelogram leaf builder produces a Composition with proper anchors."""
    comp = LEAF_BUILDERS["compound_parallelogram"](_CP_LEAF_PARAMS)
    roles = {a.role for a in comp.anchors}
    assert "input" in roles
    assert "output" in roles
    assert "mount" in roles
    iids = {m.instance_id for m in comp.modules}
    assert "stage1" in iids, f"stage1 not in modules: {iids}"


def test_compound_parallelogram_leaf_json_roundtrip():
    """Leaf(kind='compound_parallelogram') round-trips through tree_to_dict/tree_from_dict."""
    tree = Leaf(kind="compound_parallelogram", params=_CP_LEAF_PARAMS, label="cp_leaf")
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    assert tree_to_dict(restored) == d
    # Must expand to a solvable composition
    comp = expand_tree(restored)
    assert comp is not None


def test_compound_parallelogram_leaf_dict_roundtrip():
    """Leaf dict (type=leaf, kind=compound_parallelogram) round-trips through tree_from_dict."""
    d = {
        "version": 1,
        "tree": {
            "type": "leaf",
            "kind": "compound_parallelogram",
            "params": _CP_LEAF_PARAMS,
            "label": "cp_leaf",
        },
    }
    tree = tree_from_dict(d)
    assert isinstance(tree, Leaf)
    assert tree.kind == "compound_parallelogram"
    # Re-serialize must produce a valid round-trip
    assert tree_to_dict(tree)["tree"]["kind"] == "compound_parallelogram"


def test_compound_parallelogram_flat_leaf_roundtrip():
    """Flat-format compound_parallelogram leaf converts to tree and round-trips."""
    flat = {
        "nodes": [
            _flat_leaf(0, "compound_parallelogram", _CP_LEAF_PARAMS, label="cp"),
        ],
        "root": 0,
        "label": "compound_para_leaf",
        "rationale": "standalone compound parallelogram leaf",
        "predicted_gain_output_over_input": 1.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is not None, f"flat_to_tree rejected compound_parallelogram leaf: {err}"
    assert err is None
    assert isinstance(tree, Leaf)
    assert tree.kind == "compound_parallelogram"
    # Round-trip through tree_from_dict
    d = tree_to_dict(tree)
    restored = tree_from_dict(d)
    assert tree_to_dict(restored) == d


def test_depth2_lever_chained_compound_parallelogram_flat():
    """Depth-2 nest_chained(lever, compound_parallelogram) flat proposal is accepted."""
    flat = {
        "nodes": [
            _flat_op(0, "nest_chained", outer_child=1, inner_child=2,
                     coupler_len=6.0, coupler_t=0.3, label="root"),
            _flat_leaf(1, "lever", _lever_params(), label="lever"),
            _flat_leaf(2, "compound_parallelogram", _CP_LEAF_PARAMS, label="cp"),
        ],
        "root": 0,
        "label": "lever_cp_chained",
        "rationale": "lever chained into compound_parallelogram for clean amplified output",
        "predicted_gain_output_over_input": 3.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is not None, f"flat_to_tree rejected lever+cp chained: {err}"
    assert err is None
    # Must expand without raising (physics may or may not fail, but structure must be valid)
    try:
        comp = expand_tree(tree)
        assert comp is not None
    except ValueError as exc:
        if "depth" in str(exc).lower():
            raise AssertionError(f"Depth rejection unexpected for depth-2: {exc}") from exc
        # Other physics errors are acceptable in this structural test


def test_compound_parallelogram_host_body_id_inferred_in_flat():
    """flat_to_tree infers host_body_id='stage1' for nest_series with compound_parallelogram outer."""
    flat = {
        "nodes": [
            _flat_op(0, "nest_series", outer_child=1, inner_child=2,
                     label="cp_outer_series"),
            _flat_leaf(1, "compound_parallelogram", _CP_LEAF_PARAMS, label="cp_outer"),
            _flat_leaf(2, "guide", _guide_params("x"), label="inner_guide"),
        ],
        "root": 0,
        "label": "cp_nesting_guide",
        "rationale": "compound as outer in series nest",
        "predicted_gain_output_over_input": 1.0,
    }
    tree, err = flat_to_tree(flat)
    assert tree is not None, f"flat_to_tree rejected cp outer series: {err}"
    from flexure_designer_gen3.builder.tree import Node as TNode
    assert isinstance(tree, TNode)
    assert tree.host_body_id == "stage1", (
        f"Expected host_body_id='stage1' for compound_parallelogram outer, "
        f"got {tree.host_body_id!r}"
    )
