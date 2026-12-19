"""Mesh-converged mode of the realized-geometry FEA (``verify_realized(flexure_mesh=...)``): the DEFAULT
since 2026-11-11; ``flexure_mesh=False`` selects the legacy CST / global-mesh path.

Why this exists (``docs/experiments/2026-11-10-realized-fea-mesh-convergence.md``): the legacy
realized solve uses linear constant-strain triangles (CST) on ONE global mesh size (0.30 mm). Flexures
are 0.4-0.5 mm thick, so they get 1-2 elements across and CST locks in bending (a 0.4 mm cantilever
reads 31 % too stiff at 2 elements across, 8 % at 4). Multi-hinge mechanisms (reducers, cascades)
inherit that error on every hinge, so their ratio is mesh-dependent (compact 100:1 reducer:
1769 / 440 / 355 / 267 at 0.45 / 0.30 / 0.20 / 0.15 mm). Single-hinge levers are insensitive.

What this module changes relative to the legacy path:

* **Quadratic (6-node, T6) triangles** by default. They do not lock: the same 0.4 mm cantilever is
  within 0.5 % at ONE element across.
* **Thickness-graded mesh**: the element size follows the local material thickness
  (``size = local_thickness / elements_across``, capped at ``bulk_size_mm``), so thin flexures get a
  fixed number of elements across and the bulk stays coarse. Local thickness is the maximal-inscribed-
  disc (opening) transform of the plate, rasterised. Cost: a ~13 k-node mesh instead of 40-480 k.
* **Mesh-independent load**: the unit input force is a uniform body force over (input host body
  intersect the input disc), by element area. The legacy path spreads the force EQUALLY PER NODE over every
  node in the disc, including nodes of other bodies; on a graded/refined mesh the share landing on
  the host body changed from 62 % to 90 % (the arm's stiffness moved 2x). Ratios are unaffected by the
  share (linear), stiffness is not.
* **Mesh-robust readout**: signed rigid-body fit of the host body's nodes within a FIXED window
  (``readout_radius_mm``) of the anchor, evaluated at the anchor point. The legacy readout region-
  grows a node set under a 2 % residual rule; the accepted node set changes discretely with the mesh
  and moved the reducer ratio by 10 % between two graded meshes while the displacement field itself
  was converged to 1 %.

The boundary-condition geometry (mount discs clamped, 1.5 mm radius) is deliberately the SAME as the
legacy path, so a converged value here is the converged value of the same boundary-value problem.
"""
from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import shapely
from shapely.geometry import Point as ShapelyPoint

from flexure_designer.analysis import compute_cross_coupling_ratio
from flexure_designer_gen3.builder import realized_fea as rf

# ---------------------------------------------------------------------------
# Spec
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlexureMeshSpec:
    """Parameters of the opt-in converged mesh. ``elements_across`` is THE refinement level.

    ``elements_across``  target element count across the local material thickness (default 8: all four
                         validation cases within ~2 % of their converged value, 2-4 s per solve).
    ``element_order``    2 = quadratic T6 (default; does not lock), 1 = linear CST (needs ~4x more
                         ``elements_across`` for the same accuracy).
    ``bulk_size_mm``     element size cap in thick material (default 1.0).
    ``min_size_mm``      floor of the element size (default 0.02).
    ``anchor_size_mm``   size cap inside each anchor's boundary-patch disc (+0.5 mm), so the clamp /
                         load / readout regions are resolved (default 0.5).
    ``readout_radius_mm`` window of the anchor rigid-body fit (default 1.0).
    """

    elements_across: float = 8.0
    element_order: int = 2
    bulk_size_mm: float = 1.0
    min_size_mm: float = 0.02
    anchor_size_mm: float = 0.5
    readout_radius_mm: float = 1.0

    def __post_init__(self) -> None:
        if not self.elements_across >= 1.0:
            raise ValueError(f"elements_across must be >= 1, got {self.elements_across!r}")
        if self.element_order not in (1, 2):
            raise ValueError(f"element_order must be 1 or 2, got {self.element_order!r}")
        if not (self.min_size_mm > 0 and self.bulk_size_mm >= self.min_size_mm):
            raise ValueError("need 0 < min_size_mm <= bulk_size_mm")

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def resolve_flexure_mesh(arg) -> FlexureMeshSpec | None:
    """Normalise the ``flexure_mesh`` argument: None/False -> None (= the legacy path; ``verify_realized`` maps None to the default spec itself), True -> defaults,
    a number -> ``elements_across``, a dict -> keyword fields, a FlexureMeshSpec -> itself."""
    if arg is None or arg is False:
        return None
    if arg is True:
        return FlexureMeshSpec()
    if isinstance(arg, FlexureMeshSpec):
        return arg
    if isinstance(arg, (int, float)):
        return FlexureMeshSpec(elements_across=float(arg))
    if isinstance(arg, dict):
        return FlexureMeshSpec(**arg)
    raise TypeError(f"flexure_mesh must be None/bool/number/dict/FlexureMeshSpec, got {type(arg).__name__}")


# ---------------------------------------------------------------------------
# Thickness-graded mesher
# ---------------------------------------------------------------------------

_MAX_PIXELS_ALONG = 1500
_MIN_PIXEL_MM = 0.03
_LEVEL_GROWTH = 1.3


