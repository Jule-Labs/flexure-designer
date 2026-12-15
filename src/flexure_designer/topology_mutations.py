"""Topology-level GA mutations that synthesize new topological features.

Unlike the existing local mutations (perturb slot length, jitter angle), these
operate at the *topology* level — replacing or restructuring whole cut groups
to cross topology family boundaries.

Each mutation takes a candidate + spec + rng and returns a new candidate (or
None if the mutation is not applicable to this candidate).

Phase 5 #18 — Path A v0 added the framework + ``topology_hop``; Path A v1
adds ``insert_constraint_blade`` (BCM-driven feature insertion); Path A v2
adds ``add_compound_stage`` — promotes a parallel-blade candidate to a
compound parallelogram by inserting an intermediate stage, deriving the
compound parameters from the parallel-blade rather than generating a fresh
random instance (third mutation kind: structural progression vs. family
swap vs. feature insertion). Future versions will add ``split_long_cut``.
"""

from __future__ import annotations

import dataclasses
import math
import random
from copy import deepcopy
from typing import Callable, Optional

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.spec import Spec

TopologyMutation = Callable[[Candidate, Spec, random.Random], Optional[Candidate]]

# Default rate at which a topology-level mutation fires per candidate per
# generation. Low because these are *bigger* jumps than local mutations and a
# population needs time to stabilise around a new family.
TOPOLOGY_MUTATION_RATE: float = 0.02

# Registry — exploration_mode "deep" sees all; "standard" sees a subset; "fast"
# sees none. (For v0 the per-mode filtering is at the call site in optimizer.py
# — only "fast" is excluded; standard/deep both see the full registry.)
TOPOLOGY_MUTATIONS: dict[str, TopologyMutation] = {}


def register_topology_mutation(name: str):
    """Decorator: register a topology mutation in the global registry."""

    def deco(fn: TopologyMutation) -> TopologyMutation:
        TOPOLOGY_MUTATIONS[name] = fn
        return fn

    return deco


# Mapping between the human-readable family tag (matches SeederTemplate names)
# and the corresponding TopologyParams class name. Built lazily so that the
# parametric module's heavy imports only happen when a topology mutation
# actually fires.
_TAG_TO_CLASS_NAME: dict[str, str] = {
    "parallel_double_blade": "ParallelBladeParams",
    "compound_parallel_blade": "CompoundParallelogramParams",
    "lever_arm": "LeverArmParams",
    "cross_pivot": "CrossPivotParams",
}

_CLASS_NAME_TO_TAG: dict[str, str] = {v: k for k, v in _TAG_TO_CLASS_NAME.items()}


def _candidate_family_tag(candidate: Candidate) -> Optional[str]:
    """Return the family tag for a candidate, or None if untagged.

    Looks at the explicit ``parametric_tag`` attribute first (set by topology
    mutations that ran earlier this generation), then falls back to the class
    name of the candidate's parametric ``topology`` field.
    """
    explicit = getattr(candidate, "parametric_tag", None)
    if explicit is not None:
        return explicit
    topo = getattr(candidate, "topology", None)
    if topo is None:
        return None
    return _CLASS_NAME_TO_TAG.get(type(topo).__name__)


@register_topology_mutation("topology_hop")
def topology_hop(
    candidate: Candidate, spec: Spec, rng: random.Random
) -> Optional[Candidate]:
    """With low probability, regenerate the candidate's cuts from a DIFFERENT
    parametric template than the current one. Preserves fixed_mount/AP/
    platform anchoring (those are spec-defined). Effectively "ports" the
    candidate from one topology family to another.

    Returns None if the candidate has no parametric tag (random seeds aren't
    eligible — they have no source family to hop from).
    """
    current_tag = _candidate_family_tag(candidate)
    if current_tag is None:
        return None

    # Lazy import so test-time imports of this module stay cheap.
    from flexure_designer.parametric import (
        CompoundParallelogramParams,
        CrossPivotParams,
        LeverArmParams,
        ParallelBladeParams,
    )

    available: list[tuple[str, type]] = [
        ("parallel_double_blade", ParallelBladeParams),
        ("compound_parallel_blade", CompoundParallelogramParams),
        ("lever_arm", LeverArmParams),
        ("cross_pivot", CrossPivotParams),
    ]
    available = [(name, cls) for name, cls in available if name != current_tag]
    if not available:
        return None

    target_name, target_cls = rng.choice(available)
    try:
        # All five built-in parametric templates share the signature
        # ``random(spec, rng)`` (see parametric.py); pass both even though
        # some templates ignore one of them.
        params = target_cls.random(spec=spec, rng=rng)
        new_cand = params.to_candidate(spec)
        # Stamp the parametric tag so downstream mutations / tests can see
        # which family this candidate now belongs to without reaching into
        # the topology-class name.
        new_cand.parametric_tag = target_name  # type: ignore[attr-defined]
        return new_cand
    except (ValueError, RuntimeError):
        # Some parametric templates require specific spec fields (e.g.,
        # bridge requires symmetry). If unsupported on this spec, return None
        # — the caller will skip topology mutation for this candidate this gen.
        return None


