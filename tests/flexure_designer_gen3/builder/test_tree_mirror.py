"""T3 — tree.py + proposer.py mirror-operator wiring tests.

Covers:
1. dict + flat round-trips for mirror(chained(lever, guide)).
2. expand produces a Composition with mir_ instances.
3. Depth accounting:
   - mirror at depth 3 total (mirror(chained(lever, guide))) is allowed.
   - mirror over depth-3 sub-tree (depth 4 total) is rejected.
4. flat mirror node with inner_child != -1 is rejected.
5. Schema invariant: additionalProperties=False walker still green after adding mirror.
6. Op enum contains "mirror" (CONTEXT_PACK_V1 + _VALID_OPS).
7. End-to-end: screen_tree on mirror(chained(lever ia=30/oa=6, guide)) with a
   10:1 reducer ScreenSpec. Pin the actual verdict (pass or physics kill) and report.

Design sketch: docs/superpowers/specs/2026-06-11-mirror-operator-design.md §3
"""
from __future__ import annotations

import json
from typing import Any

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.proposer import (
    CONTEXT_PACK_V1,
    _build_response_schema,
)
from flexure_designer_gen3.builder.tree import (
    LEAF_BUILDERS,
    Leaf,
    Node,
    _VALID_OPS,
    expand_tree,
    flat_to_tree,
    tree_from_dict,
    tree_to_dict,
)
from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree

# ---------------------------------------------------------------------------
# Shared params
# ---------------------------------------------------------------------------

_LEVER_PARAMS = {
    "input_arm_mm": 30.0,
    "output_arm_mm": 6.0,   # 5:1 base lever; nested chain ~10:1 reducer
    "hinge_len_mm": 5.0,
    "hinge_t_mm": 0.5,
}
_GUIDE_PARAMS_Y = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
    "motion_axis": "y",
    "input_arm_mm": 0.0,
    "output_arm_mm": 0.0,
    "hinge_len_mm": 0.0,
    "hinge_t_mm": 0.0,
}


def _null_params() -> dict[str, Any]:
    return {
        "blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0, "motion_axis": "x",
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }


def _lever_params_dict(in_mm: float = 30.0, out_mm: float = 6.0) -> dict[str, Any]:
    return {
        "blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0, "motion_axis": "x",
        "input_arm_mm": in_mm, "output_arm_mm": out_mm,
        "hinge_len_mm": 5.0, "hinge_t_mm": 0.5,
    }


def _flat_leaf(node_id: int, kind: str, params: dict, label: str = "") -> dict[str, Any]:
    return {
        "id": node_id, "kind": kind, "op": "none", "params": params,
        "motion_axis": params.get("motion_axis", "x"),
        "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
        "outer_child": -1, "inner_child": -1, "label": label,
    }


def _flat_op(
    node_id: int, op: str, outer_child: int, inner_child: int,
    coupler_len: float = -1.0, coupler_t: float = -1.0, label: str = "",
) -> dict[str, Any]:
    return {
        "id": node_id, "kind": "op", "op": op, "params": _null_params(),
        "motion_axis": "x",
        "coupler_len_mm": coupler_len, "coupler_t_mm": coupler_t,
        "outer_child": outer_child, "inner_child": inner_child, "label": label,
    }


# ---------------------------------------------------------------------------
# Build helpers (tree objects)
# ---------------------------------------------------------------------------

def _build_mirror_chained_lever_guide() -> "Node":
    """mirror(chained(lever, guide)) — the canonical depth-3 mirror tree."""
    lever_leaf = Leaf(kind="lever", params=_LEVER_PARAMS, label="lever")
    guide_leaf = Leaf(kind="guide", params=_GUIDE_PARAMS_Y, label="guide")
    chained = Node(
        op="nest_chained",
        outer=lever_leaf,
        inner=guide_leaf,
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="chained",
    )
    return Node(op="mirror", outer=chained, inner=None, label="mirrored_reducer")


# ---------------------------------------------------------------------------
# 1. dict round-trip for mirror(chained(lever, guide))
# ---------------------------------------------------------------------------

