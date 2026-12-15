"""Mirrored axial actuators between inclined seats on the base and guided rail."""

from math import acos, cos, degrees, radians, sin

from shapely import MultiPoint, Polygon, box
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_layout import Layout, Pattern, Stack, _Assembly
from flexure_designer_gen3.builder.stage_seat import SEAT_LENGTH, guided_seat
from flexure_designer_gen3.nonlinear import NonlinearModel


def _span(s):
    pad = s.stack_width / 2 + 0.65
    tip = pad + 3
    return pad, tip, tip + pad + 0.5


def seeds(s):
    pad, tip, lug = _span(s)
    angles = [s.stack_angle]
    if s.orientation == "explore":
        angles.extend([0, 15, 30, 40, 45, 50, 55, 60, 65, 70, 75])
        ideal = min(75, degrees(acos(min(1, s.ratio))))
        angles.append(round(ideal, 2))
        if s.pair_seats != "direct":
            angles.extend(round(min(75, ideal + offset), 2) for offset in (1, 2.5))
    maximum = s.size[0] / 2 - 6 - lug
    for angle in dict.fromkeys(angles):
        t = radians(angle)
        minimum = max(6, tip + (s.stack_length + 2.5) * sin(t) + pad * cos(t) + 1 - lug)
        if minimum > maximum:
            continue
        head = 11 + 2 * pad * sin(t) + s.stack_length * cos(t)
        if s.pair_seats != "direct" and angle >= 25:
            # Space for a separate slider and a bending link behind each stack.
            for length, guide, link, web in (
                (9, 0.25, 0.25, 0.65),
                (7, 0.3, 0.22, 0.74),
                (10, 0.22, 0.3, 0.72),
                (6, 0.25, 0.2, 0.62),
                (8, 0.35, 0.25, 0.8),
            ):
                extra = SEAT_LENGTH + length
                span = minimum + extra * sin(t)
                if span > maximum:
                    continue
                yield Pattern(
                    "inclined",
                    round(span + (maximum - span) * 0.25, 3),
                    max(s.min_web, web),
                    rows=1 if head + extra * cos(t) + 9 > s.size[1] - 6 else 2,
                    reach=length,
                    link=max(s.min_web, guide),
                    coupler=max(s.min_web, link),
                    stack_angle=angle,
                )
        if s.pair_seats == "guided":
            continue
        for frac, web in ((0.2, 0.5), (0.55, 0.35), (0.85, 0.55)):
            yield Pattern(
                "inclined",
                round(minimum + frac * (maximum - minimum), 3),
                max(s.min_web, web),
                rows=1 if head + 9 > s.size[1] - 6 else 2,
                stack_angle=angle,
            )


