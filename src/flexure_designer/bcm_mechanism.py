"""Mechanism-level (graph) BCM solver — Phase 2 #9.

Treats the topology parser's output (bodies + necks) as a 2D plane-frame:
each rigid body is one kinematic node with 3 DOFs (ux, uy, theta_z); each
neck is an Euler-Bernoulli beam element. Compared with the legacy "sum of
independent fixed-guided beams in parallel" heuristic, this captures beam
orientation, body-rotation coupling, and mechanism amplification.

Public API: ``BcmNode``, ``BcmBeam2D``, ``BcmGraph``,
``bcm_graph_from_parsed``, ``assemble_stiffness``, ``solve_mechanism``,
``solve_mechanism_compliance``, ``BcmMechanismResult``,
``bcm_evaluate_mechanism``.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field

import numpy as np

# DOF indices on each node
_DOF_UX = 0
_DOF_UY = 1
_DOF_TZ = 2
_NDOF_PER_NODE = 3


# Bodies with OBB length / width >= this threshold are split into 2 internal
# sub-nodes joined by a compliant Euler-Bernoulli beam (instead of a single
# rigid node). Recovers the geometric amplification of slender V-arms whose
# shafts are too wide to be classified as flexure necks. Threshold of 6.0
# (rather than the originally proposed 4.0) was chosen after the toy preset's
# ground/platform blocks parsed at L/w ≈ 4.14-4.22 — the threshold sits
# above plate-spanning rigid blocks but below typical V-arms (L/w ≈ 8-10).
SLENDER_RATIO_THRESHOLD: float = 6.0


class DegenerateGraphError(RuntimeError):
    """Raised when the BCM mechanism graph is unsolvable."""


# ---------------------------------------------------------------------------
# Graph data types
# ---------------------------------------------------------------------------


@dataclass
class BcmNode:
    centroid: tuple[float, float]
    # Last-matched region name (for back-compat introspection); the full set
    # of regions hosted by this body lives in ``region_labels`` so a single
    # body can serve as both load and output node (the toy-spec case where
    # actuator_pad and moving_platform overlap).
    region_label: str | None = None
    region_labels: set[str] = field(default_factory=set)


@dataclass
class BcmBeam2D:
    node_a: int
    node_b: int
    length_mm: float
    angle_rad: float       # orientation of beam (A->B), radians
    EI_n_mm2: float
    EA_n: float
    # Rigid-body offset from each node's centroid to the beam's actual
    # attachment point (mm, global frame). Default (0, 0) preserves the
    # legacy "beam between centroids" behaviour for back-compat. When a
    # neck attaches at the boundary of a body rather than its centroid,
    # the offset captures the rigid lever arm — without it, multiple
    # parallel necks between the same body pair (e.g. V-bridges)
    # collapse to identical centroid-to-centroid beams.
    offset_a: tuple[float, float] = (0.0, 0.0)
    offset_b: tuple[float, float] = (0.0, 0.0)


@dataclass
class BcmGraph:
    nodes: list[BcmNode]
    beams: list[BcmBeam2D] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Step 1: graph adapter
# ---------------------------------------------------------------------------


def _region_host_body_idx(region_poly, parsed_bodies) -> int | None:
    """Index of the parsed body whose polygon contains ``region_poly``'s centroid."""
    if region_poly is None or region_poly.is_empty:
        return None
    centroid = region_poly.centroid
    for i, b in enumerate(parsed_bodies):
        if b.polygon.contains(centroid) or b.polygon.buffer(1e-6).contains(centroid):
            return i
    # Fallback: nearest body within ~10 mm.
    distances = [b.polygon.centroid.distance(centroid) for b in parsed_bodies]
    if not distances:
        return None
    nearest = int(np.argmin(distances))
    return nearest if distances[nearest] < 10.0 else None


def _body_oriented_bbox(polygon) -> tuple[float, float, float]:
    """Return ``(length, width, angle_rad)`` of the polygon's OBB.

    ``length >= width``; ``angle_rad`` is the major-axis orientation. For
    L- or T-shaped bodies the OBB fits the convex hull and may give a
    misleading angle — non-convex bodies are out of scope here.
    """
    if polygon is None or polygon.is_empty:
        return 0.0, 0.0, 0.0
    if not polygon.is_valid or polygon.area <= 1e-9:
        return 0.0, 0.0, 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        obb = polygon.minimum_rotated_rectangle
    if obb is None or obb.is_empty or not hasattr(obb, "exterior"):
        return 0.0, 0.0, 0.0
    coords = list(obb.exterior.coords)
    if len(coords) < 4:
        return 0.0, 0.0, 0.0
    (x0, y0), (x1, y1), (x2, y2) = coords[0], coords[1], coords[2]
    side_a = math.hypot(x1 - x0, y1 - y0)
    side_b = math.hypot(x2 - x1, y2 - y1)
    if not all(math.isfinite(v) for v in (side_a, side_b, x0, y0, x1, y1, x2, y2)):
        return 0.0, 0.0, 0.0
    if side_a >= side_b:
        return float(side_a), float(side_b), float(math.atan2(y1 - y0, x1 - x0))
    return float(side_b), float(side_a), float(math.atan2(y2 - y1, x2 - x1))


