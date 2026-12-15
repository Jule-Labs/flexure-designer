"""Topology parser: identify rigid bodies and flexure necks in a plate polygon.

Converts a Shapely plate polygon (output of ``realize_candidate``) into a
``MechanismGraph`` of ``RigidBody`` nodes connected by ``FlexureNeck`` edges.

Algorithm
---------
The parser uses a distance-transform / medial-axis approach that finds narrow
waists *within* a connected polygon, rather than relying on polygon erosion.

1. **Rasterize** the polygon to a binary image at ``RASTER_RESOLUTION`` mm/px.
2. **Distance transform** (``scipy.ndimage.distance_transform_edt``): each
   interior pixel gets its distance to the nearest boundary (in pixels).
3. **Approximate medial axis**: pixels where the distance transform equals the
   local maximum within a 5x5 neighbourhood.  These form the "skeleton".
4. **Neck detection on the skeleton (relative thickness + fab floor)**:
   a medial pixel is classified as a flexure-neck pixel if *either* of the
   following holds:

   - **Relative thickness** (primary signal): ``dt < NECK_RATIO * body_dt``,
     where ``body_dt`` is a robust estimate (``BODY_DT_PERCENTILE``) of the
     DT distribution across "body-medial" pixels (medial pixels with
     ``dt > BODY_DT_FLOOR_MULT * min_web``).  This makes neck classification
     scale with plate geometry — a "neck" is anything thinner than ~30% of
     the typical body thickness — rather than depending solely on fab
     parameters.

   - **Fab floor** (lower-bound guard): ``2 * dt * RASTER_RESOLUTION <
     NECK_DT_MULT * min_web``.  Anything thinner than ``NECK_DT_MULT`` ×
     the minimum webbing is unconditionally a neck.  Keeps small features
     near the fab floor classified as flexures even if the relative
     criterion would reject them, and provides a graceful fallback when
     the body-medial extraction fails (e.g. on a degenerate plate that is
     itself one thin blade).

   The combination is more robust than either signal alone.  Using only
   the absolute fab floor was fragile on plates whose blade widths drift
   relative to ``min_web`` (the GA evolves blades 2–3× ``min_web``); the
   relative criterion fixes the scale-dependence without needing further
   fab-parameter tuning.  ``NECK_DT_MULT`` is now a fab-floor *guard*,
   not the primary classification signal.
5. **Neck material dilation**: expand detected neck skeleton pixels outward by
   their local half-width (``dt`` value) to recover the full neck cross-section.
6. **Rigid bodies**: the mask pixels *not* in the neck material, after connected-
   component labelling.  Each component is one rigid body.
7. **Body polygons**: recovered by dilating the pixel cluster (convex-hull of
   dilated pixels, clipped to the original plate polygon).
8. **Neck polygons**: residual material (``plate - union(bodies)``), filtered by
   minimum area and requirement that each neck connects at least 2 distinct bodies.
9. **Ground/output labelling** and neck geometry extraction follow the original
   approach.

References
----------
See references/SYNTHESIS.md §4 (graph encoding) and the v1.4 plan §2.1.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.ndimage as ndi
from scipy.ndimage import maximum_filter
from shapely.affinity import rotate as shapely_rotate
from shapely.geometry import MultiPoint, MultiPolygon, Polygon
from shapely.ops import unary_union

# Rasterization resolution (mm per pixel).  400x400 for an 80x80 plate.
RASTER_RESOLUTION: float = 0.2

# Relative-thickness neck threshold.  A medial pixel is classified as a neck
# if its DT value is less than ``NECK_RATIO * body_dt``, where ``body_dt`` is
# a robust (percentile-based) estimate of body-medial DT.  This is the
# *primary* signal for neck classification — it scales with plate geometry
# rather than with fab parameters, so the parser doesn't have to be retuned
# every time blade widths drift relative to ``min_web``.
NECK_RATIO: float = 0.30

# DT lower bound (in mm-as-multiple-of-min_web) for a medial pixel to be
# considered "body-medial" when estimating ``body_dt``.  Filters out neck
# pixels themselves so the body-thickness estimate isn't dragged down by
# the very pixels we want to classify against it.
BODY_DT_FLOOR_MULT: float = 1.5

# Percentile used to summarise body-medial DT into a single body-thickness
# estimate.  p75 preferentially samples the thicker body cores, avoiding
# the failure mode where a long thin "body strip" — the largest connected
# medial component — pulls a median estimate down toward the blade scale.
BODY_DT_PERCENTILE: float = 75.0

# Fab-floor guard: a medial pixel whose DT-derived diameter
# (``2 * dt * RASTER_RESOLUTION``) is below ``min_web * NECK_DT_MULT`` is
# *also* unconditionally a neck.  Kept as a robust lower bound, with
# half-pixel slack on the comparison so blades whose rasterised half-width
# lands exactly on the boundary aren't dropped (a strict ``<`` regressed
# the canonical parallel-double-blade seed to 1 body / 0 necks).
#
# 2.0 (rather than the historical 3.0 that was empirically raised to
# accommodate GA-evolved 2–3× min_web blades) is fine here because the
# relative-thickness criterion above does the heavy lifting for blades
# wider than the absolute floor.  ``NECK_DT_MULT`` is now a *guard*, not
# the primary signal.
NECK_DT_MULT: float = 2.0

# Neck material pixels smaller than this fraction of the total plate area (in
# pixels) are discarded as rounding artefacts.
MIN_NECK_AREA_FRACTION: float = 0.001

# Erosion radius = min_web_thickness × this factor.  Kept for fallback.
EROSION_FACTOR: float = 0.6

# ---------------------------------------------------------------------------
# Short-neck body merging (Phase 2 #11 follow-up)
#
# The medial-axis parser fragments mechanisms whose flexure arms are wider
# than the body cores (e.g. the bridge-amplifier V-arms): the relative-
# thickness criterion classifies the wider arm shaft as a "body" and the
# *junctions* with surrounding rigid material as short artefactual necks.
# These short junctions are not real flexures — coalescing the bodies they
# connect recovers the intended kinematic graph.
#
# A neck is a "short" merge candidate iff EITHER:
#   - length_mm < SHORT_NECK_REL_RATIO * median(neck_lengths)  (relative), OR
#   - length_mm < SHORT_NECK_LENGTH_MM                         (absolute floor).
# Mirrors the OR-of-two-gates pattern used for blade-vs-body classification
# higher up (`is_neck_relative | is_neck_fab`). The absolute floor catches
# the bridge-amplifier case where ALL necks are short artefacts (no "long
# baseline" exists for the relative gate to fire); the relative gate catches
# scale-shifted cases where 2mm is itself meaningful (it just adapts).
# ---------------------------------------------------------------------------
SHORT_NECK_REL_RATIO: float = 0.25
SHORT_NECK_LENGTH_MM: float = 2.0
# Primary spec regions that must remain on distinct bodies (refuse to merge
# two bodies hosting different primary regions even if their connecting neck
# is short).
PRIMARY_REGION_NAMES: tuple[str, ...] = (
    "fixed_mount", "actuator_pad", "moving_platform",
)

# ---------------------------------------------------------------------------
# Strip-body reclassification (FIX B for the X-cutout miscount)
#
# Conservative thresholds — see ``reclassify_strip_bodies`` for the rationale
# and the FIX A wishlist note. 3.0 aspect floor is well below the ~7 aspect
# of real X-cutout corner strips but well above the ~1 aspect of genuine
# rigid pads. 1.5% area gate excludes substantive bodies (anchor/platform
# are typically >5% of the plate).
# ---------------------------------------------------------------------------
BODY_ASPECT_NECK_RATIO: float = 3.0
SMALL_BODY_AREA_FRACTION: float = 0.015


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class RigidBody:
    """A rigid block identified in the plate geometry."""

    id: int
    polygon: Polygon
    is_ground: bool = False
    is_output: bool = False


@dataclass
class FlexureNeck:
    """A thin flexure connecting two rigid bodies."""

    id: int
    body_a: int          # RigidBody.id
    body_b: int          # RigidBody.id
    length_mm: float
    width_mm: float      # minimum in-plane width
    thickness_mm: float  # out-of-plane depth (from spec.plate.thickness)
    angle_deg: float     # orientation of beam long axis (0° = horizontal)
    polygon: Polygon = field(repr=False, default_factory=Polygon)


@dataclass
class MechanismGraph:
    """Mechanism topology: rigid bodies connected by flexure necks."""

    bodies: list[RigidBody]
    necks: list[FlexureNeck]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _geoms(geo) -> list[Polygon]:
    """Return a flat list of Polygon components."""
    if isinstance(geo, Polygon):
        if geo.is_empty:
            return []
        return [geo]
    if isinstance(geo, MultiPolygon):
        return list(geo.geoms)
    # GeometryCollection or other — filter for polygons
    return [g for g in geo.geoms if isinstance(g, Polygon) and not g.is_empty]


def _oriented_bbox_dims(poly: Polygon) -> tuple[float, float, float]:
    """Return (length_mm, width_mm, angle_deg) of the oriented bounding box.

    ``angle_deg`` is the angle of the *long* axis from the +X axis,
    in the range [0, 180).  ``length_mm`` >= ``width_mm``.

    We rotate the polygon to 180 candidate orientations and find the one that
    minimises the short bounding-box dimension (that orientation aligns the
    long axis with the Y direction).  The long-axis world angle is then
    ``deg + 90°`` (mod 180°).
    """
    # Try 180 orientations in 1-degree steps; find min bounding-box width.
    best_rotation_deg = 0.0
    best_width = float("inf")
    best_length = float("inf")
    best_long_is_y = True  # whether the long axis is along Y after rotation

    for deg in range(180):
        rotated = shapely_rotate(poly, -deg, origin="centroid", use_radians=False)
        minx, miny, maxx, maxy = rotated.bounds
        w = maxx - minx
        h = maxy - miny
        # "width" = shorter dimension of the bounding box
        short = min(w, h)
        if short < best_width - 1e-9:
            best_width = short
            best_length = max(w, h)
            best_rotation_deg = float(deg)
            best_long_is_y = (h >= w)

    # If the long axis is along Y after we applied rotation of -best_rotation_deg,
    # then the long axis in world space is at best_rotation_deg + 90°.
    # If the long axis is along X after rotation, it's at best_rotation_deg + 0°.
    if best_long_is_y:
        long_axis_angle = (best_rotation_deg + 90.0) % 180.0
    else:
        long_axis_angle = best_rotation_deg % 180.0

    return best_length, best_width, long_axis_angle


def _neck_min_throat_width(neck_poly: Polygon) -> float:
    """Return the minimum throat width of a neck polygon, in mm.

    Algorithm: rasterise the neck polygon at a fine resolution, compute the
    Euclidean distance transform, extract the medial axis (local maxima of the
    DT), keep its largest connected component, and return ``2 * median_DT``
    along that component.

    This is the standard medial-axis throat measurement.  It is robust against
    the convex-hull + buffer artefacts that inflate the OBB short side in
    ``_pixels_to_polygon``-reconstructed neck polygons (see
    ``references/PRBM_RCA.md``).  Median (rather than max) is used so that
    wide "shoulders" where the neck meets the rigid bodies do not bias the
    measurement upward; using the largest connected medial component ignores
    spurious DT-maxima branches in those shoulders.
    """
    if neck_poly.is_empty:
        return 0.0
    # Use a resolution finer than the global RASTER_RESOLUTION so that the
    # discretisation error on a 1 mm blade (one pixel ≈ 0.05 mm here ≈ 5%)
    # is well below the PRBM model's intrinsic ~10% accuracy.
    fine_res = RASTER_RESOLUTION / 4.0
    mask, _xs, _ys = _rasterize_polygon(neck_poly, fine_res)
    if not mask.any():
        return 0.0
    dt = ndi.distance_transform_edt(mask)
    local_max = maximum_filter(dt, size=5)
    medial = (dt == local_max) & mask
    if not medial.any():
        return 2.0 * float(dt.max()) * fine_res
    # Keep the largest connected medial component — drops short "shoulder"
    # branches near the body junctions whose DT spikes upward.
    labeled, n_comps = ndi.label(medial)
    if n_comps > 1:
        sizes = ndi.sum(medial, labeled, index=np.arange(1, n_comps + 1))
        keep = int(np.argmax(sizes)) + 1
        medial = labeled == keep
    medial_dts = dt[medial]
    if medial_dts.size == 0:
        return 2.0 * float(dt.max()) * fine_res
    return 2.0 * float(np.median(medial_dts)) * fine_res


def _neck_medial_length(neck_poly: Polygon) -> float:
    """Return the arc length of a neck polygon's medial axis, in mm.

    Used in place of the oriented-bounding-box long side. The OBB picks up
    the dilation buffer added during ``_pixels_to_polygon`` reconstruction
    (~1-2 mm per side on a typical neck), inflating length and — since
    PRBM compliance scales as L³ — propagating into a ~17% over-estimate
    on a 60 mm blade. The medial-axis arc length doesn't suffer from this
    because the medial axis stays inside the polygon away from its
    inflated boundary.

    Algorithm: same fine-resolution medial extraction as
    ``_neck_min_throat_width``, then take the maximum pairwise distance
    between medial pixels (≈ diagonal of the medial-axis bounding box for
    near-straight necks; conservative for curved ones).
    """
    if neck_poly.is_empty:
        return 0.0
    fine_res = RASTER_RESOLUTION / 4.0
    mask, _xs, _ys = _rasterize_polygon(neck_poly, fine_res)
    if not mask.any():
        return 0.0
    dt = ndi.distance_transform_edt(mask)
    local_max = maximum_filter(dt, size=5)
    medial = (dt == local_max) & mask
    if not medial.any():
        # Fall back to OBB length if medial extraction fails.
        return float(_oriented_bbox_dims(neck_poly)[0])
    # Drop single-pixel noise components, but use ALL remaining medial pixels
    # for the bbox — for slender necks the medial axis often fragments into
    # many small dots along the spine, and picking only the largest component
    # would dramatically under-estimate the neck length (observed: bridge V-arm
    # 15.4 mm reported as 1.75 mm because argmax picked a 48-px fragment).
    labeled, n_comps = ndi.label(medial)
    if n_comps > 1:
        sizes = ndi.sum(medial, labeled, index=np.arange(1, n_comps + 1))
        keep_mask = sizes >= 2  # drop isolated single pixels
        if keep_mask.any():
            keep_labels = np.arange(1, n_comps + 1)[keep_mask]
            medial = np.isin(labeled, keep_labels)
    ys_px, xs_px = np.where(medial)
    if ys_px.size < 2:
        return float(_oriented_bbox_dims(neck_poly)[0])
    # Maximum pairwise distance via bounding-box diagonal (cheap, accurate
    # for near-straight medials, conservative for curved ones).
    dx = (xs_px.max() - xs_px.min()) * fine_res
    dy = (ys_px.max() - ys_px.min()) * fine_res
    return float(np.hypot(dx, dy))


def _neck_body_connections(
    neck_poly: Polygon, bodies: list[RigidBody], dilation: float = 0.5
) -> list[int]:
    """Return ids of rigid bodies that the neck is physically connected to.

    We dilate the neck slightly and look for intersecting bodies.
    """
    dilated = neck_poly.buffer(dilation)
    connected = []
    for b in bodies:
        if not dilated.intersection(b.polygon).is_empty:
            connected.append(b.id)
    return connected


def _rasterize_polygon(
    poly: Polygon, resolution: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterize a polygon to a boolean mask.

    Returns
    -------
    mask : (ny, nx) bool array — True inside the polygon
    xs   : (nx,) world x-coordinates for each column
    ys   : (ny,) world y-coordinates for each row
    """
    from shapely import contains_xy  # shapely >=2.0

    minx, miny, maxx, maxy = poly.bounds
    nx = int(np.ceil((maxx - minx) / resolution)) + 1
    ny = int(np.ceil((maxy - miny) / resolution)) + 1
    xs = np.linspace(minx, maxx, nx)
    ys = np.linspace(miny, maxy, ny)
    X, Y = np.meshgrid(xs, ys)
    mask = contains_xy(poly, X.ravel(), Y.ravel()).reshape(ny, nx)
    return mask, xs, ys