def build_inclined(s, p, *, mismatch=0.0):
    if s.drive != "piezo" or p.nested or p.end_web or not 0 <= p.stack_angle <= 75:
        raise ValueError("The pair needs two internal stacks and straight guides.")
    w, h = s.size
    c = w / 2
    a = _Assembly(s.depth, p.web_offsets)
    pad, tip, lug = _span(s)
    t = radians(p.stack_angle)
    dx, dy = sin(t), cos(t)
    # Offset the two contact faces along the stack axis. Each seat has
    # a full-width backing and a flat root on the base or crosshead.
    guided = bool(p.coupler)
    extension = SEAT_LENGTH + p.reach if guided else 0
    if guided and (
        p.reach < 3 or p.stack_angle < 25 or p.link < s.min_web or p.coupler < s.min_web
    ):
        raise ValueError("Use a steeper stack angle and leave space for the seat links.")
    stack_tip = tip + extension * dx
    bottom = stack_tip + s.stack_length * dx
    by = 5 + 3 + pad * dx
    stack_y = by + s.stack_length * dy
    ty = stack_y + extension * dy
    head = ty + pad * dx + 3
    ceiling = h - 6
    root = lug + p.guide_length
    if p.rows not in (1, 2) or p.guide_length < 5 or p.guide_web + mismatch > 1.4:
        raise ValueError("Check guide width, span and row count.")
    if root > c - 6 or bottom + pad * dy + 2.5 * dx + 0.5 > root:
        raise ValueError("Allow more plate width or reduce the stack angle or length.")
    if head + 5 > ceiling:
        raise ValueError("Allow more height, shorten the stacks or increase their angle.")
    a.block("base", 0, 0, w, 5)
    a.block("rail", 0, ceiling, w, h)
    a.block("rail", c - lug, head, c + lug, ceiling)
    samples = [(i * w / 8, h - 3) for i in range(9)]
    for start, end in zip(samples, samples[1:], strict=False):
        a.bar(start, end, 6)
    rail = tuple(a.node(pt) for pt in samples)
    levels = [ceiling - 2]
    if p.rows == 2:
        # Fix both guide elevations relative to the rail across angles.
        levels.insert(0, ceiling - 8)
        if head + 1 > levels[0]:
            raise ValueError("Allow more height for the lower guide or increase the stack angle.")
    join = head + 1.5
    if levels[0] - join < 0.5:
        join = levels[0]
    spine = sorted({join, *levels, h - 3})
    for y, Y in zip(spine, spine[1:], strict=False):
        a.bar((c, y), (c, Y), 2 * lug)
    stacks = []
    for sign in (-1, 1):

        def x(offset, side=sign):
            return c + side * offset

        def face(r, y, u, v=0):
            return (x(r + u * dy - v * dx), y + u * dx + v * dy)

        for name, r, y, direction, flat in (
            ("base", bottom, by, -1, 5),
            ("rail", tip, ty, 1, head),
        ):
            points = [face(r, y, u, v) for u in (-pad, pad) for v in (0, 2.5 * direction)]
            points.extend([(x(r - direction * 2.5 * dx + u * dy), flat) for u in (-pad, pad)])
            # At steep angles the projected back face becomes very narrow.
            # Continue a vertical stem behind the bearing into the flat root.
            points.extend((x(r - direction * dx + u), flat) for u in (-1.2, 1.2))
            a.blocks[name].append(MultiPoint(points).convex_hull)
        half = s.stack_width / 2
        corners = (
            face(bottom, by, -half),
            face(stack_tip, stack_y, -half),
            face(stack_tip, stack_y, half),
            face(bottom, by, half),
        )
        reaction = face(bottom, by, 0, -1)
        drive = face(stack_tip, stack_y, 0, 1)
        if guided:
            guided_seat(
                a,
                lambda u, v: face(stack_tip, stack_y, v, u),
                "left" if sign < 0 else "right",
                pad,
                p,
                mismatch=mismatch if sign < 0 else 0,
            )
        bearing = face(tip, ty, 0, 1)
        stem_width = max(2.4, 2 * pad * dy)
        a.bar((reaction[0], 0), reaction, stem_width)
        a.bar(bearing, (bearing[0], join), stem_width)
        a.bar((bearing[0], join), (c, join), 4)
        stacks.append(Stack(a.node(drive), a.node(reaction), (-sign * dx, dy), corners))
        a.block("base", x(root), 0, x(c), ceiling - 1)
        post = x((root + c) / 2)
        last = 0
        for gy in levels:
            a.bar((post, last), (post, gy), c - root)
            a.bar((post, gy), (x(root), gy), 2)
            a.bar(
                (x(root), gy),
                (x(lug), gy),
                p.guide_web + (mismatch if not guided and sign < 0 and not last else 0),
                web=("base", "rail"),
            )
            # Join the bottom guide at the drive stem. Its inner segment
            # already runs from that junction to the center of the rail.
            inner = bearing[0] if gy == join else c
            a.bar((x(lug), gy), (inner, gy), 2)
            last = gy
    if a.minimum < s.min_web:
        raise ValueError("A blade is thinner than the requested minimum.")
    return finish_pair(a, rail, stacks, w, h, mirror_outline=guided and not mismatch)


def finish_pair(a, rail, stacks, w, h, *, mirror_outline):
    """Validate the common monolithic plate and two actuator pockets."""
    c = w / 2
    polygon, bodies = a.shape(drives=tuple(stack.drive for stack in stacks))
    if mirror_outline:
        # The oblique unions may round a left/right landing differently
        # by a grid unit. Reproduce the nominal mirror plane exactly so the
        # plate mesher can match nodes without constraining displacement.
        half_plate = polygon.intersection(box(0, 0, c, h))
        mirror = scale(half_plate, xfact=-1, origin=(c, 0))
        paired = half_plate.union(mirror)
        if (
            not isinstance(paired, Polygon)
            or paired.boundary.hausdorff_distance(polygon.boundary) > 1e-6
        ):
            raise ValueError("Seat guides do not form a symmetric plate.")
        polygon = paired
    for stack in stacks:
        if Polygon(stack.corners).intersection(polygon).area > 1e-5:
            raise ValueError("A stack intersects the plate.")
    first = stacks[0]
    model = NonlinearModel(
        tuple(a.nodes.values()), tuple(a.elements), first.drive, rail[4], (), (), "parametric", ()
    )
    return Layout(
        model,
        rail,
        first.drive,
        first.reaction,
        polygon,
        None,
        a.minimum,
        bodies,
        drive_axis="inclined",
        actuators=tuple(stacks),
        body_parts=a.body_parts,
    )