def _size_map(polygon, spec: FlexureMeshSpec, anchor_xy):
    """Raster of the target element size. Local half-thickness H(x) = largest r such that x lies in
    the morphological opening of the solid by a disc of radius r (distance transforms); size =
    clip(2H / elements_across, min, bulk); then capped near the anchors."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    minx, miny, maxx, maxy = polygon.bounds
    pad = 0.2
    minx, miny, maxx, maxy = minx - pad, miny - pad, maxx + pad, maxy + pad
    p = max(_MIN_PIXEL_MM, max(maxx - minx, maxy - miny) / _MAX_PIXELS_ALONG)
    nx = int(np.ceil((maxx - minx) / p))
    ny = int(np.ceil((maxy - miny) / p))
    xs = minx + (np.arange(nx) + 0.5) * p
    ys = miny + (np.arange(ny) + 0.5) * p
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    mask = shapely.contains_xy(polygon, X.ravel(), Y.ravel()).reshape(nx, ny)
    d = ndi.distance_transform_edt(mask) * p            # distance to the nearest outside pixel
    n_across = float(spec.elements_across)
    rmax = 0.5 * spec.bulk_size_mm * n_across           # half-thickness at which size saturates
    r = max(spec.min_size_mm * n_across / 2.0, p)
    H = np.full((nx, ny), r * 0.5)
    dmax = float(d.max()) if d.size else 0.0
    while True:
        if r > dmax:
            break
        eroded = d >= r
        dist_to_eroded = ndi.distance_transform_edt(~eroded) * p
        H = np.where((dist_to_eroded <= r) & mask, np.maximum(H, r), H)
        if r >= rmax:
            break
        r = min(r * _LEVEL_GROWTH, rmax)
    S = np.clip(2.0 * H / n_across, spec.min_size_mm, spec.bulk_size_mm)
    S = np.where(mask, S, spec.bulk_size_mm)
    for ax, ay in anchor_xy:
        near = np.hypot(X - ax, Y - ay) <= rf._PATCH_RADIUS_MM + 0.5
        S = np.where(near, np.minimum(S, spec.anchor_size_mm), S)
    return minx, miny, p, S


def _densify_ring(coords, S_in, minx, miny, p, bulk):
    """Split every straight segment of a closed ring (``coords[0] == coords[-1]``) into pieces whose length
    follows the local target size (``n(s) = integral ds / size``, so the grading is kept). gmsh meshes a long
    straight boundary edge as ONE 1D element unless something forces it to sample the size callback along it
    (2026-11-11: 6 of 8 blades of the run-11 S6 design got one element across); with the outline split to the
    target size the callback is honoured on every boundary curve. ``S_in`` is the size raster with outside
    pixels set to +inf and a 3x3 minimum filter applied, so a boundary sample (which can fall on an outside
    pixel) reads the nearest inside size."""
    nx, ny = S_in.shape
    out = [coords[0]]
    for (x0, y0), (x1, y1) in zip(coords[:-1], coords[1:]):
        L = float(np.hypot(x1 - x0, y1 - y0))
        if L < 1e-12:
            continue
        m = max(2, int(np.ceil(L / (0.5 * p))) + 1)
        ts = np.linspace(0.0, 1.0, m)
        i = np.clip(((x0 + (x1 - x0) * ts - minx) / p).astype(int), 0, nx - 1)
        j = np.clip(((y0 + (y1 - y0) * ts - miny) / p).astype(int), 0, ny - 1)
        sz = np.where(np.isfinite(S_in[i, j]), S_in[i, j], bulk)
        inv = 1.0 / sz
        cum = np.concatenate([[0.0], np.cumsum(0.5 * (inv[1:] + inv[:-1]) * np.diff(ts) * L)])
        n_pieces = max(1, int(np.ceil(cum[-1] - 1e-9)))
        targets = np.linspace(0.0, cum[-1], n_pieces + 1)[1:-1]
        for t in np.interp(targets, cum, ts):
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
        out.append((x1, y1))
    return out


_MESH_NOTES: dict = {"boundary_split": True}


def graded_mesh(polygon, spec: FlexureMeshSpec, anchor_xy=()):
    """``_graded_mesh_once`` with the outline split to the target size; when gmsh cannot mesh that (the slot-plate
    outline can touch itself, e.g. a slot ending flush on another edge: the Scott-Russell straddle plate has two such
    pinch points, and with the outline split fine gmsh reports "intersections in the 1D mesh" at most levels), fall back
    to the unsplit outline (the pre-2026-11-11-fix behaviour, which gmsh meshes at some levels). ``_MESH_NOTES``
    records which one was used; the converged mode's fail-closed element count then judges the result either way."""
    try:
        out = _graded_mesh_once(polygon, spec, anchor_xy, split_boundary=True)
        _MESH_NOTES["boundary_split"] = True
        return out
    except Exception as exc:  # noqa: BLE001  (gmsh raises plain Exceptions for some topology failures)
        if str(exc) == rf.REASON_GMSH_UNAVAILABLE:
            raise
    out = _graded_mesh_once(polygon, spec, anchor_xy, split_boundary=False)
    _MESH_NOTES["boundary_split"] = False
    return out