# ---------------------------------------------------------------------------
# Path A v1: insert_constraint_blade — feature-insertion mutation that runs
# BCM, finds the body whose centroid moves most in the parasitic DOF, and
# inserts a thin compliant strip between it and the nearest perpendicular
# plate edge. The strip is stiff in the parasitic direction but compliant in
# the intended direction. No local-tweak operator can produce this.
# ---------------------------------------------------------------------------


_PARASITIC_FOR: dict[str, str] = {"x": "y", "y": "x", "theta_z": "x"}


def _identify_high_parasitic_body(candidate: Candidate, spec: Spec):
    """Returns ``(BcmNode, parasitic_dof_name)`` for the non-fixed body with
    the largest absolute parasitic-DOF displacement under a unit input force,
    or ``None`` if BCM can't analyze the candidate."""
    from flexure_designer.bcm_mechanism import (
        DegenerateGraphError, _dof_index, bcm_graph_from_parsed, solve_mechanism,
    )
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    try:
        poly = realize_candidate(candidate, spec)
        parsed = parse_topology(poly, spec)
        graph = bcm_graph_from_parsed(parsed, spec)
    except Exception:
        return None
    if not graph.nodes or not graph.beams:
        return None
    input_idx = next((i for i, n in enumerate(graph.nodes)
                      if "actuator_pad" in n.region_labels), None)
    fixed_idx = next((i for i, n in enumerate(graph.nodes)
                      if "fixed_mount" in n.region_labels), None)
    if input_idx is None or fixed_idx is None:
        return None
    parasitic_dof_name = _PARASITIC_FOR[spec.motion.intended_dof]
    in_dof_idx = _dof_index(spec.motion.actuator_dof or spec.motion.intended_dof)
    parasitic_dof_idx = _dof_index(parasitic_dof_name)
    try:
        u = solve_mechanism(graph, force_node_idx=input_idx, force_value=1.0,
                            force_dof=in_dof_idx, fixed_node_idx=fixed_idx)
    except DegenerateGraphError:
        return None
    # Keep input/output body in the search — for two-body topologies (one
    # stage anchored to ground via flexures) IT is the body whose parasitic
    # compliance we need to constrain. For multi-stage topologies an
    # intermediate body (lever arm, etc.) wins when its motion is larger.
    best_idx, best_disp = None, 0.0
    for i in range(len(graph.nodes)):
        if i == fixed_idx:
            continue
        disp = abs(float(u[3 * i + parasitic_dof_idx]))
        if disp > best_disp:
            best_disp, best_idx = disp, i
    if best_idx is None or best_disp < 1e-9:
        return None
    return graph.nodes[best_idx], parasitic_dof_name


def _nearest_plate_edge_anchor(
    body_centroid: tuple[float, float], parasitic_dof: str, plate_outline: list,
) -> tuple[float, float]:
    """Anchor on the plate edge perpendicular to ``parasitic_dof``, on
    whichever side is closer to ``body_centroid``."""
    cx, cy = body_centroid
    xs = [p[0] for p in plate_outline]
    ys = [p[1] for p in plate_outline]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    if parasitic_dof == "y":
        return (cx, maxy if cy >= 0.5 * (miny + maxy) else miny)
    return (maxx if cx >= 0.5 * (minx + maxx) else minx, cy)


def _build_constraint_blade_cuts(
    body_centroid: tuple[float, float], anchor: tuple[float, float],
    blade_thickness_mm: float, cut_width_mm: float, spec: Spec,
) -> list:
    """Two parallel slots whose preserved central web (``blade_thickness_mm``
    wide) IS the constraint blade. Slots span the body→anchor segment;
    ``realize_candidate`` will clip the part that overlaps a keep-out region
    (moving platform, fixed mount). Returns ``[]`` if the geometry leaves no
    room for a sensible blade."""
    bx, by = body_centroid
    ax, ay = anchor
    dx, dy = ax - bx, ay - by
    length = math.hypot(dx, dy)
    if length < 2.0 * spec.fab.min_web_thickness:
        return []
    angle_deg = math.degrees(math.atan2(dy, dx))
    cx, cy = 0.5 * (bx + ax), 0.5 * (by + ay)
    offset = 0.5 * (blade_thickness_mm + cut_width_mm)
    nx, ny = -dy / length, dx / length  # perpendicular unit vector
    return [
        Slot(center=(cx + nx * offset, cy + ny * offset),
             length=length, width=cut_width_mm, angle_deg=angle_deg),
        Slot(center=(cx - nx * offset, cy - ny * offset),
             length=length, width=cut_width_mm, angle_deg=angle_deg),
    ]


