"""Build lever bodies with flat landings for the stage's vertical webs."""

from math import hypot, radians, tan

from shapely import Polygon

_HALF_THICKNESS = 2.0
_TIP_HALF_LANDING = 0.7
_FULCRUM_HALF_LANDING = 1.0
_TRANSITION_LENGTH = 0.7


def add_arm(a, name, stations, angle_deg, *, cap=0.7, inner_cap=None):
    """Keep station X coordinates and add a slope relative to the fulcrum.

    The three stations are the inner tip, fulcrum and outer tip. The
    fulcrum stays fixed, and the returned values are the three center Y
    coordinates. Positive angles raise the outer tip on either side of the
    stage. Each web lands at the relevant center Y plus or minus 2 mm.
    """
    inner, fulcrum, outer = stations
    inner_cap = cap if inner_cap is None else inner_cap
    direction = 1 if outer[0] > inner[0] else -1
    if angle_deg == 0 and inner[1] == fulcrum[1] == outer[1]:
        y = fulcrum[1]
        a.block(name, inner[0] - direction * inner_cap, y - 2, outer[0] + direction * cap, y + 2)
        centers = stations
    else:
        rise = tan(radians(angle_deg))
        centers = tuple((x, y + direction * (x - fulcrum[0]) * rise) for x, y in stations)
        a.blocks.setdefault(name, []).append(_arm_polygon(centers, direction, cap, inner_cap))
    a.bar(centers[0], centers[1], 4)
    a.bar(centers[1], centers[2], 4)
    return tuple(y for _, y in centers)


def _arm_polygon(centers, direction, cap, inner_cap):
    tip_landing = max(_TIP_HALF_LANDING, cap)
    landings = (max(_TIP_HALF_LANDING, inner_cap), _FULCRUM_HALF_LANDING, tip_landing)
    # Each section stores its X, center Y, and vertical half thickness.
    x, y = centers[0]
    sections = [(x - direction * landings[0], y, _HALF_THICKNESS)]
    for (x1, y1), (x2, y2), landing1, landing2 in zip(
        centers[:-1], centers[1:], landings[:-1], landings[1:], strict=True
    ):
        span = direction * (x2 - x1)
        gap = span - landing1 - landing2
        if gap <= 0:
            raise ValueError("Insufficient lever span between the web landings.")
        slope = (y2 - y1) / span
        # A vertical section through this sloping, 4 mm strip is wider
        # than 4 mm. Taper it back to the flat web landings at both ends.
        half = _HALF_THICKNESS * hypot(1, slope)
        transition = min(_TRANSITION_LENGTH, gap / 3)
        leading = landing1 + transition
        trailing = span - landing2 - transition
        sections.extend(
            [
                (x1 + direction * landing1, y1, _HALF_THICKNESS),
                (x1 + direction * leading, y1 + slope * leading, half),
                (x1 + direction * trailing, y2 - slope * (span - trailing), half),
                (x2 - direction * landing2, y2, _HALF_THICKNESS),
            ]
        )
    x, y = centers[-1]
    sections.append((x + direction * tip_landing, y, _HALF_THICKNESS))
    top = [(x, y + half) for x, y, half in sections]
    bottom = [(x, y - half) for x, y, half in reversed(sections)]
    return Polygon(top + bottom)