def _is_slender(length: float, width: float) -> bool:
    return length / max(width, 1e-9) >= SLENDER_RATIO_THRESHOLD


def _neck_endpoint_pair(neck_polygon) -> tuple[
    tuple[float, float], tuple[float, float]
] | None:
    """Return the two short-edge midpoints of the neck's oriented bbox.

    These approximate the centerline endpoints of the neck — the points
    where the neck attaches to its two host bodies. Returned as
    ``(end0, end1)``; assignment to body_a / body_b is decided by the
    caller based on body-centroid proximity.

    Returns ``None`` if the polygon is empty/invalid.
    """
    if neck_polygon is None or neck_polygon.is_empty:
        return None
    if not neck_polygon.is_valid or neck_polygon.area <= 1e-12:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        obb = neck_polygon.minimum_rotated_rectangle
    if obb is None or obb.is_empty or not hasattr(obb, "exterior"):
        return None
    coords = list(obb.exterior.coords)
    if len(coords) < 4:
        return None
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = (
        coords[0], coords[1], coords[2], coords[3]
    )
    side_a_len = math.hypot(x1 - x0, y1 - y0)
    side_b_len = math.hypot(x2 - x1, y2 - y1)
    if not all(math.isfinite(v) for v in (
        side_a_len, side_b_len, x0, y0, x1, y1, x2, y2, x3, y3
    )):
        return None
    # The two short edges sit on the long-axis ends. If side_a is the long
    # axis, the short edges connect (x1,y1)-(x2,y2) and (x3,y3)-(x0,y0);
    # their midpoints are the attachment points.
    if side_a_len >= side_b_len:
        end0 = (0.5 * (x0 + x3), 0.5 * (y0 + y3))
        end1 = (0.5 * (x1 + x2), 0.5 * (y1 + y2))
    else:
        end0 = (0.5 * (x0 + x1), 0.5 * (y0 + y1))
        end1 = (0.5 * (x2 + x3), 0.5 * (y2 + y3))
    return end0, end1