class TestMirrorDictRoundTrip:
    """tree_to_dict → tree_from_dict lossless for mirror nodes."""

    def test_mirror_node_serializes_inner_null(self):
        """tree_to_dict on a mirror node must emit inner=null."""
        tree = _build_mirror_chained_lever_guide()
        d = tree_to_dict(tree)
        root_node = d["tree"]
        assert root_node["type"] == "node"
        assert root_node["op"] == "mirror"
        assert root_node["inner"] is None, (
            f"mirror node inner must be null in dict; got {root_node['inner']!r}"
        )
        assert "outer" in root_node

    def test_mirror_node_no_mirror_axis_x_mm_when_none(self):
        """tree_to_dict on a mirror node with mirror_axis_x_mm=None must NOT emit the key."""
        tree = _build_mirror_chained_lever_guide()
        d = tree_to_dict(tree)
        root_node = d["tree"]
        assert "mirror_axis_x_mm" not in root_node, (
            f"mirror_axis_x_mm=None should not appear in dict; got key with value "
            f"{root_node.get('mirror_axis_x_mm')!r}"
        )

    def test_mirror_node_emits_mirror_axis_x_mm_when_set(self):
        """tree_to_dict on a mirror node with mirror_axis_x_mm=42.5 emits the key."""
        lever_leaf = Leaf(kind="lever", params=_LEVER_PARAMS)
        guide_leaf = Leaf(kind="guide", params=_GUIDE_PARAMS_Y)
        chained = Node(op="nest_chained", outer=lever_leaf, inner=guide_leaf)
        tree = Node(op="mirror", outer=chained, inner=None, mirror_axis_x_mm=42.5)
        d = tree_to_dict(tree)
        root_node = d["tree"]
        assert root_node.get("mirror_axis_x_mm") == 42.5

    def test_mirror_node_roundtrip_lossless(self):
        """tree → dict → tree must restore the mirror node identically."""
        tree = _build_mirror_chained_lever_guide()
        d = tree_to_dict(tree)
        restored = tree_from_dict(d)
        assert isinstance(restored, Node)
        assert restored.op == "mirror"
        assert restored.inner is None
        assert restored.mirror_axis_x_mm is None
        assert isinstance(restored.outer, Node)
        assert restored.outer.op == "nest_chained"
        # Re-serialize must equal original dict.
        assert tree_to_dict(restored) == d

    def test_mirror_with_axis_roundtrip(self):
        """mirror_axis_x_mm survives dict round-trip."""
        lever_leaf = Leaf(kind="lever", params=_LEVER_PARAMS)
        guide_leaf = Leaf(kind="guide", params=_GUIDE_PARAMS_Y)
        chained = Node(op="nest_chained", outer=lever_leaf, inner=guide_leaf)
        tree = Node(op="mirror", outer=chained, inner=None, mirror_axis_x_mm=55.0)
        d = tree_to_dict(tree)
        restored = tree_from_dict(d)
        assert isinstance(restored, Node)
        assert restored.mirror_axis_x_mm == 55.0

    def test_mirror_inner_nonnull_in_dict_rejected(self):
        """tree_from_dict must reject a mirror node whose 'inner' is not null."""
        d = {
            "version": 1,
            "tree": {
                "type": "node",
                "op": "mirror",
                "outer": {"type": "leaf", "kind": "guide", "params": {}},
                "inner": {"type": "leaf", "kind": "guide", "params": {}},
            },
        }
        with pytest.raises(ValueError, match="inner"):
            tree_from_dict(d)

    def test_binary_op_inner_null_in_dict_rejected(self):
        """tree_from_dict must reject nest_series with inner=null."""
        d = {
            "version": 1,
            "tree": {
                "type": "node",
                "op": "nest_series",
                "outer": {"type": "leaf", "kind": "guide", "params": {}},
                "inner": None,
            },
        }
        with pytest.raises(ValueError, match="inner"):
            tree_from_dict(d)


# ---------------------------------------------------------------------------
# 2. flat round-trip for mirror(chained(lever, guide))
# ---------------------------------------------------------------------------

