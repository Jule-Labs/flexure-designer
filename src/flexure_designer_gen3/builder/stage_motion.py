"""In-plane stroke clearance from the slotted plate's quadratic boundary."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely import LineString, Polygon, STRtree
from shapely.errors import GEOSException
from shapely.geometry.polygon import orient

_CHORD_TOL_MM = 0.00025
_SEAT_TOL_MM = 1e-5
_INTERVALS_PER_DIRECTION = 16
_MAX_SUBDIVISIONS = 128


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _shapes(t):
    return np.stack(((1 - t) * (1 - 2 * t), t * (2 * t - 1), 4 * t * (1 - t)), axis=-1)


@dataclass(frozen=True)
class _Boundary:
    rest: np.ndarray
    stroke: np.ndarray
    offset: np.ndarray
    # Each ring is stored once, with a wraparound index for its closing edge.
    starts: np.ndarray
    next: np.ndarray
    rings: np.ndarray
    chord_error: float

    def polygon(self, vertices):
        exterior, *holes = np.split(vertices, self.starts[1:])
        return Polygon(exterior, holes)


def _boundary(polygon, points, connectivity, stroke, offset):
    corners = points[connectivity[:, :3]]
    winding = _cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    if np.any(winding == 0):
        raise ValueError("The motion mesh contains a degenerate triangle.")
    connectivity = connectivity.copy()
    connectivity[winding < 0] = connectivity[winding < 0][:, (0, 2, 1, 5, 4, 3)]
    edges = connectivity[:, ((0, 1, 3), (1, 2, 4), (2, 0, 5))].reshape(-1, 3)
    _, keys, counts = np.unique(
        np.sort(edges[:, :2], axis=1), axis=0, return_inverse=True, return_counts=True
    )
    edges = edges[counts[keys] == 1]
    by_start = {a: (a, b, m) for a, b, m in edges}
    if counts.max() > 2 or len(by_start) != len(edges):
        raise ValueError("The motion mesh boundary is nonmanifold.")
    loops = []
    while by_start:
        start = next(iter(by_start))
        edge = by_start.pop(start)
        loop = [edge]
        while edge[1] != start:
            edge = by_start.pop(edge[1], None)
            if edge is None:
                raise ValueError("The motion mesh has an open boundary.")
            loop.append(edge)
        loops.append(np.array(loop))
    if len(loops) != len(polygon.interiors) + 1:
        raise ValueError("The motion mesh does not resolve every outline ring.")
    # The exterior encloses every slot, so it has the largest absolute area.
    loops.sort(key=lambda loop: Polygon(points[loop[:, 0]]).area, reverse=True)
    starts = []
    rest, motions, offsets = [], [], []
    chord_error = 0.0
    for loop in loops:
        starts.append(len(rest))
        p, u, v = points[loop], stroke[loop], offset[loop]
        # Quadratic interpolation has maximum chord error at the midpoint.
        sag = np.maximum.reduce(
            [
                np.linalg.norm(d[:, 2] - (d[:, 0] + d[:, 1]) / 2, axis=1)
                for d in (p + v + u, p + v - u, p)
            ]
        )
        subdivisions = np.maximum(1, np.ceil(np.sqrt(sag / _CHORD_TOL_MM))).astype(int)
        if np.any(subdivisions > _MAX_SUBDIVISIONS):
            raise ValueError("The boundary curvature exceeds the motion sampling budget.")
        chord_error = max(chord_error, float(np.max(sag / subdivisions**2)))
        for pi, ui, vi, count in zip(p, u, v, subdivisions, strict=True):
            shapes = _shapes(np.arange(count) / count)
            rest.extend(shapes @ pi)
            motions.extend(shapes @ ui)
            offsets.extend(shapes @ vi)
    rest = np.asarray(rest)
    ends = np.array([*starts[1:], len(rest)])
    next_idx = np.arange(1, len(rest) + 1)
    next_idx[ends - 1] = starts
    ring_ids = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(rest)]))
    boundary = _Boundary(
        rest,
        np.asarray(motions),
        np.asarray(offsets),
        np.asarray(starts),
        next_idx,
        ring_ids,
        chord_error,
    )
    nominal = boundary.polygon(rest)
    if not nominal.is_valid or nominal.boundary.hausdorff_distance(polygon.boundary) > _SEAT_TOL_MM:
        raise ValueError("The motion mesh boundary does not match the nominal outline.")
    return boundary, np.vstack(loops)


@dataclass(frozen=True)
class _Pocket:
    corners: np.ndarray
    stroke: np.ndarray
    offset: np.ndarray
    face_nodes: tuple[np.ndarray, np.ndarray]


def _prepare_pocket(pocket, polygon, boundary, edges, points, stroke, offset):
    corners = np.array(orient(pocket).exterior.coords)[:-1, :2]
    if len(corners) != 4 or pocket.interiors:
        return None
    faces = shapely.linestrings(np.stack((corners, np.roll(corners, -1, axis=0)), axis=1))
    overlap = shapely.length(shapely.intersection(faces, polygon.boundary.buffer(_SEAT_TOL_MM)))
    seated = overlap >= 0.95 * shapely.length(faces)
    pairs = [i for i in range(2) if seated[i] and seated[i + 2]]
    if not pairs:
        return None
    first = min(pairs, key=lambda i: faces[i].length)
    corners = np.roll(corners, -first, axis=0)
    shifts, biases, face_nodes = [], [], []
    edge_points = points[edges]
    for a, b in ((corners[0], corners[1]), (corners[2], corners[3])):
        length = np.linalg.norm(b - a)
        axis = (b - a) / length
        on_line = np.abs(_cross(axis, edge_points - a)) <= _SEAT_TOL_MM
        lo, hi = ((edge_points[:, :2] - a) @ axis).T
        on_face = on_line.all(axis=1) & (np.abs(hi - lo) > _SEAT_TOL_MM)
        for at in (0, length):
            hits = np.flatnonzero(
                on_face
                & (np.minimum(lo, hi) <= at + _SEAT_TOL_MM)
                & (np.maximum(lo, hi) >= at - _SEAT_TOL_MM)
            )
            if not len(hits):
                raise ValueError("The motion mesh does not resolve the pocket seat corners.")
            i = hits[0]
            shapes = _shapes(np.clip((at - lo[i]) / (hi[i] - lo[i]), 0, 1))
            shifts.append(shapes @ stroke[edges[i]])
            biases.append(shapes @ offset[edges[i]])
        along = (boundary.rest - a) @ axis
        face_nodes.append(
            np.flatnonzero(
                (np.abs(_cross(axis, boundary.rest - a)) <= _SEAT_TOL_MM)
                & (along >= -_SEAT_TOL_MM)
                & (along <= length + _SEAT_TOL_MM)
            )
        )
    return _Pocket(corners, np.array(shifts), np.array(biases), tuple(face_nodes))


def _report(status, reason, samples, gap=None, fraction=None, xy=None, kind=None, index=None):
    return {
        "status": status,
        "reason": reason,
        "gap_mm": gap,
        "fraction": fraction,
        "xy": xy,
        "kind": kind,
        "obstacle_index": index,
        "samples": samples,
        "assumptions": {
            "deformation": (
                "In-plane linear plate displacement scaled by signed command, "
                "plus any zero-command load offset."
            ),
            "boundary": "Quadratic element edges approximated by straight chords.",
            "boundary_chord_tolerance_mm": _CHORD_TOL_MM,
            "sampling": "Uniform signed stroke fractions; clearance is evaluated at these samples.",
            "self_gap": "Measured across visible voids between nonlocal opposing boundary faces.",
            "pockets": (
                "Seated footprints follow the two pairs of end corners. Side interference "
                "excludes end contact and the measured seat bow. Other footprints stay fixed."
            ),
        },
    }


def _xy(geometry):
    return [float(v) for v in shapely.get_coordinates(geometry)[0]]


def _boundary_contact(lines, boundary, solid, tree):
    i, j = tree.query(lines, predicate="intersects")
    remote = (i < j) & (j != boundary.next[i]) & (i != boundary.next[j])
    if np.any(remote):
        k = np.flatnonzero(remote)[0]
        return _xy(shapely.intersection(lines[i[k]], lines[j[k]]))
    # GEOS supplies the location for local folds and degenerate rings, too.
    reason = shapely.is_valid_reason(solid)
    if not solid.is_valid and "[" in reason:
        return [float(v) for v in reason.split("[")[-1].rstrip("]").split()[:2]]
    return None


@dataclass(frozen=True)
class _Edges:
    vertices: np.ndarray
    lines: np.ndarray
    tree: STRtree
    next: np.ndarray
    directions: np.ndarray
    lengths: np.ndarray


def _self_gap(edges, boundary, solid, upper):
    if not solid.interiors and solid.equals(solid.convex_hull):
        return None
    vertices, lines, tree, next_idx, directions, lengths = (
        edges.vertices,
        edges.lines,
        edges.tree,
        edges.next,
        edges.directions,
        edges.lengths,
    )
    arclength = np.r_[0, np.cumsum(lengths)]
    per_ring = np.diff(arclength[np.r_[boundary.starts, len(vertices)]])
    x1, y1, x2, y2 = solid.bounds
    upper = min(upper, np.hypot(x2 - x1, y2 - y1))
    radius = min(0.5, upper)
    low = np.minimum(vertices, vertices[next_idx])
    high = np.maximum(vertices, vertices[next_idx])
    while True:
        # Cull same-facing mesh edges before computing exact segment distances.
        bounds = shapely.box(
            low[:, 0] - radius, low[:, 1] - radius, high[:, 0] + radius, high[:, 1] + radius
        )
        i, j = tree.query(bounds)
        opposed = np.sum(directions[i] * directions[j], axis=1) <= -0.5
        valid = (i < j) & (next_idx[i] != j) & (next_idx[j] != i) & opposed
        i, j = i[valid], j[valid]
        gaps = shapely.shortest_line(lines[i], lines[j])
        a, b = shapely.get_coordinates(gaps).reshape(-1, 2, 2).transpose(1, 0, 2)
        delta = b - a
        dist = np.linalg.norm(delta, axis=1)
        across_void = (_cross(directions[i], delta) < -0.2 * dist) & (
            _cross(directions[j], -delta) < -0.2 * dist
        )
        same_ring = boundary.rings[i] == boundary.rings[j]
        arc = (
            arclength[j]
            + np.linalg.norm(b - vertices[j], axis=1)
            - (arclength[i] + np.linalg.norm(a - vertices[i], axis=1))
        )
        ring_arc = np.minimum(arc, per_ring[boundary.rings[i]] - arc)
        eligible = np.flatnonzero(
            (dist <= radius) & across_void & (~same_ring | (ring_arc >= 1.55 * dist))
        )
        for k in eligible[np.argsort(dist[eligible])]:
            mid = (a[k] + b[k]) / 2
            # Test the open gap, excluding numerical contact at the endpoints.
            inset = min(0.01, _SEAT_TOL_MM / dist[k]) * delta[k]
            if shapely.relate_pattern(solid, LineString([a[k] + inset, b[k] - inset]), "F********"):
                return float(dist[k]), mid.tolist()
        if radius == upper:
            return None
        radius = min(2 * radius, upper)


def _pocket_geometry(pocket, fraction, vertices):
    corners = pocket.corners + pocket.offset + fraction * pocket.stroke
    full = Polygon(corners)
    if not full.is_valid or full.area <= _SEAT_TOL_MM**2:
        raise ValueError("A moving pocket's end faces do not define a valid envelope.")
    # Trim the straight end chords inward to cover the measured seat bow.
    # This leaves end contact out of the side-interference calculation.
    trimmed = corners.copy()
    for i, face_nodes in zip((0, 2), pocket.face_nodes, strict=True):
        a, b = corners[i], corners[i + 1]
        axis = (b - a) / np.linalg.norm(b - a)
        distance = _cross(axis, vertices[face_nodes] - a)
        inset = np.max(distance, initial=0) + _SEAT_TOL_MM
        pair = np.array([i, i + 1])
        side = corners[(i + 3) % 4] - a, corners[(i + 2) % 4] - b
        thickness = _cross(axis, np.array(side))
        if np.any(thickness <= inset):
            raise ValueError("A moving pocket has no resolved space between its end faces.")
        trimmed[pair] += (inset / thickness)[:, None] * side
    inner = Polygon(trimmed)
    if not inner.is_valid or not inner.exterior.is_ccw or not full.covers(inner.centroid):
        raise ValueError("A moving pocket has no resolved space between its end faces.")
    return inner, corners


def _side_gap(edges, corners, limit):
    best = None
    for i, j in ((1, 2), (3, 0)):
        length = np.linalg.norm(corners[j] - corners[i])
        unit = (corners[j] - corners[i]) / length
        # Stay just inside the ends so a tie between parallel faces can
        # yield a side clearance even when their projections share an end.
        inset = min(2 * _SEAT_TOL_MM, 0.1 * length) * unit
        side = LineString([corners[i] + inset, corners[j] - inset])
        near = (
            edges.tree.query(side, predicate="dwithin", distance=limit)
            if np.isfinite(limit)
            else np.arange(len(edges.lines))
        )
        nearest = shapely.shortest_line(edges.lines[near], side)
        a, b = shapely.get_coordinates(nearest).reshape(-1, 2, 2).transpose(1, 0, 2)
        delta = b - a
        dist = np.linalg.norm(delta, axis=1)
        at = (b - corners[i]) @ unit
        # Pocket end junctions have zero distance by construction. Require
        # an opposed side clearance within the length of the actuator.
        valid = np.flatnonzero(
            (dist > 0)
            & (dist < limit)
            & (at > _SEAT_TOL_MM)
            & (at < length - _SEAT_TOL_MM)
            & (_cross(unit, -delta) < -0.2 * dist)
            & (_cross(edges.directions[near], delta) < -0.2 * dist)
        )
        if len(valid):
            k = valid[np.argmin(dist[valid])]
            limit = float(dist[k])
            best = limit, ((a[k] + b[k]) / 2).tolist()
    return best


def _check(polygon, points, connectivity, displacement, zones, pockets, offset, samples):
    points = np.asarray(points, dtype=float)
    conn = np.asarray(connectivity)
    stroke = np.asarray(displacement, dtype=float)
    offset = np.zeros_like(stroke) if offset is None else np.asarray(offset, dtype=float)
    if (
        points.ndim != 2
        or points.shape[1] != 2
        or len(points) < 6
        or points.shape != stroke.shape
        or points.shape != offset.shape
        or conn.ndim != 2
        or conn.shape[1] != 6
        or not len(conn)
        or conn.dtype.kind not in "iu"
        or conn.min() < 0
        or conn.max() >= len(points)
        or not all(np.isfinite(a).all() for a in (points, stroke, offset))
    ):
        raise ValueError("A complete finite T6 plate motion solution is required.")
    if any(
        not isinstance(p, Polygon) or p.is_empty or not p.is_valid
        for p in (polygon, *zones, *pockets)
    ):
        raise ValueError("Motion clearance requires valid plate and obstacle polygons.")
    boundary, tri_edges = _boundary(polygon, points, conn, stroke, offset)
    carried = [
        _prepare_pocket(p, polygon, boundary, tri_edges, points, stroke, offset) for p in pockets
    ]
    best = None
    collision = None
    collision_fractions = []
    uncertainty = None
    for step in range(-_INTERVALS_PER_DIRECTION, _INTERVALS_PER_DIRECTION + 1):
        fraction = step / _INTERVALS_PER_DIRECTION
        samples.append(fraction)
        vertices = boundary.rest + boundary.offset + fraction * boundary.stroke
        solid = boundary.polygon(vertices)
        lines = shapely.linestrings(np.stack((vertices, vertices[boundary.next]), axis=1))
        tree = STRtree(lines)
        lengths = shapely.length(lines)
        contact = _boundary_contact(lines, boundary, solid, tree)
        if contact is not None or not solid.is_valid or np.any(lengths == 0):
            collision = collision or (0.0, contact, "self", None, fraction)
            collision_fractions.append(fraction)
            continue
        pocket_sides = []
        envelopes = []
        for kind, obstacles in (("keepout", zones), ("pocket", pockets)):
            for index, obstacle in enumerate(obstacles):
                pocket = carried[index] if kind == "pocket" else None
                if pocket is not None:
                    try:
                        obstacle, corners = _pocket_geometry(pocket, fraction, vertices)
                    except ValueError as exc:
                        uncertainty = uncertainty or str(exc)
                        continue
                    pocket_sides.append((index, corners))
                if kind == "pocket":
                    # The plate can clear a keep-out while a tilting stack enters it.
                    # Include the seated ends for stack/obstacle distances.
                    envelope = Polygon(corners) if pocket is not None else obstacle
                    for target, targets in (("stack-zone", zones), ("stacks", envelopes)):
                        for other in targets:
                            if envelope.intersects(other):
                                xy = _xy(envelope.intersection(other).representative_point())
                                collision = collision or (0.0, xy, target, index, fraction)
                                if not collision_fractions or collision_fractions[-1] != fraction:
                                    collision_fractions.append(fraction)
                            elif collision is None:
                                line = shapely.shortest_line(envelope, other)
                                if best is None or line.length < best[0]:
                                    xy = _xy(line.interpolate(0.5, normalized=True))
                                    best = line.length, xy, target, index, fraction
                    envelopes.append(envelope)
                if solid.intersects(obstacle):
                    xy = _xy(solid.intersection(obstacle).representative_point())
                    collision = collision or (0.0, xy, kind, index, fraction)
                    if not collision_fractions or collision_fractions[-1] != fraction:
                        collision_fractions.append(fraction)
                elif pocket is None and collision is None:
                    shortest = shapely.shortest_line(solid, obstacle)
                    gap = shortest.length
                    if best is None or gap < best[0]:
                        xy = _xy(shortest.interpolate(0.5, normalized=True))
                        best = gap, xy, kind, index, fraction
        if collision is not None:
            continue
        directions = (vertices[boundary.next] - vertices) / lengths[:, None]
        edges = _Edges(vertices, lines, tree, boundary.next, directions, lengths)
        gap = _self_gap(edges, boundary, solid, best[0] if best else np.inf)
        if gap is not None and (best is None or gap[0] < best[0]):
            best = (*gap, "self", None, fraction)
        for index, corners in pocket_sides:
            gap = _side_gap(edges, corners, best[0] if best else np.inf)
            if gap is not None:
                best = (*gap, "pocket", index, fraction)
    if uncertainty and collision is None:
        return _report("unresolved", uncertainty, samples)
    limiting = collision or best
    if limiting is None:
        return _report("clear", "No opposing faces or obstacle contacts at samples.", samples)
    gap, xy, kind, index, fraction = limiting
    if collision:
        reason = {
            "self": "The deformed plate boundary crosses or collapses.",
            "keepout": "Plate material reaches a reserved keep-out.",
            "pocket": "Plate material reaches an actuator pocket away from its intended seats.",
            "stack-zone": "An actuator reaches a reserved keep-out.",
            "stacks": "The actuator envelopes intersect.",
        }[kind]
        report = _report("collision", reason, samples, gap, fraction, xy, kind, index)
        return {**report, "collision_fractions": collision_fractions}
    if gap <= 2 * boundary.chord_error:
        return _report(
            "unresolved",
            "The sampled gap is within the boundary approximation error.",
            samples,
            gap,
            fraction,
            xy,
            kind,
            index,
        )
    return _report(
        "clear", "No collision at sampled fractions.", samples, gap, fraction, xy, kind, index
    )


def motion_report(
    polygon, points, connectivity, displacement, zones=(), pockets=(), *, offset=None
):
    """Check both command directions using actual stroke-scale and optional offset fields.

    Geometry, positions and displacements use the solver's local mm coordinates.
    Fractions are signed, with zero at the declared zero command.
    """
    samples = []
    try:
        return _check(polygon, points, connectivity, displacement, zones, pockets, offset, samples)
    except (ValueError, TypeError, GEOSException) as exc:
        return _report("unresolved", str(exc), samples)