def _graded_mesh_once(polygon, spec: FlexureMeshSpec, anchor_xy=(), split_boundary=True):
    """Mesh ``polygon`` with the thickness-graded size field.

    Returns ``(points[N,2], conn[M,3 or 6])``; for ``element_order == 2`` the first three columns are
    the corner nodes and columns 3..5 the mid-edge nodes of edges (0-1), (1-2), (2-0) (gmsh order).
    Mid-edge nodes are on the straight edge (the boundary is a polygon). The meshed domain equals the
    polygon exactly (verified by area in the tests/log). Raises RuntimeError(REASON_GMSH_UNAVAILABLE)
    when gmsh cannot be imported.
    """
    try:
        import gmsh  # noqa: PLC0415
    except ImportError as exc:
        raise RuntimeError(rf.REASON_GMSH_UNAVAILABLE) from exc

    minx, miny, p, S = _size_map(polygon, spec, anchor_xy)
    nx, ny = S.shape
    bulk = float(spec.bulk_size_mm)

    def _size_at(dim, tag, x, y, z, lc):
        i = int((x - minx) / p)
        j = int((y - miny) / p)
        if i < 0 or j < 0 or i >= nx or j >= ny:
            return bulk
        return float(S[i, j])

    from scipy import ndimage as ndi  # noqa: PLC0415
    # outside pixels carry the bulk size, so the inside-only minimum is taken on the raster with them masked
    mask_out = S >= bulk
    S_masked = np.where(mask_out, np.inf, S)
    S_in = ndi.minimum_filter(S_masked, size=3, mode="nearest")

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        # The size callback is the ONLY size source (no point / boundary-extension / curvature sizes).
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber("Mesh.MeshSizeMin", float(spec.min_size_mm))
        gmsh.option.setNumber("Mesh.MeshSizeMax", bulk)
        # Delaunay (5), not the default Frontal-Delaunay (6): with the outline split to the target size, 6 left some
        # strips (cascade 10x10 at 16 across: two 0.4 mm blades) as one row of sliver triangles bridging the two
        # boundary rows with no interior nodes; 5 refines them (measured, 2026-11-11 log).
        gmsh.option.setNumber("Mesh.Algorithm", 5)
        if spec.element_order == 2:
            gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
        model = gmsh.model
        model.add("flexure_graded")

        def add_loop(coords):
            pts = (_densify_ring(list(coords), S_in, minx, miny, p, bulk) if split_boundary else list(coords))[:-1]
            tags = [model.geo.addPoint(x, y, 0.0, bulk) for x, y in pts]
            m = len(tags)
            lines = [model.geo.addLine(tags[i], tags[(i + 1) % m]) for i in range(m)]
            if split_boundary:
                for ln in lines:                     # one 1D element per (already size-split) outline segment
                    model.geo.mesh.setTransfiniteCurve(ln, 2)
            return model.geo.addCurveLoop(lines)

        outer = add_loop(list(polygon.exterior.coords))
        inner = [add_loop(list(ring.coords)) for ring in polygon.interiors]
        model.geo.addPlaneSurface([outer, *inner])
        model.geo.synchronize()
        model.mesh.setSizeCallback(_size_at)
        model.mesh.generate(2)
        if spec.element_order == 2:
            model.mesh.setOrder(2)
        tags, coords, _ = model.mesh.getNodes()
        pts = np.array(coords).reshape(-1, 3)[:, :2]
        tag_to_idx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        tag_to_idx[np.asarray(tags, dtype=np.int64)] = np.arange(len(tags))
        etypes, _etags, enodes = model.mesh.getElements(2)
        want, k = (2, 3) if spec.element_order == 1 else (9, 6)
        conn = None
        for et, nn in zip(etypes, enodes):
            if et == want:
                conn = tag_to_idx[np.asarray(nn, dtype=np.int64)].reshape(-1, k)
    finally:
        gmsh.finalize()
    if conn is None or len(conn) == 0:
        raise RuntimeError(rf.REASON_GEOMETRY_FAILED)
    return pts, conn



# ---------------------------------------------------------------------------
# Mesh diagnostic: achieved elements across each flexure (counted from the mesh, not the size map)
# ---------------------------------------------------------------------------

_SECTION_FRACTIONS = (0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85)


def flexure_elements_across(points, conn, comp, polygon):
    """Per flexure (blade / lever hinge / notch-hinge strip) the achieved number of elements across its
    thickness, measured on the delivered mesh: nominal thickness / mean corner-edge length of the triangles
    that a straight cross-section line crosses (the same unit as the size map, ``size = thickness / n``; T6
    mid-edge nodes are ignored). Sections are taken at several fractions along the compliant
    length; a section is used only if the plate polygon is as thick there as the flexure's nominal thickness
    (within 15 %), which skips stretches buried in an ear or a corner. The per-flexure value is the MEDIAN over
    the used sections. Returns a list of ``{instance_id, kind, thickness_mm, elements_across, n_sections}``
    (``elements_across`` is None when no section qualified; ``triangles_crossed`` is the raw median count of
    triangles the section line crosses, about 1 to 2 per element row)."""
    from matplotlib.tri import Triangulation  # noqa: PLC0415
    from shapely.geometry import LineString  # noqa: PLC0415
    from flexure_designer_gen3.builder.fabrication import _root_features  # noqa: PLC0415

    tri = Triangulation(points[:, 0], points[:, 1], np.asarray(conn)[:, :3])
    finder = tri.get_trifinder()
    out = []
    for f in _root_features(comp):
        t = float(f["thickness_mm"])
        if f["kind"] == "notch_hinge":
            a, b = f["ends"][0][3], f["ends"][1][3]
        else:
            a, b = f["ends"][0][0], f["ends"][0][1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = float(np.hypot(dx, dy))
        if n < 1e-9:
            continue
        ux, uy = dx / n, dy / n
        nx_, ny_ = -uy, ux
        counts, edge_means = [], []
        for fr in _SECTION_FRACTIONS:
            cx, cy = a[0] + fr * dx, a[1] + fr * dy
            seg = LineString([(cx - nx_ * t, cy - ny_ * t), (cx + nx_ * t, cy + ny_ * t)])
            inter = seg.intersection(polygon)
            if inter.is_empty or inter.geom_type != "LineString":
                continue
            if abs(inter.length - t) > 0.15 * t:
                continue
            (x0, y0), (x1, y1) = inter.coords[0], inter.coords[-1]
            m = 20 * 8 * 4
            ts = (np.arange(m) + 0.5) / m
            ids = finder(x0 + (x1 - x0) * ts, y0 + (y1 - y0) * ts)
            ids = ids[ids >= 0]
            if len(ids) == 0:
                continue
            uids = np.unique(ids)
            c = np.asarray(conn)[uids, :3]
            e = np.concatenate([np.hypot(*(points[c[:, i]] - points[c[:, (i + 1) % 3]]).T) for i in range(3)])
            counts.append(1 + int(np.count_nonzero(np.diff(ids) != 0)))
            edge_means.append(float(np.mean(e)))
        out.append({"instance_id": f["instance_id"], "kind": f["kind"], "thickness_mm": t,
                    "elements_across": (t / float(np.median(edge_means)) if edge_means else None),
                    "triangles_crossed": (float(np.median(counts)) if counts else None),
                    "n_sections": len(counts)})
    return out

# ---------------------------------------------------------------------------
# Vectorised element assembly (CST and T6)
# ---------------------------------------------------------------------------

_GAUSS3 = np.array([[1 / 6, 1 / 6, 2 / 3], [1 / 6, 2 / 3, 1 / 6], [2 / 3, 1 / 6, 1 / 6]])
_ASM_CHUNK = 20000


def _dN_T6(L):
    """d(N1..N6)/d(L1,L2,L3) at area coords L (gmsh node order: 3 corners, mids 01, 12, 20)."""
    L1, L2, L3 = L
    return np.array([[4 * L1 - 1, 0, 0], [0, 4 * L2 - 1, 0], [0, 0, 4 * L3 - 1],
                     [4 * L2, 4 * L1, 0], [0, 4 * L3, 4 * L2], [4 * L3, 0, 4 * L1]])


def _corner_geometry(points, conn):
    c = points[conn[:, :3]]
    x, y = c[:, :, 0], c[:, :, 1]
    a2 = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])
    gb = np.stack([y[:, 1] - y[:, 2], y[:, 2] - y[:, 0], y[:, 0] - y[:, 1]], 1) / a2[:, None]
    gc = np.stack([x[:, 2] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 0]], 1) / a2[:, None]
    return a2, gb, gc