def _pixels_to_polygon(
    pixel_mask: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    resolution: float,
    clip_poly: Polygon,
) -> Polygon:
    """Convert a boolean pixel region to a Shapely polygon.

    Strategy: take the convex hull of a slightly dilated pixel set, then clip
    to the original plate polygon.  This gives an accurate outline for convex
    or near-convex regions (rigid bodies in flexure plates are typically convex).
    For concave regions the hull over-estimates, but the clip corrects it.
    """
    dilated = ndi.binary_dilation(pixel_mask, iterations=2)
    ys_px, xs_px = np.where(dilated)
    if len(xs_px) == 0:
        return Polygon()
    world_pts = list(zip(xs[xs_px], ys[ys_px]))
    hull = MultiPoint(world_pts).convex_hull.buffer(resolution * 2)
    result = hull.intersection(clip_poly)
    if result.is_empty:
        return Polygon()
    # Take the largest polygon if a GeometryCollection results
    parts = _geoms(result)
    if not parts:
        return Polygon()
    return max(parts, key=lambda p: p.area)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _build_body_regions(
    graph: MechanismGraph, spec
) -> dict[int, set[str]]:
    """Return ``{body_id: {region_name, ...}}`` for primary spec regions whose
    centroid lies on (or just inside) each body's polygon. Used to forbid
    merging bodies that host different primary regions.
    """
    from flexure_designer.geometry import region_polygon

    body_regions: dict[int, set[str]] = {b.id: set() for b in graph.bodies}
    for region_name in PRIMARY_REGION_NAMES:
        try:
            rpoly = region_polygon(spec, region_name)
        except Exception:
            continue
        if rpoly is None or rpoly.is_empty:
            continue
        c = rpoly.centroid
        for b in graph.bodies:
            if b.polygon.contains(c) or b.polygon.buffer(1e-6).contains(c):
                body_regions[b.id].add(region_name)
                break
    return body_regions


