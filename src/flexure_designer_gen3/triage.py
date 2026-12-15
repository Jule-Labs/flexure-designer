"""PRBM/beam-network triage.

Hard rejector for physically/kinematically impossible candidates only.
NOT a quality predictor (Day 22 lesson).

Day 35 (2026-05-08): a lever arm-distance precheck was added so candidates
whose ``input_arm_mm + output_arm_mm`` disagrees with the source-target
geometric distance (the same condition the H1 nonlinear compiler tests via
``LeverGeometryMismatch``) are rejected at TRIAGE — before linear FEA — and
never reach ``LINEAR_EVALUATED``. The tolerance formula MUST mirror
``nonlinear_compiler._compile_lever`` exactly:

    tolerance_mm = max(0.1, 0.01 * arm_total)
    reject if abs(geom_distance - arm_total) > tolerance_mm

so the triage gate and the verifier gate are identical.
"""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import Iterable

from flexure_designer_gen3.architecture import ArchitectureCandidate, FlexureEdge
from flexure_designer_gen3.spec import FlexureProblemSpec, Region

_NATURAL_RATIO_PER_FAMILY: dict[str, float] = {
    "lever": 10.0,
    "compound_parallelogram": 1.5,
    "parallel_blade": 1.2,
    "folded_beam": 1.5,
    "bridge": 5.0,
    "double_compound": 1.5,
}


@dataclass(frozen=True)
class BeamNode:
    name: str
    role: str
    region: Region


@dataclass(frozen=True)
class BeamEdge:
    name: str
    source: str
    target: str
    family: str
    approximate_stiffness: float  # placeholder scalar
    approximate_max_stress_mpa: float


@dataclass(frozen=True)
class BeamNetwork:
    nodes: tuple[BeamNode, ...]
    edges: tuple[BeamEdge, ...]