def _scatter(Ke, conn, n_nodes):
    m, k = Ke.shape[0], conn.shape[1]
    dof = np.empty((m, 2 * k), dtype=np.int64)
    dof[:, 0::2] = 2 * conn
    dof[:, 1::2] = 2 * conn + 1
    rows = np.repeat(dof[:, :, None], 2 * k, 2).ravel()
    cols = np.repeat(dof[:, None, :], 2 * k, 1).ravel()
    return sp.coo_matrix((Ke.ravel(), (rows, cols)), shape=(2 * n_nodes, 2 * n_nodes)).tocsr()


def assemble_stiffness(points, conn, D, thickness):
    """Global stiffness (CSR) of CST (``conn`` has 3 columns) or T6 (6 columns) elements, DOF order
    [u0x, u0y, u1x, ...]. Vectorised; for CST it reproduces ``analysis._assemble_cst_sparse``."""
    points = np.asarray(points, dtype=float)
    conn = np.asarray(conn, dtype=np.int64)
    n = len(points)
    K = sp.csr_matrix((2 * n, 2 * n))
    for s in range(0, len(conn), _ASM_CHUNK):
        cc = conn[s:s + _ASM_CHUNK]
        a2, gb, gc = _corner_geometry(points, cc)
        m = len(cc)
        if cc.shape[1] == 3:
            B = np.zeros((m, 3, 6))
            B[:, 0, 0::2] = gb
            B[:, 1, 1::2] = gc
            B[:, 2, 0::2] = gc
            B[:, 2, 1::2] = gb
            Ke = thickness * (np.abs(a2) / 2.0)[:, None, None] * np.einsum("mji,jk,mkl->mil", B, D, B)
        else:
            Ke = np.zeros((m, 12, 12))
            wgt = (thickness * np.abs(a2) / 2.0 / 3.0)[:, None, None]
            for g in _GAUSS3:
                dN = _dN_T6(g)
                dNx, dNy = dN @ gb.T, dN @ gc.T
                B = np.zeros((m, 3, 12))
                B[:, 0, 0::2] = dNx.T
                B[:, 1, 1::2] = dNy.T
                B[:, 2, 0::2] = dNy.T
                B[:, 2, 1::2] = dNx.T
                Ke += wgt * np.einsum("mji,jk,mkl->mil", B, D, B)
        K = K + _scatter(Ke, cc, n)
    return K


# ---------------------------------------------------------------------------
# Patches, load, solve
# ---------------------------------------------------------------------------


def _nodes_in_disc(points, x, y, solid):
    """Same semantics as ``analysis._nodes_in_region`` (strict ``covers`` of disc ∩ solid; if empty,
    retry with the disc buffered by 0.75 mm), vectorised."""
    disk = ShapelyPoint(x, y).buffer(rf._PATCH_RADIUS_MM)
    region = disk.intersection(solid)
    if region.is_empty:
        return np.array([], dtype=int)
    pts = shapely.points(points[:, 0], points[:, 1])
    hits = np.nonzero(shapely.covers(region, pts))[0]
    if hits.size > 0:
        return hits
    buffered = region.buffer(rf._PATCH_RADIUS_MM / 2.0)
    return np.nonzero(shapely.covers(buffered, pts))[0]


def _area_load_weights(points, conn, order, region):
    """Nodal weights (sum 1) of a UNIFORM body force over the elements whose centroid lies in
    ``region``: CST A/3 per node; T6 A/3 per mid-edge node (corner nodes 0, the consistent T6 load)."""
    c = points[conn[:, :3]]
    cen = c.mean(axis=1)
    area = 0.5 * np.abs((c[:, 1, 0] - c[:, 0, 0]) * (c[:, 2, 1] - c[:, 0, 1])
                        - (c[:, 2, 0] - c[:, 0, 0]) * (c[:, 1, 1] - c[:, 0, 1]))
    sel = shapely.contains_xy(region, cen[:, 0], cen[:, 1])
    w = np.zeros(len(points))
    cols = (0, 1, 2) if order == 1 else (3, 4, 5)
    for k in cols:
        np.add.at(w, conn[sel, k], area[sel] / 3.0)
    tot = w.sum()
    return (w / tot) if tot > 0 else w