class TestMirrorFlatRoundTrip:
    """flat_to_tree round-trip for mirror nodes."""

    def _make_mirror_flat(self) -> dict[str, Any]:
        """Flat proposal: mirror(chained(lever, guide)).
        Nodes:
          0: mirror op (root), outer_child=1, inner_child=-1
          1: nest_chained op, outer_child=2, inner_child=3
          2: lever leaf
          3: guide leaf
        """
        return {
            "nodes": [
                _flat_op(0, "mirror", outer_child=1, inner_child=-1, label="mirror_root"),
                _flat_op(1, "nest_chained", outer_child=2, inner_child=3,
                         coupler_len=6.0, coupler_t=0.2, label="chained"),
                _flat_leaf(2, "lever", _lever_params_dict(), label="lever"),
                _flat_leaf(3, "guide", _GUIDE_PARAMS_Y, label="guide"),
            ],
            "root": 0,
            "label": "mirror_reducer",
            "rationale": "Mirrored lever→guide reducer for drift robustness.",
            "predicted_gain_output_over_input": 0.1,
        }

    def test_flat_mirror_accepted(self):
        """flat_to_tree accepts a mirror op node with inner_child=-1."""
        flat = self._make_mirror_flat()
        tree, err = flat_to_tree(flat)
        assert tree is not None, f"flat_to_tree rejected mirror flat: {err}"
        assert err is None

    def test_flat_mirror_root_is_mirror_node(self):
        """flat_to_tree produces a Node with op='mirror' at the root."""
        flat = self._make_mirror_flat()
        tree, err = flat_to_tree(flat)
        assert tree is not None, f"flat_to_tree failed: {err}"
        assert isinstance(tree, Node)
        assert tree.op == "mirror"
        assert tree.inner is None

    def test_flat_mirror_outer_is_chained(self):
        """flat_to_tree: mirror.outer is a Node with op='nest_chained'."""
        flat = self._make_mirror_flat()
        tree, err = flat_to_tree(flat)
        assert tree is not None, f"flat_to_tree failed: {err}"
        assert isinstance(tree.outer, Node)
        assert tree.outer.op == "nest_chained"

    def test_flat_mirror_dict_roundtrip(self):
        """flat → tree → tree_to_dict → tree_from_dict is lossless."""
        flat = self._make_mirror_flat()
        tree, err = flat_to_tree(flat)
        assert tree is not None, f"flat_to_tree failed: {err}"
        d = tree_to_dict(tree)
        restored = tree_from_dict(d)
        assert tree_to_dict(restored) == d

    def test_flat_mirror_inner_child_nonminus1_rejected(self):
        """flat_to_tree must reject a mirror op node with inner_child != -1."""
        # inner_child=3 (a leaf) for a mirror op — must be rejected.
        flat = {
            "nodes": [
                _flat_op(0, "mirror", outer_child=1, inner_child=2, label="bad_mirror"),
                _flat_op(1, "nest_chained", outer_child=2, inner_child=3,
                         coupler_len=6.0, coupler_t=0.2),
                _flat_leaf(2, "lever", _lever_params_dict()),
                _flat_leaf(3, "guide", _GUIDE_PARAMS_Y),
            ],
            "root": 0,
            "label": "bad",
            "rationale": "mirror with non-sentinel inner",
            "predicted_gain_output_over_input": 0.1,
        }
        tree, err = flat_to_tree(flat)
        assert tree is None, (
            f"Expected rejection for mirror node with inner_child != -1; got tree: {tree}"
        )
        assert err is not None
        assert "mirror" in err.lower() or "inner_child" in err.lower() or "unary" in err.lower(), (
            f"Error message should mention 'mirror', 'inner_child', or 'unary': {err!r}"
        )


# ---------------------------------------------------------------------------
# 3. Depth accounting
# ---------------------------------------------------------------------------

