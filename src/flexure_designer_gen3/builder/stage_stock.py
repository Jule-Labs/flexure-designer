"""Form a slotted plate around a stage's existing load paths."""

from dataclasses import replace
from math import dist

from pydantic import BaseModel, ConfigDict, Field
from shapely import LineString, Point, Polygon, box, get_parts, union_all
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_interfaces import zones
from flexure_designer_gen3.builder.stage_layout import Layout, StageSpec

FRAME_GAP = 0.65
ROOT_RADIUS = 0.16


class StockProfile(BaseModel):
    """Dimensions for profiling the stock around the original load paths."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    radius: float = Field(ROOT_RADIUS, ge=0.13, le=0.22)
    gap: float = Field(FRAME_GAP, ge=0.45, le=1.6)
    neck_fraction: float = Field(0.15, ge=0.09, le=0.28)
    waist_floor: float = Field(0.0, ge=0, le=0.6)
    center_width: float = Field(3.35, ge=1.5, le=5)


def world_polygon(s: StageSpec, solid: Polygon) -> Polygon:
    """Map the solver's bottom-fixed plate to the drawing coordinates."""

    def points(ring):
        return [s.world(x, y) for x, y in ring.coords]

    return Polygon(points(solid.exterior), [points(hole) for hole in solid.interiors])


def _link(a, b, waist, middle, neck):
    """Build the middle of a link between two flexible end sections."""
    length = dist(a, b)
    ux, uy = ((b[i] - a[i]) / length for i in range(2))

    def point(u, v):
        return a[0] + u * ux - v * uy, a[1] + u * uy + v * ux

    ramp = min((middle - waist) * 0.42, (length - 2 * neck) * 0.25)
    top = [
        (neck, waist / 2),
        (neck + ramp, middle / 2),
        (length - neck - ramp, middle / 2),
        (length - neck, waist / 2),
    ]
    return Polygon([point(u, v) for u, v in top] + [point(u, -v) for u, v in reversed(top)])


def _check_thickened_web(a, b, waist, length, web, stock, bodies, obstacles, clearance):
    """Require both widened ends to fit their original landings."""
    nx = (a[1] - b[1]) * waist / (2 * length)
    ny = (b[0] - a[0]) * waist / (2 * length)
    owners = set()
    for x, y in (a, b):
        point = Point(x, y)
        name = min(bodies, key=lambda name: bodies[name].distance(point))
        landing = LineString([(x + nx, y + ny), (x - nx, y - ny)])
        body = bodies[name]
        if not body.buffer(1e-6).covers(landing):
            raise ValueError("A widened web would overhang its landing.")
        if body.intersection(web).area > 1e-5:
            raise ValueError("A widened web would intrude into its landing body.")
        owners.add(name)
    neighbors = [body for name, body in bodies.items() if name not in owners]
    if not stock.covers(web) or any(
        web.distance(other) < clearance for other in obstacles + neighbors
    ):
        raise ValueError("A widened web would leave insufficient clearance.")


def slotted(s: StageSpec, layout: Layout, profile: StockProfile | None = None) -> Layout:
    """Retain the seed kinematics for locating seats and exporting primitives.

    Only the plate solver can evaluate this outline. The beam elements on the
    returned layout still describe the open design.
    """
    profile = profile or StockProfile()
    gap = max(profile.gap, 1.5 * max(s.stroke, s.stroke / s.ratio))
    min_clearance = max(0.4, 2 * profile.radius + 0.005)
    w, h = s.size
    stock = box(0, 0, w, h)
    pockets = [Polygon(t.corners) for t in layout.actuators]
    if layout.stack:
        pockets.append(box(*layout.stack))
    paths = [
        (a, b, max(t, profile.waist_floor), dist(a, b), t)
        for a, b, t, _, _ in layout.web_paths(s.depth)
    ]
    excluded = zones(s)
    if layout.actuators:
        excluded += [scale(z, xfact=-1, origin=(w / 2, 0)) for z in excluded]
    solids = list(layout.bodies.values()) + pockets + excluded
    webs = [LineString([a, b]).buffer(t / 2, cap_style="flat") for a, b, t, _, _ in paths]
    widened = []
    profiles = []
    parts = []
    for i, (a, b, waist, length, original_waist) in enumerate(paths):
        other_webs = webs[:i] + webs[i + 1 :]
        if waist > original_waist:
            _check_thickened_web(
                a,
                b,
                waist,
                length,
                webs[i],
                stock,
                layout.bodies,
                pockets + excluded + other_webs,
                min_clearance,
            )
            widened.append(webs[i])
        neck = max(0.8, length * profile.neck_fraction)
        width = min(profile.center_width, length * 0.34)
        for middle in (width, 0.8 * width, 0.6 * width, 0.4 * width):
            if middle < waist * 1.25 or length - 2 * neck < 1:
                break
            piece = _link(a, b, waist, middle, neck)
            if not stock.covers(piece) or any(
                piece.distance(o) < min_clearance for o in solids + other_webs + parts
            ):
                continue
            parts.append(piece)
            profiles.append((a, b, waist, middle, neck))
            break
        if len(profiles) <= i:
            profiles.append((a, b, waist, waist, 0.0))
    # Retain only stock joined to the original stationary frame. A moat
    # follows all moving bodies, links and both actuator pockets.
    moving = [p for k, p in layout.bodies.items() if k != "base"]
    clearance = union_all(moving + pockets + webs + parts + excluded, grid_size=1e-6).buffer(
        gap, quad_segs=7
    )
    # Remove thin exterior fins and islands before joining to the fixed base.
    free = stock.difference(clearance)
    available = (
        free.buffer(-0.55, join_style="mitre").buffer(0.55, join_style="mitre").intersection(free)
    )
    base = layout.bodies["base"]
    fill = [p for p in get_parts(available) if p.intersection(base).area > 1.0]
    solid = union_all([layout.polygon, *widened, *parts, *fill], grid_size=1e-6)
    # Close internal corners only. Preserve straight rail and mounting edges.
    rounded = solid.buffer(profile.radius, quad_segs=7).buffer(-profile.radius, quad_segs=7)
    solid = solid.union(rounded)
    solid = solid.simplify(0.0006)
    if layout.actuators:
        # Keep identical left and right meshes for the paired stack solve.
        # Stock opening and arc sampling can differ between sides. Mirror
        # only when the source load paths themselves are symmetric.
        source = layout.polygon
        if source.symmetric_difference(scale(source, xfact=-1, origin=(w / 2, 0))).area > 0.001:
            raise ValueError("The paired stage needs symmetric load paths.")
        half = solid.intersection(box(0, 0, w / 2, h))
        solid = half.union(scale(half, xfact=-1, origin=(w / 2, 0))).simplify(0.000001)
    if not isinstance(solid, Polygon) or not solid.is_valid:
        raise ValueError("The slotted stage must form one connected plate.")
    if len(solid.interiors) != len(layout.polygon.interiors):
        raise ValueError("Retained stock would change the number of openings in the stage.")
    if any(solid.intersects(z) for z in excluded):
        raise ValueError("The slotted plate overlaps a keep-out.")
    for pocket in pockets:
        if pocket.intersection(solid).area > 1e-4:
            raise ValueError("Retained stock would intrude into an actuator pocket.")
    return replace(
        layout,
        polygon=solid,
        web=max(layout.web, profile.waist_floor),
        web_profiles=tuple(profiles),
    )