class _Factor:
    """One sparse LU of K with the mount nodes clamped; solves any number of load vectors."""

    def __init__(self, K, fixed_nodes):
        n2 = K.shape[0]
        mask = np.ones(n2, dtype=bool)
        fn = np.asarray(fixed_nodes, dtype=int)
        mask[np.concatenate([2 * fn, 2 * fn + 1])] = False
        self.free = np.nonzero(mask)[0]
        self.n2 = n2
        self.lu = spla.splu(K[self.free][:, self.free].tocsc())

    def solve(self, w, direction):
        f = np.zeros(self.n2)
        f[0::2] = direction[0] * w
        f[1::2] = direction[1] * w
        u = np.zeros(self.n2)
        u[self.free] = self.lu.solve(f[self.free])
        return u


def _window_readout(u, points, xy, axis, host_idx, radius, flags):
    """Signed displacement at the anchor point from a rigid-body fit of host nodes within ``radius``."""
    uv, n, rel = _window_readout_uv(u, points, xy, host_idx, radius, flags)
    return float(uv[0] if axis == "x" else uv[1]), n, rel


def _window_readout_uv(u, points, xy, host_idx, radius, flags):
    """Both displacement components ``(ux, uy)`` at the anchor point from the window rigid-body fit."""
    pts = np.asarray(points, dtype=float)
    u2 = np.asarray(u, dtype=float).reshape(-1, 2)
    xy = np.asarray(xy, dtype=float)
    if host_idx is not None and len(host_idx) >= rf.MIN_PATCH_NODES:
        host = np.asarray(host_idx, dtype=int)
        d = np.linalg.norm(pts[host] - xy, axis=1)
        sel = host[d <= radius]
        if len(sel) < rf.MIN_PATCH_NODES:
            sel = host[np.argsort(d)[:rf._FALLBACK_NEAREST_N]]
            if rf.FLAG_HOST_UNRESOLVED not in flags:
                flags.append(rf.FLAG_HOST_UNRESOLVED)
    else:
        d = np.linalg.norm(pts - xy, axis=1)
        sel = np.nonzero(d <= radius)[0]
        if len(sel) < rf.MIN_PATCH_NODES:
            sel = np.argsort(d)[:rf._FALLBACK_NEAREST_N]
        if rf.FLAG_HOST_UNRESOLVED not in flags:
            flags.append(rf.FLAG_HOST_UNRESOLVED)
    sol, c, rel = rf._rigid_fit(pts[sel], u2[sel])
    if rel > rf._FIT_NONRIGID_RELRES and rf.FLAG_HOST_NOT_RIGID not in flags:
        flags.append(rf.FLAG_HOST_NOT_RIGID)
    uv = rf._rigid_eval(sol, c, xy)
    return (float(uv[0]), float(uv[1])), int(len(sel)), rel


def _fail(process, prov, ffb, reason, **kw):
    return rf.RealizedVerdict(process=process, ok=False, reason=reason, frame_fell_back=ffb,
                              geometry_provenance=prov, **kw)


# gmsh occasionally fails to mesh a plate at ONE specific refinement level ("intersections in the
# 1D mesh" -> "Unable to recover the edge" -> no elements) while neighbouring levels mesh fine
# (Scott-Russell straddle plate, wire_edm: elements_across = 8 and 16 fail, 7.2 / 8.2 / 8.8 / 12 mesh;
# the Mesh.Algorithm option does not matter). The converged mode is the DEFAULT of ``verify_realized``
# (2026-11-11), so a plate must not turn into ``realized_geometry_failed`` because of that. Retry with
# a slightly finer level; the level actually used is reported in the verdict.
MESH_ACROSS_MIN_FRACTION = 0.5    # healthy meshes measure 0.74-0.97 of the request (S3 coupler at 16: 11.8); the defect gave 0.07-0.16

_MESH_RETRY_SCALES = (1.03, 1.07, 1.13)


def _graded_mesh_with_retry(polygon, spec: FlexureMeshSpec, anchor_xy):
    """``graded_mesh`` with the retry above. Returns ``(points, conn, spec_used)``; the original
    error is re-raised when every retry also fails (gmsh unavailable is never retried)."""
    try:
        pts, conn = graded_mesh(polygon, spec, anchor_xy)
        return pts, conn, spec
    except RuntimeError as exc:
        if str(exc) != rf.REASON_GEOMETRY_FAILED:
            raise
        first = exc
    for k in _MESH_RETRY_SCALES:
        spec_k = dataclasses.replace(spec, elements_across=spec.elements_across * k)
        try:
            pts, conn = graded_mesh(polygon, spec_k, anchor_xy)
            return pts, conn, spec_k
        except RuntimeError as exc:
            if str(exc) != rf.REASON_GEOMETRY_FAILED:
                raise
    raise first


# ---------------------------------------------------------------------------
# Optional ground mode "frame_held" (2026-11-13; docs/experiments/2026-11-12-compliant-body-beam-model.md,
# "Why run 10 got worse"): the default mount discs fix the frame material right at a flexure root and the
# plate ratio reads optimistic. "frame_held" clamps the outer rim of the frame instead.
# ---------------------------------------------------------------------------
GROUND_MOUNT_DISCS = "mount_discs"
GROUND_FRAME_HELD = "frame_held"
GROUND_MODES = (GROUND_MOUNT_DISCS, GROUND_FRAME_HELD)
FRAME_HELD_RIM_MM = 2.0            # clamp nodes within this of the plate's exterior boundary ...
FRAME_HELD_ROOT_CLEARANCE_MM = 3.0  # ... and at least this far from every flexure region
REASON_FRAME_HELD_UNAVAILABLE = "frame_held_ground_unavailable"
_HOST_CLEAR_MM = 0.5               # host nodes closer than this to a flexure are not used to test frame leakage


