"""Pure-Python triangle mesher for the browser build (gmsh is native and absent there).

Conforming Delaunay refinement, after Ruppert (1995) and Shewchuk's Triangle:

1. split every outline segment to the local target size;
2. seed the interior with hexagonal lattices whose spacing follows the size field;
3. triangulate with ``scipy.spatial.Delaunay`` and split each outline segment
   that is not a triangulation edge until all are, so the mesh conforms to the
   outline;
4. insert the circumcentres of triangles that are too large for the local size or
   have a circumradius to shortest-edge ratio above sqrt(2) (minimum angle about
   20.7 degrees). A circumcentre inside a segment's diametral circle splits that
   segment instead. As in gmsh (``Mesh.MeshSizeMin``), refinement for quality
   stops at a size floor, so re-entrant corners get no smaller elements than gmsh
   gives them.

Triangles whose centroid lies in the polygon form the mesh. The outputs match the
gmsh functions they replace: ``points[N, 2]`` and 0-based counter-clockwise
``triangles[M, 3]``, or ``[M, 6]`` with mid-edge nodes of edges (0-1), (1-2),
(2-0) for quadratic elements.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import shapely
from scipy.spatial import Delaunay, cKDTree
from shapely.geometry import Polygon

SizeFn = Callable[[np.ndarray], np.ndarray]

_RATIO = math.sqrt(2.0)  # circumradius / shortest edge; the classic termination bound
_LONGEST = 1.35  # a triangle edge may reach this multiple of the local size
_MAX_PASSES = 80
# Seed points keep this multiple of the local size from the outline and from each
# other (an equilateral row sits 0.87 of the spacing in); refinement fills gaps.
_SEED_GAP = 0.75


def _densify(ring: np.ndarray, size: SizeFn) -> np.ndarray:
    """Split each straight segment of a closed ring so pieces follow the local size."""
    out = []
    n = len(ring)
    for k in range(n):
        a, b = ring[k], ring[(k + 1) % n]
        length = float(np.hypot(*(b - a)))
        if length < 1e-12:
            continue
        out.append(a)
        coarse = size(a + (b - a) * np.linspace(0.0, 1.0, 17)[:, None])
        samples = int(min(4001, max(3, math.ceil(4 * length / coarse.min()) + 1)))
        ts = np.linspace(0.0, 1.0, samples)
        h = size(a + (b - a) * ts[:, None])
        inv = 1.0 / h
        cum = np.concatenate([[0.0], np.cumsum(0.5 * (inv[1:] + inv[:-1]) * np.diff(ts) * length)])
        pieces = max(1, int(math.ceil(cum[-1] - 1e-9)))
        for t in np.interp(np.linspace(0.0, cum[-1], pieces + 1)[1:-1], cum, ts):
            out.append(a + (b - a) * t)
    return np.array(out, dtype=float)


def _hex_lattice(bounds, spacing: float) -> np.ndarray:
    minx, miny, maxx, maxy = bounds
    dy = spacing * math.sqrt(3.0) / 2.0
    ys = np.arange(miny + dy / 2, maxy, dy)
    xs = np.arange(minx + spacing / 2, maxx, spacing)
    if not len(xs) or not len(ys):
        return np.empty((0, 2))
    X, Y = np.meshgrid(xs, ys)
    X = X + (np.arange(len(ys))[:, None] % 2) * spacing / 2
    return np.column_stack([X.ravel(), Y.ravel()])


def _seed(polygon: Polygon, size: SizeFn, h_min: float, h_max: float) -> np.ndarray:
    """Interior points: one lattice per size level, each kept where it matches the field."""
    boundary = polygon.boundary
    pts = []
    spacing = h_max
    while True:
        lattice = _hex_lattice(polygon.bounds, spacing)
        if len(lattice):
            lattice = lattice[shapely.contains_xy(polygon, lattice[:, 0], lattice[:, 1])]
        if len(lattice):
            h = size(lattice)
            finest = spacing / 2 < h_min * 0.999
            keep = (h >= spacing * 0.999) | finest
            keep &= h < spacing * 2.0 * 0.999 if spacing < h_max * 0.999 else True
            lattice = lattice[keep]
            if len(lattice):
                d = shapely.distance(boundary, shapely.points(lattice))
                pts.append(lattice[d >= _SEED_GAP * spacing])
        if spacing / 2 < h_min * 0.999:
            break
        spacing /= 2
    if not pts:
        return np.empty((0, 2))
    seed = np.concatenate(pts)
    return _thin(seed, _SEED_GAP * size(seed))


def _thin(points: np.ndarray, radius: np.ndarray, order=None) -> np.ndarray:
    """Greedy: keep a point unless an already kept point lies within its radius."""
    if len(points) < 2:
        return points
    order = np.argsort(-radius) if order is None else order
    tree = cKDTree(points)
    neighbours = tree.query_ball_point(points, radius)
    taken = np.zeros(len(points), dtype=bool)
    blocked = np.zeros(len(points), dtype=bool)
    for i in order:
        if blocked[i]:
            continue
        taken[i] = True
        blocked[neighbours[i]] = True
    return points[taken]


class _Mesh:
    def __init__(self, polygon: Polygon, size: SizeFn, boundary_size: SizeFn,
                 h_min: float, h_max: float, floor: float, longest_cap: float = math.inf):
        self.polygon = polygon
        self.size = size
        # No edge longer than this anywhere (a graded mesh's bulk size, gmsh's MeshSizeMax).
        self.longest_cap = longest_cap
        # gmsh's Mesh.MeshSizeMin: refinement for quality never goes below it.
        self.floor = floor
        rings = [np.asarray(polygon.exterior.coords)[:-1]]
        rings += [np.asarray(r.coords)[:-1] for r in polygon.interiors]
        pts, segs = [], []
        offset = 0
        for ring in rings:
            dense = _densify(np.asarray(ring, dtype=float), boundary_size)
            m = len(dense)
            pts.append(dense)
            idx = offset + np.arange(m)
            segs.append(np.column_stack([idx, np.roll(idx, -1)]))
            offset += m
        points = np.concatenate(pts)
        segments = np.concatenate(segs)
        # Merge coincident outline points (an outline that touches itself).
        key = np.round(points / max(1e-9, 1e-7 * h_min)).astype(np.int64)
        _, first, inverse = np.unique(key, axis=0, return_index=True, return_inverse=True)
        points = points[first]
        segments = inverse.reshape(-1)[segments]
        segments = segments[segments[:, 0] != segments[:, 1]]
        segments = np.unique(np.sort(segments, axis=1), axis=0)
        seed = _seed(polygon, size, h_min, h_max)
        self.n_boundary = len(points)
        self.points = np.concatenate([points, seed]) if len(seed) else points
        self.segments = segments

    # -- outline ---------------------------------------------------------------
    def _segment_circles(self):
        a = self.points[self.segments[:, 0]]
        b = self.points[self.segments[:, 1]]
        mid = 0.5 * (a + b)
        radius = 0.5 * np.hypot(*(b - a).T)
        return mid, radius

    def _missing_segments(self, simplices: np.ndarray) -> np.ndarray:
        """Outline segments that are not edges of the Delaunay triangulation."""
        n = len(self.points)
        edges = np.concatenate([simplices[:, [0, 1]], simplices[:, [1, 2]], simplices[:, [2, 0]]])
        edges = np.sort(edges, axis=1).astype(np.int64)
        segs = np.sort(self.segments, axis=1).astype(np.int64)
        return np.flatnonzero(~np.isin(segs[:, 0] * n + segs[:, 1], edges[:, 0] * n + edges[:, 1]))

    def _segments_hit_by(self, candidates: np.ndarray) -> list[np.ndarray]:
        mid, radius = self._segment_circles()
        tree = cKDTree(mid)
        near = tree.query_ball_point(candidates, float(radius.max()) if len(radius) else 0.0)
        hits = []
        for c, idx in zip(candidates, near, strict=True):
            idx = np.asarray(idx, dtype=np.int64)
            if len(idx):
                idx = idx[np.hypot(*(mid[idx] - c).T) < radius[idx] * (1 - 1e-9)]
            hits.append(idx)
        return hits

    def _split(self, segment_ids: np.ndarray, shortest: float) -> None:
        """Split segments at their midpoints, when each half is at least ``shortest`` long."""
        segment_ids = np.unique(segment_ids)
        a = self.points[self.segments[segment_ids, 0]]
        b = self.points[self.segments[segment_ids, 1]]
        length = np.hypot(*(b - a).T)
        segment_ids = segment_ids[length >= 2 * shortest]
        if not len(segment_ids):
            return
        mid = 0.5 * (self.points[self.segments[segment_ids, 0]]
                     + self.points[self.segments[segment_ids, 1]])
        new = len(self.points) + np.arange(len(segment_ids))
        self.points = np.concatenate([self.points, mid])
        old = self.segments[segment_ids].copy()
        self.segments[segment_ids, 1] = new
        self.segments = np.concatenate([self.segments, np.column_stack([new, old[:, 1]])])

    # -- triangles ---------------------------------------------------------------
    def _inside(self, tri: np.ndarray) -> np.ndarray:
        """Counter-clockwise triangles whose centroid lies in the polygon."""
        p = self.points[tri]
        area = 0.5 * ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                      - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        centroid = p.mean(axis=1)
        inside = shapely.contains_xy(self.polygon, centroid[:, 0], centroid[:, 1])
        tri = tri[inside & (np.abs(area) > 1e-14)]
        flip = area[inside & (np.abs(area) > 1e-14)] < 0
        tri[flip] = tri[flip][:, [0, 2, 1]]
        return tri

    def _bad(self, tri: np.ndarray):
        p = self.points[tri]
        e = np.stack([np.hypot(*(p[:, (i + 1) % 3] - p[:, i]).T) for i in range(3)], axis=1)
        area = 0.5 * np.abs((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                            - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        radius = e.prod(axis=1) / (4 * np.maximum(area, 1e-300))
        shortest, longest = e.min(axis=1), e.max(axis=1)
        h = self.size(p.mean(axis=1))
        too_big = longest > np.minimum(_LONGEST * h, self.longest_cap)
        poor = (radius / shortest > _RATIO) & (shortest > self.floor)
        bad = too_big | poor
        # Circumcentres.
        ax, ay = p[:, 0, 0], p[:, 0, 1]
        bx, by = p[:, 1, 0] - ax, p[:, 1, 1] - ay
        cx, cy = p[:, 2, 0] - ax, p[:, 2, 1] - ay
        d = 2 * (bx * cy - by * cx)
        d = np.where(np.abs(d) < 1e-300, 1e-300, d)
        ux = (cy * (bx * bx + by * by) - by * (cx * cx + cy * cy)) / d
        uy = (bx * (cx * cx + cy * cy) - cx * (bx * bx + by * by)) / d
        centre = np.column_stack([ax + ux, ay + uy])
        return bad, centre, radius, longest / h

    def refine(self) -> np.ndarray:
        for _ in range(_MAX_PASSES):
            simplices = Delaunay(self.points).simplices
            missing = self._missing_segments(simplices)
            if len(missing):
                # Conformity comes first and may split below the size floor.
                before = len(self.points)
                self._split(missing, shortest=1e-3 * self.floor)
                if len(self.points) > before:
                    continue
            tri = self._inside(simplices)
            bad, centre, radius, excess = self._bad(tri)
            if not bad.any():
                return tri
            idx = np.flatnonzero(bad)
            centre, radius, excess = centre[idx], radius[idx], excess[idx]
            inside = shapely.contains_xy(self.polygon, centre[:, 0], centre[:, 1])
            hits = self._segments_hit_by(centre)
            # A circumcentre that encroaches an outline segment splits the segment
            # instead (Ruppert), unless the halves would fall below the size floor.
            split = [h for h in hits if len(h)]
            free = np.array([len(h) == 0 for h in hits]) & inside
            before = len(self.points)
            if split:
                self._split(np.concatenate(split), shortest=self.floor)
            if free.any():
                cand, r = centre[free], radius[free]
                # One batch: keep new points apart from each other, never below the floor.
                cand = _thin(cand, np.maximum(0.5 * r, self.floor),
                             order=np.argsort(-excess[free]))
                if len(cand):
                    dist, _ = cKDTree(self.points).query(cand)
                    cand = cand[dist > 0.75 * self.floor]
                    self.points = np.concatenate([self.points, cand])
            if len(self.points) == before:
                return tri
        return self._inside(Delaunay(self.points).simplices)


def _finish(points: np.ndarray, tri: np.ndarray, order: int = 1):
    used, inverse = np.unique(tri, return_inverse=True)
    pts = points[used]
    conn = inverse.reshape(tri.shape).astype(np.int64)
    if order == 1:
        return pts, conn
    edges = np.concatenate([conn[:, [0, 1]], conn[:, [1, 2]], conn[:, [2, 0]]])
    unique, edge_id = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True)
    mid = 0.5 * (pts[unique[:, 0]] + pts[unique[:, 1]])
    edge_id = edge_id.reshape(3, -1).T + len(pts)
    return np.concatenate([pts, mid]), np.concatenate([conn, edge_id], axis=1)


def mesh_polygon(polygon: Polygon, target_size: float) -> tuple[np.ndarray, np.ndarray]:
    """Drop-in for ``analysis._mesh_polygon_with_gmsh``: a uniform target edge length."""
    h = float(target_size)

    def size(xy):
        return np.full(len(xy), h)

    mesh = _Mesh(polygon, size, size, h, h, floor=0.5 * h)  # gmsh: MeshSizeMin = size / 2
    tri = mesh.refine()
    return _finish(mesh.points, tri)


def graded_mesh_once(polygon, spec, anchor_xy=(), split_boundary=True):
    """Drop-in for ``realized_mesh._graded_mesh_once``: the same thickness-graded size map.

    ``split_boundary`` is accepted for the same signature; the outline is always
    split to the local size here because conformity needs it.
    """
    from scipy import ndimage as ndi

    from flexure_designer_gen3.builder import realized_fea as rf
    from flexure_designer_gen3.builder import realized_mesh as rm

    minx, miny, p, S = rm._size_map(polygon, spec, anchor_xy)
    nx, ny = S.shape
    bulk = float(spec.bulk_size_mm)
    S_masked = np.where(bulk <= S, np.inf, S)
    S_in = ndi.minimum_filter(S_masked, size=3, mode="nearest")

    def lookup(raster, fallback):
        def size(xy):
            i = ((xy[:, 0] - minx) / p).astype(np.int64)
            j = ((xy[:, 1] - miny) / p).astype(np.int64)
            ok = (i >= 0) & (j >= 0) & (i < nx) & (j < ny)
            out = np.full(len(xy), fallback)
            vals = raster[i[ok], j[ok]]
            out[ok] = np.where(np.isfinite(vals), vals, fallback)
            return out

        return size

    h_min = float(spec.min_size_mm)
    mesh = _Mesh(polygon, lookup(S, bulk), lookup(S_in, bulk), h_min, bulk, floor=h_min,
                 longest_cap=bulk)
    tri = mesh.refine()
    if len(tri) == 0:
        raise RuntimeError(rf.REASON_GEOMETRY_FAILED)
    return _finish(mesh.points, tri, int(spec.element_order))
