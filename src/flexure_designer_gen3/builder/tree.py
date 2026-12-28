"""Declarative composition-tree representation and deterministic expansion.

A Tree is either a Leaf (a named leaf-constructor with params) or a Node
(a binary composition operator applied to two sub-trees).

Operators map directly onto the two genuinely distinct nest() modes plus the
mirror() composition operator:
  - "nest_series"  →  nest(outer, inner, host_body_id, mode="series",  placement=None)
  - "nest_chained" →  nest(outer, inner,               mode="chained", placement=None,
                           coupler_len_mm=..., coupler_t_mm=...)
  - "mirror"       →  mirror(outer, axis_x_mm=mirror_axis_x_mm)
                       Unary op: inner must be None; flat inner_child=-1 sentinel.

The spec (§2) listed three ops: {nest_series, nest_chained, series}.  Inspecting
recipes.py and nest_search.py, "series" is not a separate code path — it resolves
to the same nest(mode="series") call used by nest_series.  Only two binary operators
exist in the codebase; "mirror" is the third op (unary).

Leaf kinds map to builders in LEAF_BUILDERS, which mirrors FAMILY_RECIPES:
  - "guide"  →  build_guide(params, motion_axis=params.get("motion_axis", "x"))
  - "lever"  →  build_lever(params)

JSON round-trip
---------------
tree_to_dict / tree_from_dict use a "version": 1 top-level field.
tree_from_dict validates every kind and op name, raising ValueError with a list
of valid options — this is the hallucination guard for the future LLM proposer:
any tree JSON that references an unknown leaf kind or op will be rejected before
it reaches the physics layer.

Depth cap
---------
expand_tree() raises ValueError if any path from root to leaf exceeds depth 3.
The mirror node itself counts as one depth level:
  mirror(chained(lever, guide)) = depth 3 (allowed at the cap).
  mirror over a depth-3 sub-tree = depth 4 (rejected).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.mirror import mirror
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.recipes import (
    build_compound_parallelogram,
    build_guide,
    build_lever,
)

# ---------------------------------------------------------------------------
# Leaf-builder registry
# ---------------------------------------------------------------------------

def _build_guide_leaf(params: dict) -> Composition:
    """Extract optional motion_axis from params, then call build_guide."""
    p = dict(params)
    motion_axis = p.pop("motion_axis", "x")
    return build_guide(p, motion_axis=motion_axis)


def _build_lever_leaf(params: dict) -> Composition:
    return build_lever(params)


def _build_compound_parallelogram_leaf(params: dict) -> Composition:
    """Build a compound parallelogram from unified 8-key params.

    Delegates to build_compound_parallelogram (recipes.py) which maps the unified
    schema to compound.py's 6-key schema and calls the validated build_compound builder.
    motion_axis is read from params (must be "x"; "y" raises ValueError).
    """
    return build_compound_parallelogram(params)


#: Maps leaf kind → constructor callable.  Extend here when the catalog grows.
LEAF_BUILDERS: dict[str, Any] = {
    "guide": _build_guide_leaf,
    "lever": _build_lever_leaf,
    "compound_parallelogram": _build_compound_parallelogram_leaf,
}

#: Set of valid op names.  Three operators exist:
#:  - "nest_series" / "nest_chained" — binary ops wrapping nest().
#:  - "mirror" — unary op wrapping mirror(); inner must be None, flat inner_child=-1.
#: The spec §2 listed "series" as a fourth op but the code path is identical to
#: "nest_series"; we register the three real ops only.
_VALID_OPS: frozenset[str] = frozenset({"nest_series", "nest_chained", "mirror"})

_DEPTH_CAP = 3


# ---------------------------------------------------------------------------
# Tree dataclasses
# ---------------------------------------------------------------------------

Tree = "Leaf | Node"  # forward-reference alias for type hints


@dataclass(frozen=True)
class Leaf:
    """A leaf node: one named family/primitive constructor with its parameter dict.

    kind: key into LEAF_BUILDERS (e.g. "guide", "lever").
    params: forwarded verbatim to the constructor.
    label: optional human-readable name.
    """
    kind: str
    params: dict = field(default_factory=dict)
    label: str | None = None


@dataclass(frozen=True)
class Node:
    """An internal composition node: op(outer[, inner]) with per-op extra params.

    op:
        "nest_series"  → nest(outer, inner, host_body_id, mode="series",  placement=None)
        "nest_chained" → nest(outer, inner,               mode="chained", placement=None,
                             coupler_len_mm=coupler_len_mm, coupler_t_mm=coupler_t_mm,
                             fold_deg=fold_deg)
        "mirror"       → mirror(outer, axis_x_mm=mirror_axis_x_mm)
                         Unary: inner must be None (flat inner_child=-1 sentinel).
    outer: outer sub-tree (Leaf or Node); always required.
    inner: inner sub-tree (Leaf or Node); required for binary ops, must be None for "mirror".
    host_body_id: required for "nest_series"; identifies the moving body in outer that
        the inner is grounded to.
    coupler_len_mm / coupler_t_mm: used by "nest_chained"; defaults match nest()'s defaults.
    fold_deg: used by "nest_chained" only; 0.0 (straight, default) or 180.0 (folded back).
        Must be 0.0 for all other ops.  Allowed values: {0.0, 180.0}.
    mirror_axis_x_mm: used by "mirror"; None = auto (mirror() default: output anchor x).
    label: optional human-readable name for the composition.
    """
    op: Literal["nest_series", "nest_chained", "mirror"]
    outer: "Leaf | Node"
    inner: Optional["Leaf | Node"] = None
    # nest_series params
    host_body_id: str | None = None
    # nest_chained params
    coupler_len_mm: float = 6.0
    coupler_t_mm: float = 0.2
    fold_deg: float = 0.0
    lateral_offset_mm: float = 0.0
    # mirror params
    mirror_axis_x_mm: float | None = None
    label: str | None = None


# ---------------------------------------------------------------------------
# expand_tree — deterministic lowering
# ---------------------------------------------------------------------------

def _depth(tree: "Leaf | Node") -> int:
    if isinstance(tree, Leaf):
        return 1
    # mirror is a SYMMETRY op, not a chain stage — it does not deepen the
    # mechanism's series topology (2026-06-13: a depth-3 chain wrapped in
    # mirror must remain depth-3, or no full-depth chain could ever be
    # mirrored under the v1 cap).
    if tree.op == "mirror":
        return _depth(tree.outer)
    # For other unary ops: inner is None; depth = 1 + depth(outer).
    # For binary ops: depth = 1 + max(depth(outer), depth(inner)).
    if tree.inner is None:
        return 1 + _depth(tree.outer)
    return 1 + max(_depth(tree.outer), _depth(tree.inner))


def expand_tree(tree: "Leaf | Node") -> Composition:
    """Recursively expand a Tree to a Composition (post-order).

    Raises ValueError if the tree depth exceeds _DEPTH_CAP (3).
    Pure function — no I/O, no global state.
    """
    d = _depth(tree)
    if d > _DEPTH_CAP:
        raise ValueError(
            f"Tree depth {d} exceeds the v1 cap of {_DEPTH_CAP}. "
            "Reduce nesting depth or raise _DEPTH_CAP for a future version."
        )
    return _expand(tree)


def _expand(tree: "Leaf | Node") -> Composition:
    if isinstance(tree, Leaf):
        builder = LEAF_BUILDERS.get(tree.kind)
        if builder is None:
            raise ValueError(
                f"Unknown leaf kind {tree.kind!r}. "
                f"Valid kinds: {sorted(LEAF_BUILDERS)}"
            )
        return builder(tree.params)

    if tree.op == "mirror":
        # Unary op: inner must be None.
        if tree.inner is not None:
            raise ValueError(
                "op='mirror' is a unary operator; inner must be None. "
                "Got a non-None inner sub-tree. Set inner=None for mirror nodes."
            )
        outer_comp = _expand(tree.outer)
        return mirror(outer_comp, axis_x_mm=tree.mirror_axis_x_mm)

    # Binary ops — both children required.
    if tree.inner is None:
        raise ValueError(
            f"op={tree.op!r} is a binary operator; inner must not be None. "
            "Set inner to the inner sub-tree (Leaf or Node)."
        )

    # Expand children first (post-order)
    outer_comp = _expand(tree.outer)
    inner_comp = _expand(tree.inner)

    if tree.op == "nest_series":
        if tree.host_body_id is None:
            raise ValueError(
                "op='nest_series' requires host_body_id; got None. "
                "Set host_body_id to the moving body's instance_id in the outer composition."
            )
        return nest(outer_comp, inner_comp, tree.host_body_id, mode="series", placement=None)

    if tree.op == "nest_chained":
        # Validate fold_deg here (belt-and-suspenders; nest() also validates).
        if abs(getattr(tree, "lateral_offset_mm", 0.0)) > 50.0:
            raise ValueError(
                f"Node lateral_offset_mm out of range [-50, 50]: {tree.lateral_offset_mm!r}.")
        if tree.fold_deg not in (0.0, 180.0):
            raise ValueError(
                f"Node fold_deg must be 0.0 or 180.0, got {tree.fold_deg!r}."
            )
        return nest(outer_comp, inner_comp, mode="chained", placement=None,
                    coupler_len_mm=tree.coupler_len_mm, coupler_t_mm=tree.coupler_t_mm,
                    fold_deg=tree.fold_deg,
                    lateral_offset_mm=getattr(tree, "lateral_offset_mm", 0.0))

    raise ValueError(
        f"Unknown op {tree.op!r}. "
        f"Valid ops: {sorted(_VALID_OPS)}"
    )


# ---------------------------------------------------------------------------
# JSON round-trip
# ---------------------------------------------------------------------------

_SCHEMA_VERSION = 1


def tree_to_dict(tree: "Leaf | Node") -> dict[str, Any]:
    """Serialize a Tree to a JSON-compatible dict with a top-level 'version' field."""
    return {"version": _SCHEMA_VERSION, "tree": _node_to_dict(tree)}


def _node_to_dict(tree: "Leaf | Node") -> dict[str, Any]:
    if isinstance(tree, Leaf):
        d: dict[str, Any] = {"type": "leaf", "kind": tree.kind, "params": dict(tree.params)}
        if tree.label is not None:
            d["label"] = tree.label
        return d
    # Node
    d = {
        "type": "node",
        "op": tree.op,
        "outer": _node_to_dict(tree.outer),
    }
    if tree.op == "mirror":
        # Unary: inner is None — serialize as null (omit to keep dict clean).
        d["inner"] = None
        if tree.mirror_axis_x_mm is not None:
            d["mirror_axis_x_mm"] = tree.mirror_axis_x_mm
    else:
        # Binary ops: inner is always present.
        d["inner"] = _node_to_dict(tree.inner)  # type: ignore[arg-type]
        if tree.op == "nest_series":
            d["host_body_id"] = tree.host_body_id
        if tree.op == "nest_chained":
            d["coupler_len_mm"] = tree.coupler_len_mm
            d["coupler_t_mm"] = tree.coupler_t_mm
            # Emit fold_deg always for nest_chained (additive default 0.0 keeps old JSON loading).
            d["fold_deg"] = tree.fold_deg
            d["lateral_offset_mm"] = getattr(tree, "lateral_offset_mm", 0.0)
    if tree.label is not None:
        d["label"] = tree.label
    return d


def tree_from_dict(d: dict[str, Any]) -> "Leaf | Node":
    """Deserialize a Tree from a dict previously produced by tree_to_dict.

    Performs strict validation on every leaf kind and op name.  Unknown
    values raise ValueError with the list of valid options — this is the
    hallucination guard for the LLM proposer (P3): any tree JSON that names
    a non-existent leaf or op is rejected here before reaching the physics
    layer.
    """
    version = d.get("version")
    if version != _SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported tree dict version {version!r}. Expected {_SCHEMA_VERSION}."
        )
    tree_dict = d.get("tree")
    if tree_dict is None:
        raise ValueError("tree_from_dict: missing 'tree' key in dict.")
    return _node_from_dict(tree_dict)


def _node_from_dict(d: dict[str, Any]) -> "Leaf | Node":
    """Proposer hallucination guard: rejects unknown kinds/ops with informative errors."""
    node_type = d.get("type")
    if node_type == "leaf":
        kind = d.get("kind")
        if kind not in LEAF_BUILDERS:
            raise ValueError(
                f"Unknown leaf kind {kind!r}. "
                f"Valid kinds (proposer hallucination guard): {sorted(LEAF_BUILDERS)}"
            )
        return Leaf(
            kind=kind,
            params=dict(d.get("params", {})),
            label=d.get("label"),
        )
    if node_type == "node":
        op = d.get("op")
        if op not in _VALID_OPS:
            raise ValueError(
                f"Unknown op {op!r}. "
                f"Valid ops (proposer hallucination guard): {sorted(_VALID_OPS)}"
            )
        outer = _node_from_dict(d["outer"])

        if op == "mirror":
            # Unary: inner is None; mirror_axis_x_mm is optional.
            inner_raw = d.get("inner")
            if inner_raw is not None:
                raise ValueError(
                    "op='mirror' in tree dict has a non-null 'inner'; "
                    "mirror nodes must have inner=null (unary operator)."
                )
            mirror_axis_x_mm_raw = d.get("mirror_axis_x_mm")
            mirror_axis_x_mm: float | None = (
                float(mirror_axis_x_mm_raw) if mirror_axis_x_mm_raw is not None else None
            )
            return Node(
                op=op,
                outer=outer,
                inner=None,
                mirror_axis_x_mm=mirror_axis_x_mm,
                label=d.get("label"),
            )

        # Binary ops: inner is required.
        inner_dict = d.get("inner")
        if inner_dict is None:
            raise ValueError(
                f"op={op!r} is a binary operator but 'inner' is missing or null in tree dict. "
                "Provide the inner sub-tree dict."
            )
        inner: "Leaf | Node" = _node_from_dict(inner_dict)
        fold_deg_raw = d.get("fold_deg", 0.0)
        fold_deg = float(fold_deg_raw)
        lateral_offset_mm = float(d.get("lateral_offset_mm", 0.0))
        return Node(
            op=op,
            outer=outer,
            inner=inner,
            host_body_id=d.get("host_body_id"),
            coupler_len_mm=float(d.get("coupler_len_mm", 6.0)),
            coupler_t_mm=float(d.get("coupler_t_mm", 0.2)),
            fold_deg=fold_deg,
            lateral_offset_mm=lateral_offset_mm,
            label=d.get("label"),
        )
    raise ValueError(
        f"Unknown node type {node_type!r} in tree dict. Expected 'leaf' or 'node'."
    )


def tree_to_json(tree: "Leaf | Node") -> str:
    """Serialize a Tree to a JSON string."""
    return json.dumps(tree_to_dict(tree), allow_nan=False, indent=2, sort_keys=False)


def tree_from_json(text: str) -> "Leaf | Node":
    """Deserialize a Tree from a JSON string."""
    return tree_from_dict(json.loads(text))


# ---------------------------------------------------------------------------
# Flat node-list format and converter
# ---------------------------------------------------------------------------
#
# The flat format is used by the LLM proposer schema (proposer.py) to avoid
# schema nesting depth that exceeds the Anthropic API's compiled-grammar size
# limit.  A "flat proposal" carries a node list and a root index instead of a
# recursive tree structure; flat_to_tree() reconstructs the standard nested
# Leaf/Node form.
#
# Flat node object fields:
#   id           : int   — index in the nodes list (0-based, must equal position)
#   kind         : str   — "guide" | "lever" | "op"
#   op           : str   — "nest_series" | "nest_chained" | "none"
#                          "none" is the sentinel for leaf nodes (kind != "op")
#   params       : dict  — unified 8-key params (same as _unified_params_schema)
#   motion_axis  : str   — "x" | "y" (also stored in params; redundant field
#                          kept for schema simplicity — converter uses params.motion_axis)
#   coupler_len_mm : float — coupler length for nest_chained; -1.0 sentinel for leaves
#   coupler_t_mm   : float — coupler thickness for nest_chained; -1.0 sentinel for leaves
#   outer_child  : int   — index of outer child for op nodes; -1 sentinel for leaves
#   inner_child  : int   — index of inner child for op nodes; -1 sentinel for leaves
#
# Structural rules enforced by flat_to_tree():
#   - root index must be in range.
#   - binary op nodes (nest_series, nest_chained) must have outer_child and
#     inner_child >= 0 and in range.
#   - mirror op nodes (unary) must have outer_child >= 0 and inner_child == -1.
#     inner_child != -1 for a mirror node is rejected with a clear reason.
#   - leaf nodes (kind != "op") must have outer_child == -1, inner_child == -1.
#   - No self-references: outer_child != id, inner_child != id.
#   - No cycles: detected via DFS.
#   - Depth of the resulting tree must not exceed _DEPTH_CAP (3).
#   - Unused nodes (not reachable from root) are silently ignored.
#
# Rejection reasons are returned as strings; the caller (proposer.py
# invalid_proposal handling) records them verbatim.


def flat_to_tree(proposal: dict[str, Any]) -> "tuple[Leaf | Node, None] | tuple[None, str]":
    """Convert a flat-proposal dict to a Leaf/Node tree.

    Parameters
    ----------
    proposal
        A flat proposal dict with keys: "nodes" (list), "root" (int).
        Extra proposal-level keys ("label", "rationale", etc.) are ignored.

    Returns
    -------
    (tree, None)   on success — tree is a Leaf or Node, ready for expand_tree().
    (None, reason) on failure — reason is a human-readable rejection string.
    """
    nodes_raw = proposal.get("nodes")
    root_idx = proposal.get("root")

    if not isinstance(nodes_raw, list) or len(nodes_raw) == 0:
        return None, "flat_to_tree: 'nodes' must be a non-empty list"
    if not isinstance(root_idx, int):
        return None, f"flat_to_tree: 'root' must be an integer, got {type(root_idx).__name__}"

    n = len(nodes_raw)
    if root_idx < 0 or root_idx >= n:
        return None, f"flat_to_tree: root index {root_idx} out of range [0, {n - 1}]"

    # Validate each node's index field matches its position.
    for pos, nd in enumerate(nodes_raw):
        if not isinstance(nd, dict):
            return None, f"flat_to_tree: node at position {pos} is not a dict"
        if nd.get("id") != pos:
            return None, (
                f"flat_to_tree: node at position {pos} has id={nd.get('id')!r}; "
                "node 'id' must equal its list position"
            )

    # Detect cycles and self-references via DFS from root.
    # Build adjacency: binary op nodes point to outer_child and inner_child;
    # mirror (unary) only points to outer_child.
    def _children(nd: dict) -> list[int]:
        if nd.get("kind") == "op":
            oc = nd.get("outer_child", -1)
            ic = nd.get("inner_child", -1)
            # Mirror is unary: inner_child=-1 sentinel is not a real child.
            if nd.get("op") == "mirror":
                return [c for c in (oc,) if isinstance(c, int) and c >= 0]
            return [c for c in (oc, ic) if isinstance(c, int) and c >= 0]
        return []

    # Validate child indices are in range.
    for pos, nd in enumerate(nodes_raw):
        if nd.get("kind") == "op":
            op_name = nd.get("op", "none")
            oc = nd.get("outer_child", -1)
            ic = nd.get("inner_child", -1)
            # outer_child must always be a valid index for op nodes.
            if not isinstance(oc, int) or oc < 0 or oc >= n:
                return None, (
                    f"flat_to_tree: op node {pos} has outer_child={oc!r} "
                    f"which is out of range [0, {n - 1}]"
                )
            if oc == pos:
                return None, f"flat_to_tree: op node {pos} has outer_child == self (self-reference)"
            if op_name == "mirror":
                # Mirror is unary: inner_child must be -1.
                if ic != -1:
                    return None, (
                        f"flat_to_tree: mirror op node {pos} has inner_child={ic!r} "
                        "but mirror is a unary operator and requires inner_child=-1. "
                        "Set inner_child to -1 for mirror nodes."
                    )
            else:
                # Binary ops: inner_child must be a valid index.
                if not isinstance(ic, int) or ic < 0 or ic >= n:
                    return None, (
                        f"flat_to_tree: op node {pos} has inner_child={ic!r} "
                        f"which is out of range [0, {n - 1}]"
                    )
                if ic == pos:
                    return None, f"flat_to_tree: op node {pos} has inner_child == self (self-reference)"

    # DFS cycle detection.
    visited: set[int] = set()
    stack: set[int] = set()

    def _dfs(idx: int) -> str | None:
        if idx in stack:
            return f"flat_to_tree: cycle detected involving node {idx}"
        if idx in visited:
            return None  # already confirmed acyclic via another path
        stack.add(idx)
        for child in _children(nodes_raw[idx]):
            err = _dfs(child)
            if err:
                return err
        stack.discard(idx)
        visited.add(idx)
        return None

    cycle_err = _dfs(root_idx)
    if cycle_err:
        return None, cycle_err

    # Recursively build Leaf/Node from flat list.
    def _build(idx: int) -> "Leaf | Node":
        nd = nodes_raw[idx]
        kind = nd.get("kind")
        params = dict(nd.get("params", {}))

        if kind != "op":
            # Leaf node
            if kind not in LEAF_BUILDERS:
                raise ValueError(
                    f"Unknown leaf kind {kind!r} at node {idx}. "
                    f"Valid kinds: {sorted(LEAF_BUILDERS)}"
                )
            return Leaf(
                kind=kind,
                params=params,
                label=nd.get("label"),
            )

        # Op node
        op = nd.get("op", "none")
        if op not in _VALID_OPS:
            raise ValueError(
                f"Unknown op {op!r} at node {idx}. "
                f"Valid ops: {sorted(_VALID_OPS)}"
            )
        outer_child = nd["outer_child"]
        outer = _build(outer_child)

        if op == "mirror":
            # Unary: inner_child must be -1 (validated above); inner=None.
            mirror_axis_x_mm_raw = nd.get("mirror_axis_x_mm")
            mirror_axis_x_mm: float | None = (
                float(mirror_axis_x_mm_raw) if mirror_axis_x_mm_raw is not None else None
            )
            return Node(
                op=op,
                outer=outer,
                inner=None,
                mirror_axis_x_mm=mirror_axis_x_mm,
                label=nd.get("label"),
            )

        # Binary ops: build inner child.
        inner_child = nd["inner_child"]
        inner = _build(inner_child)

        coupler_len = nd.get("coupler_len_mm", 6.0)
        coupler_t = nd.get("coupler_t_mm", 0.2)
        # Use sentinel -1.0 → default
        if coupler_len == -1.0:
            coupler_len = 6.0
        if coupler_t == -1.0:
            coupler_t = 0.2

        # fold_deg: optional on nest_chained flat nodes; validate {0, 180}
        fold_deg_raw = nd.get("fold_deg", 0)
        fold_deg = float(fold_deg_raw)
        if fold_deg not in (0.0, 180.0):
            raise ValueError(
                f"fold_deg must be 0 or 180 at op node {idx}, got {fold_deg_raw!r}. "
                "Only 0° and 180° folds are supported."
            )
        # fold_deg is only valid for nest_chained; force to 0.0 for other ops
        if op != "nest_chained" and fold_deg != 0.0:
            raise ValueError(
                f"fold_deg={fold_deg!r} is only valid for nest_chained; got op={op!r}."
            )

        # lateral_offset_mm: optional perpendicular chain-placement shift
        lateral_raw = nd.get("lateral_offset_mm", 0.0)
        lateral = float(lateral_raw)
        if abs(lateral) > 30.0:
            raise ValueError(
                f"lateral_offset_mm out of range [-30, 30] at op node {idx}: {lateral_raw!r}.")
        if op != "nest_chained" and lateral != 0.0:
            raise ValueError(
                f"lateral_offset_mm={lateral!r} is only valid for nest_chained; got op={op!r}.")

        # host_body_id: may be stored directly on the op node or inferred from outer kind
        host_body_id: str | None = nd.get("host_body_id")
        if op == "nest_series" and host_body_id is None:
            # Infer from outer child kind: guide → "stage", lever → "lever",
            # compound_parallelogram → "stage1"
            outer_kind = nodes_raw[outer_child].get("kind")
            if outer_kind == "guide":
                host_body_id = "stage"
            elif outer_kind == "lever":
                host_body_id = "lever"
            elif outer_kind == "compound_parallelogram":
                host_body_id = "stage1"

        return Node(
            op=op,
            outer=outer,
            inner=inner,
            host_body_id=host_body_id,
            coupler_len_mm=float(coupler_len),
            coupler_t_mm=float(coupler_t),
            fold_deg=fold_deg,
            lateral_offset_mm=lateral,
            label=nd.get("label"),
        )

    try:
        tree = _build(root_idx)
    except ValueError as exc:
        return None, f"flat_to_tree: {exc}"

    # Depth check (same cap as expand_tree).
    d = _depth(tree)
    if d > _DEPTH_CAP:
        return None, (
            f"flat_to_tree: resulting tree has depth {d} which exceeds the "
            f"v1 cap of {_DEPTH_CAP}. Reduce nesting depth."
        )

    return tree, None


def flat_proposal_to_tree_dict(proposal: dict[str, Any]) -> dict[str, Any]:
    """Convert a flat proposal dict to a version-1 tree dict (for tree_from_dict).

    Parameters
    ----------
    proposal
        A flat proposal (nodes + root + optional label/rationale/gain fields).

    Returns
    -------
    A version-1 tree dict {"version": 1, "tree": {...}} ready for tree_from_dict().

    Raises
    ------
    ValueError
        If the flat proposal is structurally invalid (bad indices, cycles,
        unknown kinds/ops, depth > 3).
    """
    tree, err = flat_to_tree(proposal)
    if tree is None:
        raise ValueError(err)
    return tree_to_dict(tree)