def frame_held_ground_nodes(points, conn, comp, mount_anchors, polygon,
                            rim_mm: float = FRAME_HELD_RIM_MM,
                            root_clearance_mm: float = FRAME_HELD_ROOT_CLEARANCE_MM):
    """Nodes clamped by ``ground="frame_held"``. Returns ``(indices, info)``; ``indices`` is empty (and
    ``info["unavailable"]`` says why) when the criterion cannot be evaluated.

    Definition: a node is clamped iff (1) it lies on the ground-connected frame, (2) its distance to the
    exterior ring(s) of the plate polygon is <= ``rim_mm`` and (3) its distance to the flexure region
    (``rf._flexure_region``) is >= ``root_clearance_mm``. The ground-connected frame is the connected
    component (over mesh elements none of whose nodes lie inside the flexure region) that contains the
    default mount-disc ground nodes; a moving body or island is separated from it by flexure material, so
    it can never be clamped even where it touches the exterior boundary."""
    import scipy.sparse.csgraph as csgraph  # noqa: PLC0415
    pts = np.asarray(points, dtype=float)
    conn = np.asarray(conn)
    info: dict = {"mode": GROUND_FRAME_HELD, "rim_mm": rim_mm, "root_clearance_mm": root_clearance_mm}
    empty = np.array([], dtype=int)
    F = rf._flexure_region(comp)
    if F is None or F.is_empty or polygon is None or polygon.is_empty:
        info["unavailable"] = "no_flexure_region_or_polygon"
        return empty, info
    in_flex = shapely.contains_xy(F, pts[:, 0], pts[:, 1])
    n = len(pts)
    elem_ok = ~in_flex[conn].any(axis=1)
    if not np.any(elem_ok):
        info["unavailable"] = "no_flexure_free_elements"
        return empty, info
    ce = conn[elem_ok]
    A = sp.coo_matrix((np.ones(ce.shape[0] * (ce.shape[1] - 1)),
                       (np.repeat(ce[:, 0], ce.shape[1] - 1), ce[:, 1:].ravel())), shape=(n, n))
    _nc, lab = csgraph.connected_components(A, directed=False)
    seeds, _ginfo = rf.ground_nodes(pts, comp, mount_anchors, polygon)
    seeds = seeds[~in_flex[seeds]] if len(seeds) else seeds
    used = np.zeros(n, dtype=bool)
    used[np.unique(ce.ravel())] = True
    seeds = seeds[used[seeds]] if len(seeds) else seeds
    if len(seeds) == 0:
        info["unavailable"] = "mount_ground_not_on_a_frame"
        return empty, info
    frame_lab = np.bincount(lab[seeds]).argmax()
    in_frame = used & (lab == frame_lab)
    for a in (getattr(comp, "anchors", ()) or ()):
        if a.role in ("input", "output"):
            hp, _iid = rf._host_member_polygon(comp, a)
            hidx = rf._host_node_indices(pts, hp) if hp is not None else np.array([], dtype=int)
            if len(hidx):
                # the host member polygon may include its own hinge, whose root face is shared with the frame:
                # only host nodes well clear of any flexure count
                hidx = hidx[shapely.distance(F, shapely.points(pts[hidx, 0], pts[hidx, 1])) >= _HOST_CLEAR_MM]
            if len(hidx):
                hit = bool(np.any(in_frame[hidx]))      # a node of the host body proper is on the frame
            else:
                hit = bool(in_frame[int(np.argmin(np.hypot(pts[:, 0] - a.x_mm, pts[:, 1] - a.y_mm)))])
            if hit:
                info["unavailable"] = "frame_contains_%s_host_body" % a.role
                return empty, info
    geoms = list(polygon.geoms) if polygon.geom_type == "MultiPolygon" else [polygon]
    ext = shapely.union_all([g.exterior for g in geoms])
    cand = np.nonzero(in_frame)[0]
    P = shapely.points(pts[cand, 0], pts[cand, 1])
    d_ext = shapely.distance(ext, P)
    d_flex = shapely.distance(F, P)
    keep = cand[(d_ext <= rim_mm) & (d_flex >= root_clearance_mm)]
    info["frame_nodes"] = int(len(cand))
    info["ground"] = int(len(keep))
    if len(keep) < rf.MIN_GROUND_NODES:
        info["unavailable"] = "too_few_frame_held_nodes"
        return empty, info
    return keep, info