def reclassify_strip_bodies(
    graph: MechanismGraph,
    body_regions: dict[int, set[str]] | None = None,
    plate_area: float | None = None,
) -> MechanismGraph:
    """Reclassify small high-aspect non-region-hosting bodies as flexure necks.

    Heuristic for the X-cutout class of topologies (and similar) where the
    body-recovery step over-claims connector beams as separate bodies that
    ``merge_short_necks`` then erases. See:
    docs/experiments/2026-04-30-deep-mode-x-cutout-novel-topology.md.

    This is FIX B from the diagnosis. The principled FIX A is to change
    ``merge_short_necks`` itself: when a body B with multiple short necks is
    contracted into a neighbor, insert a synthesized "ghost neck" preserving
    B's flexure path. FIX A handles cases B's thresholds miss
    (3+-neighbor connector beams, region-hosting strips, sub-aspect-3 beams)
    but requires changing the merge invariant — higher regression surface.
    Revisit FIX A when an observed case escapes B's thresholds.

    Behaviour: for each body B, if (a) B is not a primary-region host,
    (b) B has exactly 2 distinct neighbors via short necks, (c) B's polygon
    area < ``SMALL_BODY_AREA_FRACTION`` × plate area, and (d) B's oriented
    bounding-box aspect ratio > ``BODY_ASPECT_NECK_RATIO``, then replace B
    with a synthesized neck whose polygon is the union of B and its two
    short connector necks. The synthesized neck connects B's two former
    neighbors directly.
    """
    if not graph.bodies or not graph.necks:
        return graph

    bodies_by_id: dict[int, RigidBody] = {b.id: b for b in graph.bodies}
    necks_by_id: dict[int, FlexureNeck] = {n.id: n for n in graph.necks}
    regions = body_regions or {}

    # Adjacency: body_id -> list of neck ids touching it.
    adj: dict[int, list[int]] = {bid: [] for bid in bodies_by_id}
    for nid, n in necks_by_id.items():
        adj.setdefault(n.body_a, []).append(nid)
        adj.setdefault(n.body_b, []).append(nid)

    if plate_area is None or plate_area <= 0.0:
        plate_area = float(sum(b.polygon.area for b in graph.bodies))
    area_gate = SMALL_BODY_AREA_FRACTION * plate_area

    # Identify candidate strip-bodies. Only consider bodies whose two
    # connecting necks are short (using the same SHORT_NECK_LENGTH_MM gate
    # that ``merge_short_necks`` would otherwise apply to absorb them).
    candidates: list[tuple[float, int, list[int], list[int]]] = []
    for b in graph.bodies:
        # (a) skip bodies hosting a primary spec region
        host = regions.get(b.id, set()) & set(PRIMARY_REGION_NAMES)
        if host:
            continue

        neck_ids = adj.get(b.id, [])
        if not neck_ids:
            continue
        # All connecting necks must be "short" by the absolute fab-floor.
        if any(necks_by_id[nid].length_mm >= SHORT_NECK_LENGTH_MM for nid in neck_ids):
            continue

        neighbor_ids: list[int] = []
        for nid in neck_ids:
            n = necks_by_id[nid]
            other = n.body_b if n.body_a == b.id else n.body_a
            if other == b.id:
                continue
            neighbor_ids.append(other)
        distinct = sorted(set(neighbor_ids))
        # (b) exactly 2 distinct neighbors
        if len(distinct) != 2:
            continue

        # (c) area gate
        if b.polygon.area >= area_gate:
            continue

        # (d) aspect-ratio gate
        L, W, _ = _oriented_bbox_dims(b.polygon)
        aspect = L / max(W, 1e-9)
        if aspect <= BODY_ASPECT_NECK_RATIO:
            continue

        candidates.append((-aspect, b.id, distinct, list(neck_ids)))

    if not candidates:
        return graph

    # Replace highest-aspect first. Each replacement removes one body and
    # consumes its connecting necks; remaining candidates may still apply
    # to disjoint bodies.
    candidates.sort()

    consumed_bodies: set[int] = set()
    consumed_necks: set[int] = set()
    new_necks: list[FlexureNeck] = []
    next_neck_id = max(necks_by_id.keys()) + 1

    thickness_default = float(graph.necks[0].thickness_mm) if graph.necks else 0.0

    for _neg_aspect, bid, distinct, neck_ids in candidates:
        # Skip if this body or any of its incident necks were already
        # consumed by a prior replacement (avoids touching shared structure).
        if bid in consumed_bodies:
            continue
        if any(nid in consumed_necks for nid in neck_ids):
            continue

        body = bodies_by_id[bid]
        nbr_a, nbr_b = distinct[0], distinct[1]

        # Synthesize the neck polygon: union of B and its two short connector
        # necks. Take the largest polygon component if the union is a
        # MultiPolygon (defensive — they should be contiguous).
        merged_geom = unary_union(
            [body.polygon] + [necks_by_id[nid].polygon for nid in neck_ids]
        )
        parts = _geoms(merged_geom)
        if not parts:
            continue
        new_poly = max(parts, key=lambda p: p.area)

        # Characterise the synthesized neck the same way parse_topology does.
        _bbox_length, _bbox_width, angle_deg = _oriented_bbox_dims(new_poly)
        width_mm = _neck_min_throat_width(new_poly)
        length_mm = _neck_medial_length(new_poly)
        # Inherit thickness from the consumed necks (they all share plate
        # thickness in normal pipeline use).
        thickness_mm = float(necks_by_id[neck_ids[0]].thickness_mm)

        new_necks.append(
            FlexureNeck(
                id=next_neck_id,
                body_a=nbr_a,
                body_b=nbr_b,
                length_mm=float(length_mm),
                width_mm=float(width_mm),
                thickness_mm=thickness_mm if thickness_mm > 0 else thickness_default,
                angle_deg=float(angle_deg),
                polygon=new_poly,
            )
        )
        next_neck_id += 1
        consumed_bodies.add(bid)
        consumed_necks.update(neck_ids)

    if not consumed_bodies:
        return graph

    surviving_bodies = [b for b in graph.bodies if b.id not in consumed_bodies]
    surviving_necks = [n for n in graph.necks if n.id not in consumed_necks]
    return MechanismGraph(
        bodies=surviving_bodies,
        necks=surviving_necks + new_necks,
    )