class TriageVerdict(enum.Enum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"


@dataclass(frozen=True)
class TriageResult:
    verdict: TriageVerdict
    reason: str = ""
    estimated_stroke_mm: float | None = None
    estimated_ratio: float | None = None
    estimated_max_stress_mpa: float | None = None
    rejection_stage: str = ""
    metrics: dict = field(default_factory=dict)


def build_beam_network_stub(
    candidate: ArchitectureCandidate,
    regions_by_body: dict[str, Region],
) -> BeamNetwork:
    """Convert architecture candidate to beam network.

    Stiffness and stress estimates are placeholders for v0 — Task 11
    refines them to detect catastrophic mismatches.
    """
    nodes = tuple(
        BeamNode(name=body.name, role=body.role, region=regions_by_body[body.name])
        for body in candidate.bodies
    )
    edges = tuple(
        BeamEdge(
            name=edge.name,
            source=edge.source,
            target=edge.target,
            family=edge.family,
            approximate_stiffness=_estimate_stiffness(edge),
            approximate_max_stress_mpa=_estimate_max_stress(edge),
        )
        for edge in candidate.flexures
    )
    return BeamNetwork(nodes=nodes, edges=edges)


def _estimate_stiffness(edge: FlexureEdge) -> float:
    # Crude scalar: thicker = stiffer, longer = more compliant.
    # E*I/L^3 for a clamped-clamped beam.
    p = edge.params
    t = float(p.get("blade_thickness_mm") or p.get("leg_thickness_mm") or
              p.get("v_arm_thickness_mm") or p.get("pivot_thickness_mm") or 1.0)
    L = float(p.get("blade_length_mm") or p.get("leg_length_mm") or
              p.get("v_arm_length_mm") or p.get("input_arm_mm") or 30.0)
    E = 68_900.0  # MPa, Al6061-T6
    I = 5.0 * t**3 / 12.0  # plate_thickness placeholder * t^3/12 per unit width
    return 12.0 * E * I / max(L**3, 1e-6)


def _estimate_max_stress(edge: FlexureEdge) -> float:
    # Approximate: assume 10 um deflection, beam bending sigma = 6*M/(b*t^2) * t/2
    # Skip detailed mechanics; return a value scaled by 1/thickness so thin blades
    # show high stress estimates and very thick ones show low.
    p = edge.params
    t = float(p.get("blade_thickness_mm") or p.get("leg_thickness_mm") or
              p.get("v_arm_thickness_mm") or p.get("pivot_thickness_mm") or 1.0)
    return min(2000.0, 100.0 / max(t, 1e-3))  # MPa


def _path_exists(edges: Iterable[BeamEdge], src: str, dst: str) -> bool:
    """BFS over beam edges to detect connectivity."""
    adj: dict[str, set[str]] = {}
    for e in edges:
        adj.setdefault(e.source, set()).add(e.target)
        adj.setdefault(e.target, set()).add(e.source)
    if src not in adj:
        return False
    seen = {src}
    queue = [src]
    while queue:
        cur = queue.pop()
        if cur == dst:
            return True
        for nxt in adj.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def _shortest_path_edges(
    edges: Iterable[BeamEdge], src: str, dst: str
) -> list[BeamEdge] | None:
    """BFS returning the list of BeamEdges on the shortest path from src to dst.

    Returns None if no path exists. The adjacency graph is undirected; each
    edge contributes its family information for the natural-ratio computation.
    """
    edge_list = list(edges)
    # Build adjacency: node -> list of (neighbour, edge)
    adj: dict[str, list[tuple[str, BeamEdge]]] = {}
    for e in edge_list:
        adj.setdefault(e.source, []).append((e.target, e))
        adj.setdefault(e.target, []).append((e.source, e))
    if src not in adj:
        return None
    # BFS tracking predecessor edge
    seen: dict[str, BeamEdge | None] = {src: None}
    queue: list[str] = [src]
    while queue:
        cur = queue.pop(0)
        if cur == dst:
            # Reconstruct path
            path: list[BeamEdge] = []
            node = dst
            while seen[node] is not None:
                edge = seen[node]
                path.append(edge)
                # find where we came from
                node = edge.source if edge.target == node else edge.target
            return list(reversed(path))
        for nxt, e in adj.get(cur, []):
            if nxt not in seen:
                seen[nxt] = e
                queue.append(nxt)
    return None


# ---------------------------------------------------------------------------
# Lever arm-distance precheck (Day 35)
# ---------------------------------------------------------------------------


# Reason prefix written into ``TriageResult.reason`` so the search.py archive
# can audit lever arm-distance rejections by string match. Kept as a module
# constant so the search and tests reference one source of truth.
LEVER_ARM_GEOMETRY_REJECTION_REASON = "LEVER_ARM_GEOMETRY_MISMATCH"

# Rejection-stage tag persisted on the TriageResult.
LEVER_ARM_GEOMETRY_REJECTION_STAGE = "triage_lever_arm_geometry"


def _beam_node_centroid(node: BeamNode) -> tuple[float, float]:
    r = node.region
    return 0.5 * (r.x0 + r.x1), 0.5 * (r.y0 + r.y1)


def _check_lever_arm_distances(
    candidate: ArchitectureCandidate,
    beam_network: BeamNetwork,
) -> TriageResult | None:
    """Reject candidates whose lever edges have a parameter arm sum that
    disagrees with the geometric distance between source and target body
    centroids. Returns a populated REJECT TriageResult, or ``None`` if all
    lever edges are within tolerance.

    The tolerance formula MUST stay in lock-step with
    ``nonlinear_compiler._compile_lever``:

        tolerance_mm = max(0.1, 0.01 * arm_total)
        reject if abs(geom_distance - arm_total) > tolerance_mm

    Updating one without the other reintroduces the Day 34 leak: candidates
    pass triage but fail H1 verification.

    The precheck must be called AFTER
    ``compiler._regenerate_lever_dependent_region_hints`` has updated the
    candidate's body region_hints, because the regeneration is what makes
    a stage-A lever's geometry honest under search-mutated arm parameters.
    Since this function reads centroids from ``compiled.beam_network``,
    which is built from post-regeneration ``regions_by_body``, the ordering
    is automatic for any caller using ``compile_candidate``.
    """
    nodes_by_name: dict[str, BeamNode] = {n.name: n for n in beam_network.nodes}
    for edge in candidate.flexures:
        if edge.family != "lever":
            continue
        params = edge.params
        # Defensive: missing arms is a schema problem, not an arm-distance
        # problem; let the H1 compiler raise its own KeyError so the failure
        # mode stays diagnostic.
        if "input_arm_mm" not in params or "output_arm_mm" not in params:
            continue
        input_arm = float(params["input_arm_mm"])
        output_arm = float(params["output_arm_mm"])
        arm_total = input_arm + output_arm
        if arm_total <= 0.0:
            return TriageResult(
                verdict=TriageVerdict.REJECT,
                reason=(
                    f"{LEVER_ARM_GEOMETRY_REJECTION_REASON}: lever edge "
                    f"{edge.name!r}: input_arm_mm + output_arm_mm = "
                    f"{arm_total} is non-positive"
                ),
                rejection_stage=LEVER_ARM_GEOMETRY_REJECTION_STAGE,
                metrics={
                    "lever_arm_edge": edge.name,
                    "lever_arm_input_mm": input_arm,
                    "lever_arm_output_mm": output_arm,
                    "lever_arm_total_mm": arm_total,
                },
            )
        src = nodes_by_name.get(edge.source)
        dst = nodes_by_name.get(edge.target)
        if src is None or dst is None:
            # The connectivity gate handles disconnection; any missing-node
            # case here is a malformed candidate we let downstream surface.
            continue
        sx, sy = _beam_node_centroid(src)
        dx, dy = _beam_node_centroid(dst)
        geom_distance = math.hypot(dx - sx, dy - sy)
        # MIRROR _compile_lever exactly. Do NOT widen.
        tolerance_mm = max(0.1, 0.01 * arm_total)
        if abs(geom_distance - arm_total) > tolerance_mm:
            return TriageResult(
                verdict=TriageVerdict.REJECT,
                reason=(
                    f"{LEVER_ARM_GEOMETRY_REJECTION_REASON}: lever edge "
                    f"{edge.name!r}: geometric distance {geom_distance:.3f} mm "
                    f"between source centroid ({sx:.2f},{sy:.2f}) and target "
                    f"centroid ({dx:.2f},{dy:.2f}) does not match "
                    f"input_arm_mm + output_arm_mm = {arm_total:.3f} mm "
                    f"within tolerance {tolerance_mm:.3f} mm"
                ),
                rejection_stage=LEVER_ARM_GEOMETRY_REJECTION_STAGE,
                metrics={
                    "lever_arm_edge": edge.name,
                    "lever_arm_input_mm": input_arm,
                    "lever_arm_output_mm": output_arm,
                    "lever_arm_total_mm": arm_total,
                    "lever_arm_geom_distance_mm": geom_distance,
                    "lever_arm_tolerance_mm": tolerance_mm,
                    "lever_arm_mismatch_mm": abs(geom_distance - arm_total),
                },
            )
    return None


def triage(spec: FlexureProblemSpec, compiled) -> TriageResult:
    """Reject only on physical/kinematic impossibility.

    Per spec: singular geometry, disconnected ports, no load path,
    impossible flexure under fabrication limits, catastrophic stress
    (>10x allowable, geometry-driven not modeling-driven).

    Day 35: lever arm-distance precheck added (Same gate as H1 verifier;
    catches search-mutated arm sums whose geometric distance is outside
    tolerance, BEFORE wasting a linear FEA evaluation).
    """
    bn: BeamNetwork = compiled.beam_network

    # Connectivity: every motion_transform input -> output must have a path
    for mt in spec.motion_transforms:
        if not _path_exists(bn.edges, mt.input_port, mt.output_port):
            return TriageResult(
                verdict=TriageVerdict.REJECT,
                reason=f"ports '{mt.input_port}' and '{mt.output_port}' disconnected — no load path",
                rejection_stage="triage_connectivity",
            )

    # Lever arm-distance precheck (Day 35): reject candidates whose lever
    # parameter arm sum disagrees with body-centroid distance, mirroring
    # the H1 verifier's tolerance band exactly.
    arm_reject = _check_lever_arm_distances(compiled.candidate, bn)
    if arm_reject is not None:
        return arm_reject

    # Architecture/spec compatibility: the product of per-family natural ratios
    # along the shortest path must be at least target_ratio / 10 to plausibly
    # meet the spec's reduction demand.
    for mt in spec.motion_transforms:
        target_ratio = mt.ratio_input_to_output
        path = _shortest_path_edges(bn.edges, mt.input_port, mt.output_port)
        if path is not None:
            product = 1.0
            for edge in path:
                product *= _NATURAL_RATIO_PER_FAMILY.get(edge.family, 1.5)
            threshold = target_ratio / 10.0
            if product < threshold:
                return TriageResult(
                    verdict=TriageVerdict.REJECT,
                    reason=(
                        f"architecture/spec incompatible: target ratio {target_ratio} requires "
                        f"path natural-ratio product ≥ {threshold:.1f}, "
                        f"candidate path product = {product:.2f}"
                    ),
                    rejection_stage="triage_architecture_spec",
                    metrics={
                        "compat_path_product": product,
                        "compat_threshold": threshold,
                        "compat_target_ratio": target_ratio,
                    },
                )

    # Catastrophic stress (>10x allowable) — Al6061-T6 yield ~ 276 MPa, allowable ~138 MPa
    allowable = 138.0
    for edge in bn.edges:
        if edge.approximate_max_stress_mpa > 10.0 * allowable:
            return TriageResult(
                verdict=TriageVerdict.REJECT,
                reason=f"edge '{edge.name}' approximate stress {edge.approximate_max_stress_mpa:.0f} MPa > 10x allowable",
                rejection_stage="triage_stress",
            )

    # Estimate aggregate stroke (placeholder: harmonic of edge stiffnesses scaled by force)
    if spec.load_cases and spec.load_cases[0].forces:
        force_n = sum(abs(f[2]) for f in spec.load_cases[0].forces)
        total_compliance = sum(1.0 / max(e.approximate_stiffness, 1e-6) for e in bn.edges)
        est_stroke = force_n * total_compliance * 1e-3  # crude, mm
    else:
        est_stroke = None

    return TriageResult(
        verdict=TriageVerdict.ACCEPT,
        reason="passed connectivity + stress checks",
        estimated_stroke_mm=est_stroke,
        estimated_ratio=None,
        estimated_max_stress_mpa=max((e.approximate_max_stress_mpa for e in bn.edges), default=0.0),
        rejection_stage="",
    )