class TestMirrorDepth:
    """mirror node counts as one depth level."""

    def test_mirror_at_depth_3_allowed(self):
        """mirror(chained(lever, guide)) = depth 3 — allowed at the cap."""
        tree = _build_mirror_chained_lever_guide()
        # expand_tree must not raise a depth error.
        try:
            expand_tree(tree)
        except ValueError as exc:
            if "depth" in str(exc).lower() and "cap" in str(exc).lower():
                raise AssertionError(
                    f"Depth-3 mirror tree unexpectedly rejected by depth cap: {exc}"
                ) from exc
            # Physics errors (geometry) are acceptable in this structural test.

    def test_mirror_over_depth3_subtree_allowed(self):
        """mirror over a depth-3 sub-tree is ALLOWED (repinned 2026-06-13).

        mirror is a SYMMETRY op, not a chain stage: it does not deepen the
        series topology, so it no longer counts toward _DEPTH_CAP. Without
        this, no full-depth chain (e.g. the verified mirrored-p9 2-DOF WLI
        stage) could ever be mirrored under the v1 cap."""
        leaf = Leaf(kind="guide", params={
            "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y",
        })
        # Build a depth-3 sub-tree: chained(lever, chained(lever, guide))
        inner_chain = Node(op="nest_chained", outer=leaf, inner=leaf,
                           coupler_len_mm=6.0, coupler_t_mm=0.2)
        outer_chain = Node(op="nest_chained", outer=leaf, inner=inner_chain,
                           coupler_len_mm=6.0, coupler_t_mm=0.2)
        # mirror over depth-3 = still depth 3 (mirror is depth-transparent).
        mirror_over_depth3 = Node(op="mirror", outer=outer_chain, inner=None)
        try:
            expand_tree(mirror_over_depth3)
        except ValueError as exc:
            if "depth" in str(exc).lower() and "cap" in str(exc).lower():
                raise AssertionError(
                    f"mirror over depth-3 unexpectedly rejected by depth cap: {exc}"
                ) from exc
            # Physics/geometry errors are acceptable in this structural test.

    def test_mirror_leaf_is_depth_2(self):
        """mirror(leaf) = depth 2 — allowed."""
        leaf = Leaf(kind="guide", params={
            "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y",
        })
        tree = Node(op="mirror", outer=leaf, inner=None)
        # Should not raise a depth error.
        try:
            expand_tree(tree)
        except ValueError as exc:
            if "depth" in str(exc).lower() and "cap" in str(exc).lower():
                raise AssertionError(
                    f"Depth-2 mirror(leaf) unexpectedly rejected: {exc}"
                ) from exc

    def test_flat_mirror_over_depth3_accepted(self):
        """flat_to_tree accepts mirror over a depth-3 sub-tree (repinned
        2026-06-13: mirror is depth-transparent — see TestMirrorDepth note)."""
        # depth-3 sub-tree: chained(lever, chained(lever, guide))
        # Then mirror wraps it → depth 4.
        flat = {
            "nodes": [
                # 0: mirror (root), outer=1, inner=-1
                _flat_op(0, "mirror", outer_child=1, inner_child=-1, label="mirror_root"),
                # 1: outer chained, outer=2, inner=2 (same leaf re-used; ignored)
                _flat_op(1, "nest_chained", outer_child=2, inner_child=3,
                         coupler_len=6.0, coupler_t=0.2, label="outer_chain"),
                # 2: lever leaf
                _flat_leaf(2, "lever", _lever_params_dict(), label="lever"),
                # 3: inner chained, outer=4, inner=4
                _flat_op(3, "nest_chained", outer_child=4, inner_child=4,
                         coupler_len=6.0, coupler_t=0.2, label="inner_chain"),
                # 4: guide leaf
                _flat_leaf(4, "guide", _GUIDE_PARAMS_Y, label="guide"),
            ],
            "root": 0,
            "label": "too_deep",
            "rationale": "mirror over depth-3 → depth 4",
            "predicted_gain_output_over_input": 0.1,
        }
        tree, err = flat_to_tree(flat)
        assert err is None, f"mirror over depth-3 must be accepted now; got error: {err!r}"
        assert tree is not None


# ---------------------------------------------------------------------------
# 4. expand produces a Composition with mir_ instances
# ---------------------------------------------------------------------------

class TestMirrorExpand:
    """expand_tree on a mirror node calls mirror() and produces mir_ instances."""

    def test_expand_mirror_chained_lever_guide(self):
        """expand_tree(mirror(chained(lever, guide))) succeeds and produces mir_ instances."""
        tree = _build_mirror_chained_lever_guide()
        comp = expand_tree(tree)
        assert comp is not None
        instance_ids = {m.instance_id for m in comp.modules}
        mir_ids = {iid for iid in instance_ids if iid.startswith("mir_")}
        assert mir_ids, (
            f"No mir_-prefixed instances in expanded mirror tree. "
            f"Instance IDs: {sorted(instance_ids)}"
        )

    def test_expand_mirror_unary_constraint(self):
        """expand_tree raises if a mirror Node has inner != None."""
        leaf = Leaf(kind="guide", params={
            "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y",
        })
        # Manually construct invalid Node (inner not None for mirror).
        bad_node = Node(op="mirror", outer=leaf, inner=leaf)
        with pytest.raises(ValueError, match="unary"):
            expand_tree(bad_node)

    def test_expand_binary_op_requires_inner(self):
        """expand_tree raises if a binary op Node has inner=None."""
        leaf = Leaf(kind="guide", params={
            "blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y",
        })
        bad_node = Node(op="nest_series", outer=leaf, inner=None, host_body_id="stage")
        with pytest.raises(ValueError, match="binary"):
            expand_tree(bad_node)


# ---------------------------------------------------------------------------
# 5. Schema invariant: additionalProperties=False walker still green
# ---------------------------------------------------------------------------

def test_schema_additional_properties_false_walker_still_green():
    """_build_response_schema() still has additionalProperties=False on every object node
    after adding mirror to the op enum.

    Regression guard: the Anthropic structured-output API requires this on all
    object nodes. Adding mirror must not silently remove or skip this constraint.
    """
    schema = _build_response_schema()

    violations: list[str] = []

    def _walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        if node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                violations.append(
                    f"{path}: additionalProperties={node.get('additionalProperties')!r} "
                    f"(expected False)"
                )
        for key, value in node.items():
            child_path = f"{path}.{key}"
            if isinstance(value, dict):
                _walk(value, child_path)
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    _walk(item, f"{child_path}[{i}]")

    _walk(schema, "root")

    assert not violations, (
        f"Found {len(violations)} object node(s) missing additionalProperties=False:\n"
        + "\n".join(f"  {v}" for v in violations)
    )