def verify_realized_graded(comp, process: str, *, spec: FlexureMeshSpec, target_ratio=None,
                           fixed_area: bool = False, ground: str = GROUND_MOUNT_DISCS, material=None,
                           limits=None, enforce_limits: bool = True):
    """The ``flexure_mesh`` branch of ``realized_fea.verify_realized`` (same gates, same verdict type).

    Gates: 1 acquire geometry, 1b fixed-area, 2 mesh (graded), 3 patches, 4 solve, 5 kinematic validity
    (articulation OR directionality, same thresholds), 6 ratio band. The verdict's
    ``realized_readout_detail`` additionally carries (opt-in only) ``mesh`` (spec, node/element counts,
    wall time), ``input_stiffness_n_per_mm`` (= 1 N / signed input-anchor displacement, plane stress
    E 200 GPa, depth 3 mm), ``growth_readout_ratio_in_over_out`` (the LEGACY readout algorithm applied
    to this field, for comparison) and the readout window.
    """
    t0 = time.perf_counter()
    prov = None
    ffb = None

    polygon, fail_reason = rf._acquire_manufacturable_geometry(comp, process, limits, enforce_limits)
    if fail_reason is not None or polygon is None:
        return _fail(process, prov, ffb, fail_reason or rf.REASON_GEOMETRY_FAILED)

    expanded = None
    try:
        prov = rf.frame_fallback_provenance(comp)
        ffb = bool(prov.get("fell_back"))
        expanded = bool(prov.get("expanded_for_mounts"))
    except Exception:
        prov, ffb = None, None
    if fixed_area and (ffb or expanded):
        return _fail(process, prov, ffb, rf.REASON_FRAME_FALLBACK)

    anchors = getattr(comp, "anchors", ()) or ()
    mount_anchors = [a for a in anchors if a.role == "mount"]
    input_anchors = [a for a in anchors if a.role == "input"]
    output_anchors = [a for a in anchors if a.role == "output"]
    if not mount_anchors or not input_anchors or not output_anchors:
        return _fail(process, prov, ffb, rf.REASON_PATCH_UNRESOLVED)
    ia, oa = input_anchors[0], output_anchors[0]

    # --- Gate 2: graded mesh ------------------------------------------------------------------
    try:
        points, conn, spec_used = _graded_mesh_with_retry(polygon, spec, [(a.x_mm, a.y_mm) for a in anchors])
    except RuntimeError as exc:
        reason = str(exc) if str(exc) == rf.REASON_GMSH_UNAVAILABLE else rf.REASON_GEOMETRY_FAILED
        return _fail(process, prov, ffb, reason)
    except Exception:
        return _fail(process, prov, ffb, rf.REASON_GEOMETRY_FAILED)
    t_mesh = time.perf_counter() - t0
    # Fail closed on the mesh itself (2026-11-11): count the elements actually delivered across each flexure.
    # Tolerance: achieved >= MESH_ACROSS_MIN_FRACTION (0.5) of the request (the measure runs 0.74-0.97 of the request
    # on a healthy mesh, so one absolute element is too tight at 16 and 24); a flexure thinner than min_size_mm * elements_across cannot reach the
    # requested count (size floor), so its requirement is capped at thickness / min_size_mm.
    try:
        fl_across = flexure_elements_across(points, conn, comp, polygon)
    except Exception:
        fl_across = []
    achieved = [x for x in fl_across if x["elements_across"] is not None]
    min_across = min((x["elements_across"] for x in achieved), default=None)
    mesh_short = [x for x in achieved
                  if x["elements_across"] < MESH_ACROSS_MIN_FRACTION
                  * min(spec.elements_across, x["thickness_mm"] / spec.min_size_mm)]

    if mesh_short:
        return _fail(process, prov, ffb, rf.REASON_MESH_UNDER_RESOLVED,
                     realized_readout_detail={"mesh_under_resolved": [
                         {"instance_id": x["instance_id"], "elements_across": x["elements_across"],
                          "thickness_mm": x["thickness_mm"]} for x in mesh_short],
                         "elements_across_requested": spec.elements_across,
                         "n_nodes": int(len(points)), "n_elements": int(len(conn))})

    # --- Gate 3: patches (same discs / semantics as the legacy path) ----------------------------
    # Ground = mount-disc nodes that are NOT flexure material (2026-11-11: the plain disc clamped the first
    # 1.5 mm of any blade / hinge rooted at the mount anchor, shortening it).
    if ground not in GROUND_MODES:
        raise ValueError("ground must be one of %r, got %r" % (GROUND_MODES, ground))
    mount_idx, ground_info = rf.ground_nodes(points, comp, mount_anchors, polygon)
    ground_detail = {"mode": GROUND_MOUNT_DISCS, "n_nodes": int(len(mount_idx))}
    if ground == GROUND_FRAME_HELD:
        try:
            mount_idx, fh_info = frame_held_ground_nodes(points, conn, comp, mount_anchors, polygon)
        except Exception as exc:  # noqa: BLE001
            mount_idx, fh_info = np.array([], dtype=int), {"unavailable": "error:%s" % type(exc).__name__}
        if len(mount_idx) == 0:
            return _fail(process, prov, ffb, REASON_FRAME_HELD_UNAVAILABLE,
                         realized_readout_detail={"ground": {"mode": GROUND_FRAME_HELD, **fh_info}})
        ground_detail = {"mode": GROUND_FRAME_HELD, "n_nodes": int(len(mount_idx)),
                         "frame_fell_back": ffb, **fh_info}
    in_idx = _nodes_in_disc(points, ia.x_mm, ia.y_mm, polygon)
    out_idx = _nodes_in_disc(points, oa.x_mm, oa.y_mm, polygon)
    if min(len(mount_idx), len(in_idx), len(out_idx)) < rf.MIN_PATCH_NODES:
        return _fail(process, prov, ffb, rf.REASON_PATCH_UNRESOLVED)

    def _host(a):
        poly, _iid = rf._host_member_polygon(comp, a)
        return (rf._host_node_indices(points, poly) if poly is not None else None), poly

    in_host_idx, in_host_poly = _host(ia)
    out_host_idx, _ = _host(oa)
    flags: list[str] = []
    load_region = polygon.intersection(ShapelyPoint(ia.x_mm, ia.y_mm).buffer(rf._PATCH_RADIUS_MM))
    if in_host_poly is not None:
        hr = in_host_poly.intersection(ShapelyPoint(ia.x_mm, ia.y_mm).buffer(rf._PATCH_RADIUS_MM))
        if not hr.is_empty:
            load_region = hr
    w = _area_load_weights(points, conn, spec.element_order, load_region)
    if not np.any(w):
        return _fail(process, prov, ffb, rf.REASON_PATCH_UNRESOLVED)

    # --- Gate 4: solve (one factorisation, two load directions) ----------------------------------
    try:
        material = material or rf._DEFAULT_MATERIAL
        K = assemble_stiffness(points, conn, material.D, material.thickness)
        fac = _Factor(K, mount_idx)
        ia_axis, oa_axis = ia.force_axis, oa.motion_axis
        intended = (1.0, 0.0) if ia_axis == "x" else (0.0, 1.0)
        orthogonal = (0.0, 1.0) if ia_axis == "x" else (1.0, 0.0)
        u = fac.solve(w, intended)
        if not np.all(np.isfinite(u)):
            raise RuntimeError(rf.REASON_SOLVE_DIVERGED)
    except Exception:
        return _fail(process, prov, ffb, rf.REASON_SOLVE_DIVERGED)

    rflags: list[str] = []
    vi, ni, reli = _window_readout(u, points, (ia.x_mm, ia.y_mm), ia_axis, in_host_idx,
                                   spec.readout_radius_mm, rflags)
    vo, no, relo = _window_readout(u, points, (oa.x_mm, oa.y_mm), oa_axis, out_host_idx,
                                   spec.readout_radius_mm, rflags)
    if abs(vi) < 1e-18 or abs(vo) < 1e-18:
        return _fail(process, prov, ffb, rf.REASON_SOLVE_DIVERGED)
    signed_ratio = abs(vi) / abs(vo)
    directed = vi / vo
    gain = 1.0 / signed_ratio
    # Parasitic (2026-11-11): cross / along output motion of the SAME window rigid-body fit used for the
    # ratio, evaluated at the output anchor (the old disc node mean is kept as parasitic_node_mean_legacy).
    parasitic_node_mean = compute_cross_coupling_ratio(oa_axis, out_idx, points, u)
    uvo, _n, _r = _window_readout_uv(u, points, (oa.x_mm, oa.y_mm), out_host_idx,
                                     spec.readout_radius_mm, [])
    along_o, cross_o = (uvo[0], uvo[1]) if oa_axis == "x" else (uvo[1], uvo[0])
    parasitic = abs(cross_o) / abs(along_o)

    # legacy-algorithm readout on the same field (diagnostic only)
    growth = None
    try:
        gpatches = {"input_idx": in_idx, "output_idx": out_idx, "input_axis": ia_axis,
                    "output_axis": oa_axis, "input_xy": (ia.x_mm, ia.y_mm),
                    "output_xy": (oa.x_mm, oa.y_mm), "input_host_idx": in_host_idx,
                    "output_host_idx": out_host_idx}
        gi, go, _ginfo = rf._read_in_out_signed(u, points, gpatches)
        growth = (gi / go) if abs(go) > 1e-18 else None
    except Exception:
        growth = None

    detail = {
        "method": "rigid_fit_host_window_fixed_radius",
        "n_fit_nodes": {"input": ni, "output": no},
        "relres": max(reli, relo),
        "flags": list(rflags),
        "window_radius_mm": spec.readout_radius_mm,
        "input_stiffness_n_per_mm": 1.0 / abs(vi),
        "input_disp_per_n_mm": vi,
        "output_disp_per_n_mm": vo,
        "growth_readout_ratio_in_over_out": growth,
        "parasitic_method": "rigid_fit_host_window_cross_over_along_at_output_anchor",
        "parasitic_node_mean_legacy": parasitic_node_mean,
        "ground_nodes": ground_info,
        "ground": ground_detail,
        "mesh": {
            "spec": spec_used.to_dict(),
            "elements_across_requested": spec.elements_across,
            "n_nodes": int(len(points)),
            "n_elements": int(len(conn)),
            "nodes_per_element": int(conn.shape[1]),
            "mesh_seconds": round(t_mesh, 3),
            "boundary_split": bool(_MESH_NOTES.get("boundary_split", True)),
            "min_flexure_elements_across": min_across,
            "flexure_elements_across": {x["instance_id"]: round(x["elements_across"], 2) for x in achieved},
        },
    }
    ro = dict(
        realized_ratio_in_over_out_signed=directed,
        realized_readout_method=detail["method"],
        realized_readout_flags=tuple(rflags),
        realized_readout_detail=detail,
    )

    def _v(**kw):
        return rf.RealizedVerdict(process=process, frame_fell_back=ffb, geometry_provenance=prov,
                                  **ro, **kw)

    # --- Gate 5: kinematic validity (same thresholds; one LU, no re-assembly) -----------------------
    sr = {"u": u}
    pat = {"output_axis": oa_axis, "output_idx": out_idx}
    u_orth = fac.solve(w, orthogonal)
    k = 0 if oa_axis == "x" else 1
    out_int = float(np.mean(np.abs(u[2 * out_idx + k])))
    out_orth = float(np.mean(np.abs(u_orth[2 * out_idx + k])))
    articulation = float("inf") if out_orth < 1e-30 else out_int / out_orth
    directionality = rf._directionality(sr, pat)
    dof_ok = (articulation >= rf.ART_THRESH) or (directionality >= rf.DIR_THRESH)
    detail["articulation"] = articulation if np.isfinite(articulation) else None
    detail["directionality"] = directionality
    detail["wall_seconds"] = round(time.perf_counter() - t0, 3)

    common = dict(
        realized_signed_ratio_input_over_output=signed_ratio,
        realized_gain_output_over_input=gain,
        realized_parasitic_ratio=parasitic,
        n_nodes=int(len(points)),
    )
    if not dof_ok:
        return _v(ok=False, reason=rf.REASON_NOT_ARTICULATING, dof_ok=False, **common)
    if target_ratio is not None:
        lo = target_ratio * rf.RATIO_BAND_MULTIPLIER[0]
        hi = target_ratio * rf.RATIO_BAND_MULTIPLIER[1]
        if not (lo <= signed_ratio <= hi):
            return _v(ok=False, reason=rf.REASON_OFF_RATIO, dof_ok=True, **common)
    return _v(ok=True, reason=None, dof_ok=True, **common)