def _validate_blade_cuts(
    candidate: Candidate, blade_cuts: list, spec: Spec
) -> bool:
    """True iff the candidate with the new cuts realizes + parses cleanly."""
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    trial = deepcopy(candidate)
    trial.cuts = list(trial.cuts) + list(blade_cuts)
    try:
        poly = realize_candidate(trial, spec)
        if poly is None or poly.is_empty or poly.area <= 0.0:
            return False
        return bool(parse_topology(poly, spec).bodies)
    except Exception:
        return False


@register_topology_mutation("insert_constraint_blade")
def insert_constraint_blade(
    candidate: Candidate, spec: Spec, rng: random.Random
) -> Optional[Candidate]:
    """Insert a constraint blade between a high-parasitic body and the nearest
    perpendicular plate edge. Returns ``None`` if BCM can't analyze the
    candidate, no body has notable parasitic compliance, the geometry leaves
    no room, or the resulting cuts fail to realize/parse."""
    result = _identify_high_parasitic_body(candidate, spec)
    if result is None:
        return None
    node, parasitic_dof = result
    anchor = _nearest_plate_edge_anchor(
        node.centroid, parasitic_dof, spec.plate.outline
    )
    blade_cuts = _build_constraint_blade_cuts(
        node.centroid, anchor,
        blade_thickness_mm=max(spec.fab.min_web_thickness, 0.8),
        cut_width_mm=max(2.0 * spec.fab.min_cut_radius, 0.6),
        spec=spec,
    )
    if not blade_cuts or not _validate_blade_cuts(candidate, blade_cuts, spec):
        return None
    new_cand = deepcopy(candidate)
    new_cand.cuts.extend(blade_cuts)
    return new_cand


# ---------------------------------------------------------------------------
# Path A v2: add_compound_stage — structural-progression mutation that
# promotes a parallel-blade candidate to a compound parallelogram by
# inserting an intermediate floating stage. Derives the compound's blade
# parameters from the existing parallel-blade so the result is a "more
# elaborate" version of the same design rather than a fresh random instance
# from a different family. Distinct from ``topology_hop`` (which generates a
# fresh random instance of a different family) and from
# ``insert_constraint_blade`` (which adds a single feature without changing
# topology family).
# ---------------------------------------------------------------------------


@register_topology_mutation("add_compound_stage")
def add_compound_stage(
    candidate: Candidate, spec: Spec, rng: random.Random
) -> Optional[Candidate]:
    """Promote a parallel-blade candidate to a compound parallelogram.

    Returns ``None`` if the candidate isn't a parallel-blade or the
    derived compound geometry doesn't fit on the spec (e.g., flex zone
    too short for the intermediate floating stage).

    Difference from ``topology_hop``: this mutation derives the compound
    from the EXISTING parameters (preserving ``blade_width_mm`` and
    ``blade_x_frac``), so the result is a "more elaborate" version of the
    same design. ``topology_hop`` generates a fresh random instance.
    """
    from flexure_designer.parametric import (
        CompoundParallelogramParams,
        ParallelBladeParams,
    )

    topo = getattr(candidate, "topology", None)
    if not isinstance(topo, ParallelBladeParams):
        return None

    try:
        # Start from a fresh random compound (gives valid randomized
        # values for fields the parallel-blade doesn't have:
        # floating_mass_frac, blade_length_frac).
        compound = CompoundParallelogramParams.random(spec=spec, rng=rng)
        # Copy across the shared dataclass fields from the parallel-blade
        # so the derived compound preserves the parent's blade sizing /
        # placement. Shared fields on the current dataclasses:
        # ``blade_width_mm`` and ``blade_x_frac``.
        if dataclasses.is_dataclass(compound) and dataclasses.is_dataclass(topo):
            shared_fields = {f.name for f in dataclasses.fields(compound)} & {
                f.name for f in dataclasses.fields(topo)
            }
            shared_fields = {n for n in shared_fields if not n.startswith("_")}
            if shared_fields:
                copied = {f: getattr(topo, f) for f in shared_fields}
                compound = dataclasses.replace(compound, **copied)
        new_cand = compound.to_candidate(spec)
        new_cand.parametric_tag = "compound_parallel_blade"  # type: ignore[attr-defined]
        return new_cand
    except (ValueError, RuntimeError):
        return None