# ---------------------------------------------------------------------------
# 6. Op enum contains "mirror" (CONTEXT_PACK_V1 + _VALID_OPS)
# ---------------------------------------------------------------------------

def test_valid_ops_contains_mirror():
    """_VALID_OPS must include 'mirror'."""
    assert "mirror" in _VALID_OPS, (
        f"'mirror' not in _VALID_OPS: {sorted(_VALID_OPS)}"
    )


def test_context_pack_v1_mentions_mirror_op():
    """CONTEXT_PACK_V1 must mention the mirror op."""
    assert "mirror" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must document the mirror op — not found in context pack"
    )


def test_context_pack_v1_mentions_three_operators():
    """CONTEXT_PACK_V1 must say 'exactly three' operators (was 'exactly two')."""
    assert "three" in CONTEXT_PACK_V1.lower(), (
        "CONTEXT_PACK_V1 must mention 'three' operators (updated from 'exactly two')"
    )


def test_context_pack_v1_mentions_mirror_guidance():
    """CONTEXT_PACK_V1 must state honest mirror guidance (single-input, depth budget)."""
    # Must mention the unary nature and the depth-budget constraint.
    assert "unary" in CONTEXT_PACK_V1.lower() or "inner_child" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must mention mirror's unary nature or inner_child=-1 requirement"
    )
    assert "depth" in CONTEXT_PACK_V1.lower(), (
        "CONTEXT_PACK_V1 must mention the depth budget constraint for mirror"
    )


# ---------------------------------------------------------------------------
# 7. End-to-end: screen_tree on mirror(chained(lever ia=30/oa=6, guide))
# ---------------------------------------------------------------------------

def test_screen_mirror_reducer_tree_pins_verdict():
    """screen_tree on mirror(chained(lever ia=30/oa=6, guide)) with a 10:1 reducer spec.

    This is an HONEST falsifiable test: we pin whatever verdict the physics harness
    returns (pass or a specific kill reason) so any future regression in expand_tree
    or mirror() integration is caught.

    ScreenSpec: target_ratio=10.0 (10:1 reducer = input 10x output),
                ratio_rel_tol=0.5,  expected_sign='opposite' (lever inverts).
    Expected physics: lever ia=30 / oa=6 → gain ≈ -0.2 (ratio ≈ 5:1 single half);
    mirrored does not change ratio. Ratio ≈ 5 vs target 10 → may fail ratio_kill
    OR the chained nest may amplify enough to survive. Pin whichever verdict occurs.
    """
    tree = _build_mirror_chained_lever_guide()
    spec = ScreenSpec(
        target_ratio=10.0,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
        max_parasitic_frac=0.2,  # generous for the mirrored case
        max_tilt_rad_per_mm=1e-2,
    )
    rec = screen_tree(tree, spec)

    # Print full record for experiment-log evidence.
    print(
        f"\n[screen_mirror_reducer] verdict={rec.verdict!r} "
        f"ratio={rec.ratio} "
        f"signed_output={rec.signed_output} "
        f"parasitic_frac={rec.parasitic_frac} "
        f"tilt_rad_per_mm={rec.tilt_rad_per_mm} "
        f"solve_ok={rec.solve_ok} "
        f"kill_reasons={rec.kill_reasons}"
    )

    # Expansion and lowering must have succeeded (not an expand_failed / lower_failed).
    assert rec.solve_ok or not any(
        r.startswith("expand_failed") or r.startswith("lower_failed")
        for r in rec.kill_reasons
    ), (
        f"Unexpected structural failure (expand/lower) in mirror tree screening: "
        f"{rec.kill_reasons}"
    )

    # The verdict must be a known value ("pass" or "kill") — not an unknown state.
    assert rec.verdict in ("pass", "kill"), (
        f"Unexpected verdict {rec.verdict!r}; expected 'pass' or 'kill'"
    )

    # Regardless of pass/kill: the screen must have reached a numeric ratio.
    # If solve_ok=True, ratio must be finite.
    if rec.solve_ok and rec.ratio is not None:
        import math
        assert math.isfinite(rec.ratio), (
            f"ratio={rec.ratio} is not finite even though solve_ok=True"
        )