def merge_short_necks(
    graph: MechanismGraph,
    body_regions: dict[int, set[str]] | None = None,
    rel_ratio: float = SHORT_NECK_REL_RATIO,
    abs_floor_mm: float = SHORT_NECK_LENGTH_MM,
) -> MechanismGraph:
    """Coalesce pairs of bodies connected by short artefactual necks.

    A neck is a short-merge candidate iff its length is below BOTH:
      - ``rel_ratio * median(neck_lengths)`` (relative — adapts to scale), and
      - ``abs_floor_mm`` (absolute fab-floor lower bound).

    The shortest qualifying neck is contracted (its two end-bodies merged
    by union of polygons; the merged body inherits the union of regions),
    and the loop continues until no qualifying necks remain.

    If ``body_regions`` is provided, two bodies hosting *different* primary
    regions are never merged, even if connected by a short neck (that neck
    is left in place).
    """
    if not graph.necks or len(graph.bodies) < 2:
        return graph

    bodies_by_id: dict[int, RigidBody] = {b.id: b for b in graph.bodies}
    necks_by_id: dict[int, FlexureNeck] = {n.id: n for n in graph.necks}
    regions: dict[int, set[str]] = (
        {bid: set(rs) for bid, rs in body_regions.items()}
        if body_regions is not None else {b.id: set() for b in graph.bodies}
    )
    # Ensure every body has a regions entry (synthetic test cases may not).
    for bid in bodies_by_id:
        regions.setdefault(bid, set())

    while True:
        if not necks_by_id:
            break
        lengths = [n.length_mm for n in necks_by_id.values()]
        median_len = float(np.median(lengths))
        rel_threshold = rel_ratio * median_len

        # Candidates: necks short by both criteria, NOT linking
        # different primary regions, NOT self-loops.
        candidates: list[tuple[float, int]] = []
        for nid, n in necks_by_id.items():
            if n.body_a == n.body_b:
                continue
            short_abs = n.length_mm < abs_floor_mm
            short_rel = n.length_mm < rel_threshold
            if not (short_abs or short_rel):
                continue
            ra = regions.get(n.body_a, set()) & set(PRIMARY_REGION_NAMES)
            rb = regions.get(n.body_b, set()) & set(PRIMARY_REGION_NAMES)
            if ra and rb and ra != rb:
                continue
            candidates.append((n.length_mm, nid))

        if not candidates:
            break

        candidates.sort()
        _, merge_nid = candidates[0]
        neck = necks_by_id.pop(merge_nid)
        a_id, b_id = neck.body_a, neck.body_b
        body_a = bodies_by_id[a_id]
        body_b = bodies_by_id[b_id]

        # Union polygons (keep largest piece if union yields a MultiPolygon).
        merged_poly = unary_union([body_a.polygon, body_b.polygon])
        parts = _geoms(merged_poly)
        if not parts:
            # Pathological — abort merge for this pair.
            continue
        new_poly = max(parts, key=lambda p: p.area)
        keep_id = a_id  # arbitrary; reuse smaller id for stability
        drop_id = b_id
        merged_body = RigidBody(
            id=keep_id,
            polygon=new_poly,
            is_ground=body_a.is_ground or body_b.is_ground,
            is_output=body_a.is_output or body_b.is_output,
        )
        bodies_by_id[keep_id] = merged_body
        del bodies_by_id[drop_id]
        regions[keep_id] = regions.get(a_id, set()) | regions.get(b_id, set())
        regions.pop(drop_id, None)

        # Re-route all necks that referenced drop_id to keep_id; drop self-loops.
        stale_ids: list[int] = []
        for nid, n in list(necks_by_id.items()):
            new_a = keep_id if n.body_a == drop_id else n.body_a
            new_b = keep_id if n.body_b == drop_id else n.body_b
            if new_a == new_b:
                stale_ids.append(nid)
                continue
            if (new_a, new_b) != (n.body_a, n.body_b):
                necks_by_id[nid] = FlexureNeck(
                    id=n.id, body_a=new_a, body_b=new_b,
                    length_mm=n.length_mm, width_mm=n.width_mm,
                    thickness_mm=n.thickness_mm, angle_deg=n.angle_deg,
                    polygon=n.polygon,
                )
        for nid in stale_ids:
            del necks_by_id[nid]

    return MechanismGraph(
        bodies=list(bodies_by_id.values()),
        necks=list(necks_by_id.values()),
    )