def _attachment_points_for_neck(
    neck_polygon, body_a_centroid: tuple[float, float],
    body_b_centroid: tuple[float, float],
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Pair neck OBB short-edge midpoints with body centroids by proximity.

    Returns ``(point_for_body_a, point_for_body_b)``. The endpoint nearest
    body_a's centroid is assigned to body_a; the other to body_b.
    """
    pair = _neck_endpoint_pair(neck_polygon)
    if pair is None:
        return None
    e0, e1 = pair
    ax, ay = body_a_centroid
    bx, by = body_b_centroid
    d0a = (e0[0] - ax) ** 2 + (e0[1] - ay) ** 2
    d1a = (e1[0] - ax) ** 2 + (e1[1] - ay) ** 2
    if d0a <= d1a:
        return e0, e1
    return e1, e0


def _closest_node_idx(point_xy: tuple[float, float], indices: tuple[int, ...],
                      nodes: list[BcmNode]) -> int:
    px, py = point_xy
    return min(indices, key=lambda i: (nodes[i].centroid[0] - px) ** 2
                                      + (nodes[i].centroid[1] - py) ** 2)


def bcm_graph_from_parsed(parsed_topology, spec) -> BcmGraph:
    """Build a ``BcmGraph`` from a ``MechanismGraph`` + ``Spec``.

    Non-slender bodies (L/w < ``SLENDER_RATIO_THRESHOLD``) become a single
    rigid node at the body centroid. Slender bodies are split into two
    sub-nodes at the OBB endpoints, joined by an internal compliant beam
    of width = OBB short side — recovering the Euler-Bernoulli compliance
    of arms that the parser classifies as bodies because their width
    exceeds the neck threshold (BRIDGE_AMPLIFIER_DESIGN §3a path (b)).
    Each neck and each spec region (fixed_mount/actuator_pad/moving_platform)
    is attached to whichever sub-node of its host body lies closest, so the
    BCM solver does not see load and output co-located. Raises
    ``DegenerateGraphError`` if a required region matches no body.
    """
    from flexure_designer.geometry import region_polygon

    bodies = parsed_topology.bodies
    necks = parsed_topology.necks

    E_mpa = spec.plate.material.young_modulus_gpa * 1000.0
    t = float(spec.plate.thickness)

    nodes: list[BcmNode] = []
    beams: list[BcmBeam2D] = []
    body_to_node_indices: dict[int, tuple[int, ...]] = {}
    for body in bodies:
        cx = float(body.polygon.centroid.x)
        cy = float(body.polygon.centroid.y)
        length, width, angle = _body_oriented_bbox(body.polygon)
        if length > 0.0 and width > 0.0 and _is_slender(length, width):
            # Split: place sub-nodes at body centroid ± (L/2)·(cos a, sin a).
            half = length / 2.0
            ux, uy = math.cos(angle), math.sin(angle)
            n0 = BcmNode(centroid=(cx - half * ux, cy - half * uy))
            n1 = BcmNode(centroid=(cx + half * ux, cy + half * uy))
            i0 = len(nodes)
            nodes.append(n0)
            i1 = len(nodes)
            nodes.append(n1)
            body_to_node_indices[body.id] = (i0, i1)
            # Internal compliant beam: thickness = OBB short side, length =
            # OBB long side. Direction from sub-node 0 to sub-node 1.
            I = t * width ** 3 / 12.0
            A = t * width
            beams.append(BcmBeam2D(
                node_a=i0, node_b=i1,
                length_mm=float(length),
                angle_rad=float(angle),
                EI_n_mm2=float(E_mpa * I),
                EA_n=float(E_mpa * A),
            ))
        else:
            i0 = len(nodes)
            nodes.append(BcmNode(centroid=(cx, cy)))
            body_to_node_indices[body.id] = (i0,)

    # Region assignment: closest sub-node of host body wins.
    id_to_body = {b.id: b for b in bodies}
    body_id_list = [b.id for b in bodies]
    for region_name in ("fixed_mount", "actuator_pad", "moving_platform"):
        try:
            rpoly = region_polygon(spec, region_name)
        except Exception:
            continue
        host_idx_in_bodies = _region_host_body_idx(rpoly, bodies)
        if host_idx_in_bodies is None:
            raise DegenerateGraphError(
                f"BCM-graph: spec region '{region_name}' is not on any parsed "
                f"body (n_bodies={len(bodies)})."
            )
        host_body_id = body_id_list[host_idx_in_bodies]
        candidates = body_to_node_indices[host_body_id]
        rc = rpoly.centroid
        chosen = _closest_node_idx((float(rc.x), float(rc.y)), candidates, nodes)
        nodes[chosen].region_label = region_name
        nodes[chosen].region_labels.add(region_name)

    # Neck → BcmBeam2D: each neck connects whichever sub-nodes of its two
    # end-bodies lie closest to the neck centroid. Beam endpoints are placed
    # at the neck's actual attachment points (OBB short-edge midpoints), and
    # the rigid offset from each sub-node centroid to the attachment point
    # is recorded so the kinematic relation is preserved.
    for neck in necks:
        a_indices = body_to_node_indices.get(neck.body_a)
        b_indices = body_to_node_indices.get(neck.body_b)
        if a_indices is None or b_indices is None:
            continue
        w = float(neck.width_mm)
        if w <= 0.0 or neck.length_mm <= 0.0:
            continue
        # Use the neck polygon centroid when available; fall back to midpoint
        # of the two host-body centroids if the neck has no polygon.
        body_a_obj = id_to_body.get(neck.body_a)
        body_b_obj = id_to_body.get(neck.body_b)
        if body_a_obj is None or body_b_obj is None:
            continue
        ba_centroid = (
            float(body_a_obj.polygon.centroid.x),
            float(body_a_obj.polygon.centroid.y),
        )
        bb_centroid = (
            float(body_b_obj.polygon.centroid.x),
            float(body_b_obj.polygon.centroid.y),
        )
        neck_poly = getattr(neck, "polygon", None)
        if neck_poly is not None and not neck_poly.is_empty:
            nc = neck_poly.centroid
            neck_xy = (float(nc.x), float(nc.y))
        else:
            neck_xy = (
                0.5 * (ba_centroid[0] + bb_centroid[0]),
                0.5 * (ba_centroid[1] + bb_centroid[1]),
            )
        a = _closest_node_idx(neck_xy, a_indices, nodes)
        b = _closest_node_idx(neck_xy, b_indices, nodes)
        if a == b:
            continue
        I = t * w ** 3 / 12.0
        A = t * w

        # Compute attachment points (one per host body); fall back to host
        # body centroids if the neck polygon doesn't yield a clean OBB.
        attach_pair = None
        if neck_poly is not None:
            attach_pair = _attachment_points_for_neck(
                neck_poly, ba_centroid, bb_centroid
            )
        if attach_pair is None:
            attach_a = ba_centroid
            attach_b = bb_centroid
        else:
            attach_a, attach_b = attach_pair

        sub_a_centroid = nodes[a].centroid
        sub_b_centroid = nodes[b].centroid
        offset_a = (attach_a[0] - sub_a_centroid[0],
                    attach_a[1] - sub_a_centroid[1])
        offset_b = (attach_b[0] - sub_b_centroid[0],
                    attach_b[1] - sub_b_centroid[1])

        # Length and orientation now refer to the *attachment-to-attachment*
        # vector — not centroid-to-centroid. This is what makes V-arms with
        # a shared body pair behave like geometrically distinct beams.
        bx_minus_ax = attach_b[0] - attach_a[0]
        by_minus_ay = attach_b[1] - attach_a[1]
        attach_dist = math.hypot(bx_minus_ax, by_minus_ay)
        if attach_dist <= 1e-9:
            # Degenerate — fall back to the parser-reported length and the
            # centroid-to-centroid orientation.
            ax, ay = sub_a_centroid
            bxc, byc = sub_b_centroid
            angle_rad = math.atan2(byc - ay, bxc - ax)
            beam_length = float(neck.length_mm)
        else:
            angle_rad = math.atan2(by_minus_ay, bx_minus_ax)
            # Use the parser's neck length (medial-axis based, accounts for
            # curved necks) when it agrees with the OBB endpoint distance to
            # within a factor of 2; otherwise prefer the OBB distance which
            # is what the rigid-offset geometry actually corresponds to.
            parsed_L = float(neck.length_mm)
            if 0.5 * attach_dist <= parsed_L <= 2.0 * attach_dist:
                beam_length = parsed_L
            else:
                beam_length = attach_dist

        beams.append(BcmBeam2D(
            node_a=a, node_b=b,
            length_mm=beam_length,
            angle_rad=float(angle_rad),
            EI_n_mm2=float(E_mpa * I),
            EA_n=float(E_mpa * A),
            offset_a=offset_a,
            offset_b=offset_b,
        ))

    return BcmGraph(nodes=nodes, beams=beams)


# ---------------------------------------------------------------------------
# Step 2: stiffness assembly
# ---------------------------------------------------------------------------


def _local_beam_stiffness(L: float, EI: float, EA: float) -> np.ndarray:
    """Standard 6×6 plane-frame element stiffness, local coords."""
    EAL = EA / L
    EIL = EI / L
    EIL2 = EI / (L * L)
    EIL3 = EI / (L ** 3)
    k = np.zeros((6, 6))
    k[0, 0] = k[3, 3] = EAL
    k[0, 3] = k[3, 0] = -EAL
    k[1, 1] = k[4, 4] = 12.0 * EIL3
    k[1, 4] = k[4, 1] = -12.0 * EIL3
    k[1, 2] = k[2, 1] = k[1, 5] = k[5, 1] = 6.0 * EIL2
    k[4, 2] = k[2, 4] = k[4, 5] = k[5, 4] = -6.0 * EIL2
    k[2, 2] = k[5, 5] = 4.0 * EIL
    k[2, 5] = k[5, 2] = 2.0 * EIL
    return k


def _rotation_block(angle_rad: float) -> np.ndarray:
    """6×6 transform T (local→global). Block-diag: 2×2 rotation on (ux,uy), I on theta."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    T = np.zeros((6, 6))
    T[0, 0] = T[1, 1] = T[3, 3] = T[4, 4] = c
    T[0, 1] = T[3, 4] = -s
    T[1, 0] = T[4, 3] = s
    T[2, 2] = T[5, 5] = 1.0
    return T


def _rigid_offset_block(
    offset_a: tuple[float, float], offset_b: tuple[float, float]
) -> np.ndarray:
    """6×6 rigid-offset transform mapping centroid DOFs → attachment DOFs.

    For a 2D rigid body with centroid (x_c, y_c) and attachment (x_a, y_a),
    the offset d = (dx, dy) = (x_a - x_c, y_a - y_c) gives the linearised
    relation::

        u_a = u_c - dy * theta_c
        v_a = v_c + dx * theta_c
        theta_a = theta_c

    Applied as a block-diagonal of the 3×3 rigid-offset matrix for each
    end. ``T_total @ u_centroid = u_attachment``; the element stiffness in
    centroid DOFs is ``T_total^T @ K_attach @ T_total``.
    """
    dxA, dyA = offset_a
    dxB, dyB = offset_b
    T = np.eye(6)
    T[0, 2] = -dyA
    T[1, 2] = dxA
    T[3, 5] = -dyB
    T[4, 5] = dxB
    return T


def _element_stiffness_centroid(beam: BcmBeam2D) -> np.ndarray:
    """6×6 element stiffness in *centroid* DOFs (not attachment DOFs).

    Pipeline: local beam-frame K → rotate to global at attachment DOFs →
    apply rigid-offset transform to express in centroid DOFs. When both
    offsets are zero this collapses to the legacy ``T·K·T^T`` form.
    """
    k_loc = _local_beam_stiffness(beam.length_mm, beam.EI_n_mm2, beam.EA_n)
    R = _rotation_block(beam.angle_rad)
    k_attach_glob = R @ k_loc @ R.T
    T_off = _rigid_offset_block(beam.offset_a, beam.offset_b)
    return T_off.T @ k_attach_glob @ T_off


def assemble_stiffness(graph: BcmGraph) -> np.ndarray:
    """Assemble the global 3·N × 3·N stiffness matrix."""
    n = len(graph.nodes)
    K = np.zeros((_NDOF_PER_NODE * n, _NDOF_PER_NODE * n))
    for beam in graph.beams:
        k_glob = _element_stiffness_centroid(beam)
        a, b = beam.node_a, beam.node_b
        dofs = [3 * a, 3 * a + 1, 3 * a + 2, 3 * b, 3 * b + 1, 3 * b + 2]
        for i in range(6):
            for j in range(6):
                K[dofs[i], dofs[j]] += k_glob[i, j]
    return K


# ---------------------------------------------------------------------------
# Step 3: solve with BCs
# ---------------------------------------------------------------------------


def _free_dofs(
    graph: BcmGraph,
    fixed_node_idx: int,
    extra_locked_dofs: list[tuple[int, int]] | None = None,
) -> np.ndarray:
    """Compute the global free-DOF index array for a graph.

    Locks all 3 DOFs of ``fixed_node_idx``, any DOFs in ``extra_locked_dofs``,
    and all DOFs of orphan bodies (no incident beams). Used by both the
    primary solver and the adjoint gradient.
    """
    n = len(graph.nodes)
    fixed_dofs: set[int] = set()
    for d in range(_NDOF_PER_NODE):
        fixed_dofs.add(_NDOF_PER_NODE * fixed_node_idx + d)
    for nd, dof in (extra_locked_dofs or []):
        fixed_dofs.add(_NDOF_PER_NODE * nd + dof)
    nodes_with_beams: set[int] = set()
    for beam in graph.beams:
        nodes_with_beams.add(beam.node_a)
        nodes_with_beams.add(beam.node_b)
    for i in range(n):
        if i not in nodes_with_beams:
            for d in range(_NDOF_PER_NODE):
                fixed_dofs.add(_NDOF_PER_NODE * i + d)
    free_mask = np.ones(_NDOF_PER_NODE * n, dtype=bool)
    for d in fixed_dofs:
        free_mask[d] = False
    return np.where(free_mask)[0]


def solve_mechanism(
    graph: BcmGraph,
    force_node_idx: int,
    force_value: float,
    force_dof: int,
    fixed_node_idx: int,
    extra_locked_dofs: list[tuple[int, int]] | None = None,
    additional_moments: dict[int, float] | None = None,
) -> np.ndarray:
    """Solve K·u = f. ``force_dof`` ∈ {0=ux, 1=uy, 2=theta_z}. Clamps node
    ``fixed_node_idx`` (all 3 DOFs) plus any DOFs in ``extra_locked_dofs``.

    Auto-locks orphan nodes (bodies with no beams) — topology-parser noise
    routinely produces tiny corner bodies untouched by any neck, which would
    otherwise leave 3 unconstrained DOFs and a singular K. ``additional_moments``
    (node_idx → M) lets a region-centroid load be applied as F at body centroid
    + equivalent moment ``-dy·Fx + dx·Fy``."""
    n = len(graph.nodes)
    if n == 0:
        raise DegenerateGraphError("BCM-solve: empty graph")
    if not graph.beams:
        raise DegenerateGraphError("BCM-solve: graph has no beams")

    K = assemble_stiffness(graph)
    f = np.zeros(_NDOF_PER_NODE * n)
    f[_NDOF_PER_NODE * force_node_idx + force_dof] = force_value
    if additional_moments:
        for nd, m in additional_moments.items():
            f[_NDOF_PER_NODE * nd + _DOF_TZ] += float(m)

    free = _free_dofs(graph, fixed_node_idx, extra_locked_dofs)

    K_ff = K[np.ix_(free, free)]
    f_f = f[free]

    try:
        u_f = np.linalg.solve(K_ff, f_f)
    except np.linalg.LinAlgError as exc:
        raise DegenerateGraphError(
            f"BCM-solve: singular stiffness matrix ({exc})"
        ) from exc
    if not np.all(np.isfinite(u_f)):
        raise DegenerateGraphError("BCM-solve: non-finite displacements")

    u = np.zeros(_NDOF_PER_NODE * n)
    u[free] = u_f
    return u


def solve_mechanism_compliance(
    graph: BcmGraph,
    force_node_idx: int,
    force_dof: int,
    force_value: float,
    fixed_node_idx: int,
    extra_locked_dofs: list[tuple[int, int]] | None = None,
    output_node_idx: int | None = None,
    output_dof: int | None = None,
) -> float:
    """Compliance: displacement at (output_node, output_dof) per unit ``force_value``.
    Defaults output to the same DOF where the load was applied (driving-point).
    """
    u = solve_mechanism(
        graph, force_node_idx=force_node_idx, force_value=force_value,
        force_dof=force_dof, fixed_node_idx=fixed_node_idx,
        extra_locked_dofs=extra_locked_dofs,
    )
    if output_node_idx is None:
        output_node_idx = force_node_idx
    if output_dof is None:
        output_dof = force_dof
    return float(u[_NDOF_PER_NODE * output_node_idx + output_dof] / force_value)


# ---------------------------------------------------------------------------
# Step 4: end-to-end mechanism evaluation
# ---------------------------------------------------------------------------


def _dof_index(dof: str) -> int:
    return {"x": _DOF_UX, "y": _DOF_UY, "theta_z": _DOF_TZ}[dof]


def _perpendicular_dof_index(dof: str) -> int:
    """DOF index for the perpendicular translation (parasitic compliance)."""
    return {"x": _DOF_UY, "y": _DOF_UX, "theta_z": _DOF_UY}[dof]


def _region_offset(spec, name: str, bc: tuple[float, float]) -> tuple[float, float]:
    """(dx, dy) from body centroid ``bc`` to spec region ``name`` centroid."""
    from flexure_designer.geometry import region_polygon
    try:
        p = region_polygon(spec, name)
    except Exception:
        return (0.0, 0.0)
    if p is None or p.is_empty:
        return (0.0, 0.0)
    return (float(p.centroid.x) - bc[0], float(p.centroid.y) - bc[1])


def _region_disp(u: np.ndarray, node_idx: int, off: tuple[float, float],
                 dof: int) -> float:
    """Body-centroid DOF → region-centroid DOF: u_r = u + (-dy, +dx)·theta."""
    b = _NDOF_PER_NODE * node_idx
    if dof == _DOF_UX: return float(u[b] - off[1] * u[b + 2])
    if dof == _DOF_UY: return float(u[b + 1] + off[0] * u[b + 2])
    return float(u[b + 2])


@dataclass
class BcmMechanismResult:
    compliance_intended: float    # output disp (intended_dof) per unit input force
    compliance_parasitic: float   # perpendicular-DOF disp at output per unit input
    amplification: float          # |output_disp / input_disp|
    parasitic_ratio: float        # intended / parasitic compliance (≥1 = on-axis)
    stroke_at_force: float        # output disp at spec.motion.max_actuator_force_n
    is_kinematically_connected: bool


def bcm_evaluate_mechanism(
    candidate, spec, *, parsed_topology=None
) -> BcmMechanismResult:
    """End-to-end mechanism BCM: realize → parse → graph → solve.

    Raises ``DegenerateGraphError`` for unparseable topologies; returns an
    ``is_kinematically_connected=False`` result if K is singular.

    Parameters
    ----------
    parsed_topology : MechanismGraph | None
        Optional pre-parsed topology graph. If provided, the internal
        ``parse_topology`` call is skipped (Phase 2 #10 parser cache reuse).
        When ``None``, the parser is invoked here as before.
    """
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    if parsed_topology is None:
        poly = realize_candidate(candidate, spec)
        parsed = parse_topology(poly, spec)
    else:
        parsed = parsed_topology
    if not parsed.bodies:
        raise DegenerateGraphError("BCM-mechanism: parser returned 0 bodies")
    if not parsed.necks:
        raise DegenerateGraphError("BCM-mechanism: parser returned 0 necks")

    graph = bcm_graph_from_parsed(parsed, spec)

    def _find(label: str) -> int | None:
        for i, n in enumerate(graph.nodes):
            if label in n.region_labels:
                return i
        return None

    ground_idx = _find("fixed_mount")
    act_idx = _find("actuator_pad")
    out_idx = _find("moving_platform")
    if ground_idx is None or act_idx is None or out_idx is None:
        raise DegenerateGraphError("BCM-mechanism: missing region host bodies")

    intended_dof = spec.motion.intended_dof
    actuator_dof = spec.motion.actuator_dof or intended_dof
    in_dof_idx = _dof_index(actuator_dof)
    out_dof_idx = _dof_index(intended_dof)
    parasitic_idx = _perpendicular_dof_index(intended_dof)

    # Phase 2 #9 follow-up: input load applied at the actuator_pad region
    # centroid (≠ body centroid) and output read at moving_platform region
    # centroid. F at region == F at centroid + moment (-dy·Fx + dx·Fy);
    # u_region = u_centroid + (-dy, +dx)·theta. See BcmBeam2D rigid offsets.
    ap_off = _region_offset(spec, "actuator_pad", graph.nodes[act_idx].centroid)
    mp_off = _region_offset(spec, "moving_platform", graph.nodes[out_idx].centroid)
    Fx = float(in_dof_idx == _DOF_UX)
    Fy = float(in_dof_idx == _DOF_UY)
    eq_m = -ap_off[1] * Fx + ap_off[0] * Fy

    try:
        u = solve_mechanism(
            graph, force_node_idx=act_idx, force_value=1.0,
            force_dof=in_dof_idx, fixed_node_idx=ground_idx,
            additional_moments={act_idx: eq_m} if eq_m != 0.0 else None,
        )
    except DegenerateGraphError:
        return BcmMechanismResult(
            compliance_intended=float("inf"), compliance_parasitic=0.0,
            amplification=0.0, parasitic_ratio=0.0, stroke_at_force=0.0,
            is_kinematically_connected=False,
        )

    input_disp = _region_disp(u, act_idx, ap_off, in_dof_idx)
    output_disp = _region_disp(u, out_idx, mp_off, out_dof_idx)
    parasitic_disp = _region_disp(u, out_idx, mp_off, parasitic_idx)

    compliance_intended = abs(float(output_disp))
    compliance_parasitic = abs(float(parasitic_disp))
    amplification = (
        float(abs(output_disp) / abs(input_disp))
        if abs(input_disp) > 1e-15 else 0.0
    )
    parasitic_ratio = (
        compliance_intended / compliance_parasitic
        if compliance_parasitic > 1e-15 else float("inf")
    )
    stroke_at_force = compliance_intended * float(spec.motion.max_actuator_force_n)

    return BcmMechanismResult(
        compliance_intended=compliance_intended,
        compliance_parasitic=compliance_parasitic,
        amplification=amplification,
        parasitic_ratio=parasitic_ratio,
        stroke_at_force=stroke_at_force,
        is_kinematically_connected=True,
    )


# ---------------------------------------------------------------------------
# Phase 2 #12: Adjoint sensitivities — dC/dw_i
# ---------------------------------------------------------------------------
#
# For C(w) = e_out^T u(w) with K(w) u = F (F constant), the adjoint identity
#     dC/dw_i = -lambda^T (dK/dw_i) u
# where lambda solves K^T lambda = e_out (here K is symmetric so lambda is
# the displacement under a unit load at the output DOF).
#
# Per-beam parameter is the blade width w. With EI = E·t·w^3/12 and
# EA = E·t·w, we have dEA/dw = E·t and dEI/dw = E·t·w^2/4 = 3·EI/w. The
# rotation transform T does not depend on w, so the gradient of the global
# element stiffness is just T·(dK_local/dw)·T^T re-assembled at the same
# DOFs as the original element.


def _local_beam_stiffness_gradient(
    L: float, dEI_dw: float, dEA_dw: float
) -> np.ndarray:
    """6×6 derivative dK_local/dw — same form as ``_local_beam_stiffness``
    with EI → dEI/dw and EA → dEA/dw."""
    return _local_beam_stiffness(L, dEI_dw, dEA_dw)


def _element_stiffness_gradient(beam: BcmBeam2D, w_mm: float) -> np.ndarray:
    """6×6 dK_global/dw for a single beam at current width ``w_mm``.

    Uses dEI/dw = 3·EI/w and dEA/dw = EA/w, derived from EI = E·t·w³/12
    and EA = E·t·w (chain rule). The plate thickness ``t`` and modulus ``E``
    drop out of the ratio so we do not need to re-derive them here.
    """
    if w_mm <= 0.0:
        raise ValueError(f"beam width must be positive, got {w_mm}")
    dEI_dw = 3.0 * beam.EI_n_mm2 / w_mm
    dEA_dw = beam.EA_n / w_mm
    dk_loc = _local_beam_stiffness_gradient(beam.length_mm, dEI_dw, dEA_dw)
    R = _rotation_block(beam.angle_rad)
    dk_attach_glob = R @ dk_loc @ R.T
    T_off = _rigid_offset_block(beam.offset_a, beam.offset_b)
    return T_off.T @ dk_attach_glob @ T_off


def assemble_stiffness_gradient(
    graph: BcmGraph, beam_idx: int, w_mm: float
) -> np.ndarray:
    """Assemble the global (3·N × 3·N) dK/dw_i for ``beam_idx``.

    Same scatter as ``assemble_stiffness`` but only one element contributes.
    """
    n = len(graph.nodes)
    dK = np.zeros((_NDOF_PER_NODE * n, _NDOF_PER_NODE * n))
    beam = graph.beams[beam_idx]
    dk_glob = _element_stiffness_gradient(beam, w_mm)
    a, b = beam.node_a, beam.node_b
    dofs = [3 * a, 3 * a + 1, 3 * a + 2, 3 * b, 3 * b + 1, 3 * b + 2]
    for i in range(6):
        for j in range(6):
            dK[dofs[i], dofs[j]] += dk_glob[i, j]
    return dK


def compute_beam_moments(graph: BcmGraph, u: np.ndarray) -> np.ndarray:
    """Per-beam peak bending moment ``max(|M_a|, |M_b|)`` from a solved ``u``.

    For each beam, recovers the local-coordinate end-DOF forces
    ``f_local = K_local · T · u_global``. The third and sixth entries are
    the end moments ``M_a``, ``M_b``; for a uniform-section Euler-Bernoulli
    beam the moment is linear along the span, so the absolute peak occurs
    at one of the two ends. Returned in N·mm (same units as ``EI`` × 1/mm).
    """
    moments = np.zeros(len(graph.beams))
    for i, beam in enumerate(graph.beams):
        k_loc = _local_beam_stiffness(beam.length_mm, beam.EI_n_mm2, beam.EA_n)
        R = _rotation_block(beam.angle_rad)
        T_off = _rigid_offset_block(beam.offset_a, beam.offset_b)
        a, b = beam.node_a, beam.node_b
        u_centroid = np.concatenate([
            u[_NDOF_PER_NODE * a : _NDOF_PER_NODE * a + _NDOF_PER_NODE],
            u[_NDOF_PER_NODE * b : _NDOF_PER_NODE * b + _NDOF_PER_NODE],
        ])
        # centroid DOF -> attachment DOF via T_off, then global -> local via R.T
        u_attach = T_off @ u_centroid
        u_local = R.T @ u_attach
        f_local = k_loc @ u_local
        moments[i] = max(abs(float(f_local[2])), abs(float(f_local[5])))
    return moments


def bcm_compliance_gradient(
    graph: BcmGraph,
    force_node_idx: int,
    force_dof: int,
    force_value: float,
    fixed_node_idx: int,
    beam_widths_mm: list[float],
    extra_locked_dofs: list[tuple[int, int]] | None = None,
    output_node_idx: int | None = None,
    output_dof: int | None = None,
) -> np.ndarray:
    """Closed-form adjoint gradient dC/dw_i for each beam in ``graph``.

    Compliance is defined as the displacement at ``(output_node_idx,
    output_dof)`` per unit ``force_value`` (matching
    ``solve_mechanism_compliance``). When the output DOF equals the input
    DOF the problem is self-adjoint and ``lambda = u / force_value`` —
    we still solve the adjoint system explicitly so the same code path
    handles mixed-port (input ≠ output) sensitivities.

    ``beam_widths_mm[i]`` is the current width of ``graph.beams[i]`` in mm,
    needed because ``BcmBeam2D`` stores EI/EA rather than w directly.

    Returns
    -------
    np.ndarray of shape (n_beams,), units mm/(N·mm) per mm of width.

    Example (mma-python integration sketch — not wired here)::

        from mmapy import mmasub
        # gradient is df0dx in mma's notation; widths are the design variables
        grads = bcm_compliance_gradient(graph, ..., beam_widths_mm=widths)
        df0dx = grads.reshape(-1, 1)
        xmma, *_ = mmasub(m=0, n=len(widths), iter=k, xval=widths,
                          xmin=w_min, xmax=w_max, ..., df0dx=df0dx, ...)
    """
    n = len(graph.nodes)
    if n == 0:
        raise DegenerateGraphError("BCM-grad: empty graph")
    if not graph.beams:
        raise DegenerateGraphError("BCM-grad: graph has no beams")
    if len(beam_widths_mm) != len(graph.beams):
        raise ValueError(
            f"beam_widths_mm has {len(beam_widths_mm)} entries, "
            f"graph has {len(graph.beams)} beams"
        )

    if output_node_idx is None:
        output_node_idx = force_node_idx
    if output_dof is None:
        output_dof = force_dof

    K = assemble_stiffness(graph)
    free = _free_dofs(graph, fixed_node_idx, extra_locked_dofs)
    K_ff = K[np.ix_(free, free)]

    f = np.zeros(_NDOF_PER_NODE * n)
    f[_NDOF_PER_NODE * force_node_idx + force_dof] = force_value
    e_out = np.zeros(_NDOF_PER_NODE * n)
    e_out[_NDOF_PER_NODE * output_node_idx + output_dof] = 1.0

    try:
        u_f = np.linalg.solve(K_ff, f[free])
        lam_f = np.linalg.solve(K_ff.T, e_out[free])
    except np.linalg.LinAlgError as exc:
        raise DegenerateGraphError(f"BCM-grad: singular stiffness ({exc})") from exc

    u = np.zeros(_NDOF_PER_NODE * n)
    lam = np.zeros(_NDOF_PER_NODE * n)
    u[free] = u_f
    lam[free] = lam_f

    # C = e_out^T u / force_value, so scale grad by 1/force_value:
    inv_F = 1.0 / float(force_value)
    grads = np.zeros(len(graph.beams))
    for i in range(len(graph.beams)):
        dKi = assemble_stiffness_gradient(graph, i, beam_widths_mm[i])
        grads[i] = -float(lam @ dKi @ u) * inv_F
    return grads