def is_kinematically_connected(graph: MechanismGraph) -> bool:
    """Return True iff there is a path from any GROUND body to any OUTPUT body
    through the flexure-neck graph.

    A flexure that doesn't connect input to output through compliant elements
    isn't a mechanism — it's two independent fixtures that happen to share a plate.
    """
    if not graph.bodies or not graph.necks:
        return False
    ground_ids = {b.id for b in graph.bodies if b.is_ground}
    output_ids = {b.id for b in graph.bodies if b.is_output}
    if not ground_ids or not output_ids:
        return False
    # BFS from any ground body, edges = necks
    adj: dict[int, list[int]] = {}
    for n in graph.necks:
        adj.setdefault(n.body_a, []).append(n.body_b)
        adj.setdefault(n.body_b, []).append(n.body_a)
    visited: set[int] = set()
    stack = list(ground_ids)
    while stack:
        b = stack.pop()
        if b in visited:
            continue
        visited.add(b)
        if b in output_ids:
            return True
        stack.extend(adj.get(b, []))
    return False


def parse_topology(
    plate_polygon: Polygon,
    spec,
    merge_short_neck_artefacts: bool = True,
) -> MechanismGraph:
    """Identify rigid bodies and flexure necks in a plate polygon.

    Uses a distance-transform / medial-axis approach to detect narrow flexure
    necks *within* a connected polygon.  This correctly handles real GA output
    where residual curved material at slot caps keeps the polygon connected
    even though it has obvious narrow blades.

    Parameters
    ----------
    plate_polygon:
        The final-shape plate polygon (output of ``realize_candidate``).
    spec:
        A ``Spec`` instance.  Uses ``spec.fab.min_web_thickness`` for the neck
        detection threshold and ``spec.plate.thickness`` for the out-of-plane
        neck depth.

    Returns
    -------
    MechanismGraph
        A graph of ``RigidBody`` nodes connected by ``FlexureNeck`` edges.
        Bodies are labelled ground/output when the spec's region centroids can
        be matched.
    """
    from flexure_designer.geometry import region_polygon  # avoid circular import

    min_web = spec.fab.min_web_thickness
    plate_area = plate_polygon.area

    # ------------------------------------------------------------------
    # Step 1: Rasterize
    # ------------------------------------------------------------------
    mask, xs, ys = _rasterize_polygon(plate_polygon, RASTER_RESOLUTION)
    total_pixels = int(mask.sum())

    if total_pixels == 0:
        body = RigidBody(id=0, polygon=plate_polygon)
        return MechanismGraph(bodies=[body], necks=[])

    # ------------------------------------------------------------------
    # Step 2: Distance transform
    # ------------------------------------------------------------------
    dt = ndi.distance_transform_edt(mask)

    # ------------------------------------------------------------------
    # Step 3: Approximate medial axis (local maxima of DT within 5×5 window)
    # ------------------------------------------------------------------
    local_max_dt = maximum_filter(dt, size=5)
    medial = (dt == local_max_dt) & mask

    # ------------------------------------------------------------------
    # Step 4: Neck detection on the medial axis (relative + fab floor)
    #
    # Primary signal (relative): a medial pixel is a neck if its DT is
    # smaller than ``NECK_RATIO * body_dt``, where ``body_dt`` is the p75
    # of DT across "body-medial" pixels (medial pixels above the
    # ``BODY_DT_FLOOR_MULT * min_web`` floor).  This scales with plate
    # geometry so the parser doesn't depend on fab parameters for its
    # primary classification.
    #
    # Lower bound (fab floor): a medial pixel whose DT-derived diameter is
    # below ``min_web * NECK_DT_MULT`` is *also* a neck regardless of the
    # body comparison.  The fab floor catches features near ``min_web``
    # that the relative criterion would miss when bodies happen to be
    # thin.  Half-pixel slack on the comparison preserves the previous
    # behaviour where rasterisation overshoot puts a 2.0 mm blade's DT
    # exactly on the threshold.
    #
    # Body-medial extraction can fail on degenerate inputs (plates that
    # are themselves one thin blade); the relative signal is unavailable
    # in that case and the fab floor is the sole criterion.
    # ------------------------------------------------------------------
    body_dt_floor_px = (BODY_DT_FLOOR_MULT * min_web) / (2.0 * RASTER_RESOLUTION)
    body_medial_candidates = medial & (dt > body_dt_floor_px)
    body_dt: float | None = None
    if body_medial_candidates.any():
        body_dts_arr = dt[body_medial_candidates]
        if body_dts_arr.size > 0:
            body_dt = float(np.percentile(body_dts_arr, BODY_DT_PERCENTILE))

    fab_floor_px = (min_web * NECK_DT_MULT) / (2.0 * RASTER_RESOLUTION)
    is_neck_fab = dt < fab_floor_px + 0.5
    if body_dt is not None and body_dt > 0.0:
        is_neck_relative = dt < (NECK_RATIO * body_dt)
        neck_medial = medial & (is_neck_relative | is_neck_fab)
    else:
        neck_medial = medial & is_neck_fab

    # ------------------------------------------------------------------
    # Step 5: Expand neck skeleton pixels to cover full neck material.
    # Dilation radius is the larger of:
    #   - ``fab_floor_px`` (preserves the historical body-trimming
    #     behaviour: bodies are eroded back from the neck region by a
    #     min_web-scaled radius, so the residual neck polygon has
    #     consistent width regardless of how the medial axis happens to
    #     lie within the blade), and
    #   - ``max(dt[neck_medial])`` (handles the relative-threshold case
    #     where blades are much thicker than ``min_web``: without this
    #     the dilation wouldn't span the full blade cross-section and
    #     the wide-blade large-plate scaling case would fail to separate
    #     bodies).
    # ------------------------------------------------------------------
    if neck_medial.any():
        max_admitted_dt = float(dt[neck_medial].max())
    else:
        max_admitted_dt = fab_floor_px
    dilation_radius_px = max(fab_floor_px, max_admitted_dt)
    dil_iters = max(1, int(np.ceil(dilation_radius_px)))
    neck_mat = ndi.binary_dilation(neck_medial, iterations=dil_iters) & mask

    # ------------------------------------------------------------------
    # Step 6: Rigid body = mask minus neck material; connected components
    # ------------------------------------------------------------------
    rigid_mat = mask & ~neck_mat
    labeled_r, n_bodies_raw = ndi.label(rigid_mat)

    if n_bodies_raw == 0:
        # Entire polygon is neck material — degenerate; return single body
        body = RigidBody(id=0, polygon=plate_polygon)
        return MechanismGraph(bodies=[body], necks=[])

    # ------------------------------------------------------------------
    # Step 6b: Reconstruct neck material as a (possibly multi-component)
    # Shapely geometry so we can subtract it from each body's convex-hull-
    # recovered polygon below. Without this, a body's convex hull engulfs
    # the neck region (neck material is plate material adjacent to the body)
    # and the residual plate-minus-bodies is empty → 0 necks detected.
    # We process each neck connected component separately so distinct necks
    # don't get merged through a single convex hull.
    # ------------------------------------------------------------------
    if neck_mat.any():
        labeled_n, n_neck_comps = ndi.label(neck_mat)
        neck_polys: list[Polygon] = []
        for j in range(1, n_neck_comps + 1):
            comp_mask = labeled_n == j
            comp_poly = _pixels_to_polygon(
                comp_mask, xs, ys, RASTER_RESOLUTION, plate_polygon
            )
            if not comp_poly.is_empty:
                neck_polys.append(comp_poly)
        neck_world_poly = unary_union(neck_polys) if neck_polys else Polygon()
    else:
        neck_world_poly = Polygon()

    # ------------------------------------------------------------------
    # Step 7: Convert rigid pixel clusters to Shapely polygons
    # ------------------------------------------------------------------
    bodies: list[RigidBody] = []
    for i in range(1, n_bodies_raw + 1):
        body_mask = labeled_r == i
        body_poly = _pixels_to_polygon(body_mask, xs, ys, RASTER_RESOLUTION, plate_polygon)
        # Subtract neck material so bodies don't claim regions that the
        # convex-hull recovery accidentally included.
        if not neck_world_poly.is_empty:
            body_poly = body_poly.difference(neck_world_poly)
            if hasattr(body_poly, "geoms"):
                # difference may yield MultiPolygon — keep largest piece
                parts = [g for g in body_poly.geoms if isinstance(g, Polygon)]
                if parts:
                    body_poly = max(parts, key=lambda p: p.area)
        if body_poly.is_empty or body_poly.area < plate_area * 0.001:
            continue
        bodies.append(RigidBody(id=len(bodies), polygon=body_poly))

    if not bodies:
        body = RigidBody(id=0, polygon=plate_polygon)
        return MechanismGraph(bodies=[body], necks=[])

    # ------------------------------------------------------------------
    # Step 8: Label ground and output bodies
    # ------------------------------------------------------------------
    try:
        ground_centroid = region_polygon(spec, "fixed_mount").centroid
        output_centroid = region_polygon(spec, "moving_platform").centroid

        ground_id = min(
            (b.id for b in bodies),
            key=lambda bid: bodies[bid].polygon.centroid.distance(ground_centroid),
        )
        output_id = min(
            (b.id for b in bodies),
            key=lambda bid: bodies[bid].polygon.centroid.distance(output_centroid),
        )
        for b in bodies:
            if b.id == ground_id:
                b.is_ground = True
            if b.id == output_id:
                b.is_output = True
    except Exception:
        # Spec may not have regions in testing — skip labelling gracefully
        pass

    # ------------------------------------------------------------------
    # Step 9: Neck polygons = residual after removing rigid bodies
    # ------------------------------------------------------------------
    union_bodies = unary_union([b.polygon for b in bodies])
    residual = plate_polygon.difference(union_bodies)

    min_neck_area = plate_area * MIN_NECK_AREA_FRACTION
    neck_polys_raw = [p for p in _geoms(residual) if p.area >= min_neck_area]

    if not neck_polys_raw:
        return MechanismGraph(bodies=bodies, necks=[])

    # ------------------------------------------------------------------
    # Step 10: Characterise each neck; filter by body connectivity
    # ------------------------------------------------------------------
    thickness_mm = float(spec.plate.thickness)
    necks: list[FlexureNeck] = []

    for j, neck_poly in enumerate(neck_polys_raw):
        connected_ids = _neck_body_connections(neck_poly, bodies)

        # We need exactly 2 connected bodies for a valid neck.
        if len(connected_ids) < 2:
            continue

        body_a, body_b = connected_ids[0], connected_ids[1]
        _bbox_length, _bbox_width, angle_deg = _oriented_bbox_dims(neck_poly)
        # Width via the medial-axis throat distance — the OBB short side is
        # inflated by the convex-hull + buffer reconstruction in
        # ``_pixels_to_polygon`` and gives ~3× the true blade width on the
        # parallel-blade fixture, see references/PRBM_RCA.md.
        width_mm = _neck_min_throat_width(neck_poly)
        # Length via the medial axis bounding-box diagonal — same buffer
        # inflation issue. PRBM compliance scales as L³ so even a 5% length
        # error becomes a 16% compliance error.
        length_mm = _neck_medial_length(neck_poly)

        necks.append(
            FlexureNeck(
                id=j,
                body_a=body_a,
                body_b=body_b,
                length_mm=float(length_mm),
                width_mm=float(width_mm),
                thickness_mm=thickness_mm,
                angle_deg=float(angle_deg),
                polygon=neck_poly,
            )
        )

    graph = MechanismGraph(bodies=bodies, necks=necks)

    # ------------------------------------------------------------------
    # Step 11: Short-neck body merging (Phase 2 #11 follow-up)
    #
    # The medial-axis algorithm fragments mechanisms whose flexure-arm
    # shafts are wider than the surrounding rigid bodies (most prominent
    # on the bridge-amplifier V-arms): the wider shaft is classified as
    # body, and the *junctions* between shaft and adjacent material end
    # up as short artefactual necks. Coalesce body pairs joined by such
    # short necks unless they host different primary spec regions.
    # ------------------------------------------------------------------
    if merge_short_neck_artefacts and len(graph.bodies) > 1 and graph.necks:
        try:
            body_regions = _build_body_regions(graph, spec)
        except Exception:
            body_regions = None
        # Reclassify high-aspect non-region-hosting strip-bodies as flexure
        # necks BEFORE the merge step would otherwise absorb them. See
        # ``reclassify_strip_bodies`` and the X-cutout experiment log.
        graph = reclassify_strip_bodies(
            graph, body_regions=body_regions, plate_area=plate_area
        )
        # Re-derive body_regions if the reclassification changed bodies (so
        # the merge step sees a consistent picture). Cheap; idempotent.
        if body_regions is not None:
            try:
                body_regions = _build_body_regions(graph, spec)
            except Exception:
                pass
        graph = merge_short_necks(graph, body_regions=body_regions)

    return graph
