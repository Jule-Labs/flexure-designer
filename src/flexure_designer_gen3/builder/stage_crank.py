"""Mirrored, tangentially driven bell cranks behind guided piezo seats."""

from dataclasses import replace
from itertools import pairwise
from math import cos, radians, sin

from shapely import MultiPoint

from flexure_designer_gen3.builder.stage_inclined import finish_pair
from flexure_designer_gen3.builder.stage_layout import Pattern, Stack, _Assembly
from flexure_designer_gen3.builder.stage_seat import SEAT_LENGTH, guided_seat


def geometry(s, angle, link_length, radius, inset=0.0):
    # Local X runs away from the support wall. The two axes are respectively
    # parallel and normal to the stack. The pivot lies on the normal.
    t = radians(angle)
    dx, dy = sin(t), cos(t)
    pad = s.stack_width / 2 + 0.65
    rx = 5.8 + 2.5 * dx + pad * dy - inset
    ry = 7.6 + pad * dx
    offset = s.stack_length + SEAT_LENGTH + link_length
    qx = rx + offset * dx - radius * dy
    qy = ry + offset * dy + radius * dx
    return dx, dy, pad, rx, ry, qx, qy


def output_spacing(s, p):
    """Return the distance between the two output web centerlines in mm."""
    *_, qx, _ = geometry(s, p.stack_angle, p.reach, p.split, p.inset)
    span = 2 * (qx + p.output_arm)
    return span if p.outward else s.size[0] - span


def build_crank(s, p, *, mismatch=0.0):
    if s.drive != "piezo" or p.end_web or p.rows not in (1, 2):
        raise ValueError("The paired cranks need guided piezos and one or two guide rows.")
    if not 45 <= p.stack_angle <= 75 or min(p.reach, p.seat_span) < 3 or p.split < 5:
        raise ValueError("Allow 45° to 75° and space for both drive links and pivots.")
    w, h = s.size
    c = w / 2
    dx, dy, pad, rx, ry, qx, qy = geometry(s, p.stack_angle, p.reach, p.split, p.inset)
    under = h - 6
    rail_y = h - 3
    levels = [under - 7, under - 2] if p.rows == 2 else [under - 2]
    wall = 5
    guide_tip = wall + p.guide_length
    tongue = guide_tip + 2
    if p.nested:
        # The lower blades run from the fixed wall to the free return
        # block. Shorter upper blades double back to a tongue near the rail
        # drive point, giving the applied loads a shorter path to the guides.
        levels = [under - 2 - 3 * i for i in reversed(range(2 * p.rows))]
        tongue = wall + 0.75 * p.guide_length - 2
    fixed_levels = levels[: p.rows] if p.nested else levels
    tip = qx + p.output_arm
    top = qy + 2.5
    if top > levels[0] - 2 or top + 4 > under:
        raise ValueError("Increase plate height or steepen the stack angle for the crank.")
    if tip > c - 1.8 or p.output_arm < 6 or p.guide_length < 5 or guide_tip > tip - 7:
        raise ValueError("Allow more rail width for the two output arms and guides.")
    widths = (p.guide_web, p.hinge, p.link, p.link + mismatch, p.output_web, p.coupler)
    if max(widths) > 1.4:
        raise ValueError("A blade is wider than its landing.")
    if min(widths) < s.min_web:
        raise ValueError("A blade is thinner than the requested minimum.")
    a = _Assembly(s.depth, p.web_offsets)
    a.block("base", 0, 0, w, 5)
    a.block("rail", 0, under, w, h)

    def frame_x(x, side):
        x = c - x if p.outward else x
        return x if side > 0 else w - x

    samples = [i * w / 8 for i in range(9)]
    stations = sorted(set(samples + [frame_x(x, side) for x in (tip, tongue) for side in (1, -1)]))
    for x1, x2 in zip(stations, stations[1:], strict=False):
        a.bar((x1, rail_y), (x2, rail_y), 6)
    rail = tuple(a.node((x, rail_y)) for x in samples)
    foot = ry + pad * dx + 2
    spine_levels = (0, foot, qy, *fixed_levels)
    if p.outward:
        # The two walls meet and act as one 10 mm section. Transfer each
        # half's reaction into the spine at its own attachment height.
        for lo, hi in zip(spine_levels, spine_levels[1:], strict=False):
            a.bar((c, lo), (c, hi), 2 * wall)
    stacks = []
    for label, sign in (("left", 1), ("right", -1)):
        crank = label + " crank"

        def pt(x, y, side=sign):
            return frame_x(x, side), y

        def face(u, v):
            return pt(
                rx + (u + s.stack_length) * dx - v * dy, ry + (u + s.stack_length) * dy + v * dx
            )

        def block(name, x1, y1, x2, y2):
            a.block(name, *pt(x1, y1), *pt(x2, y2))

        def beam(x1, y1, x2, y2, width, web=None):
            a.bar(pt(x1, y1), pt(x2, y2), width, web=web)

        def hull(name, points):
            a.blocks.setdefault(name, []).append(MultiPoint(points).convex_hull)

        # Both stack ends load the plate. Back the fixed seat to the base.
        start = -s.stack_length
        hull(
            "base",
            [face(start + u, v) for u in (0, -2.5) for v in (-pad, pad)]
            + [pt(rx - dx + v, 5) for v in (-2, 2)],
        )
        reaction = face(start - 1, 0)
        a.bar((reaction[0], 0), reaction, 4)
        half = s.stack_width / 2
        corners = (face(start, -half), face(0, -half), face(0, half), face(start, half))
        lo, hi = (0, c) if sign > 0 else (c, w)
        if any(not (lo <= x <= hi and 0 <= y <= h) for x, y in corners):
            raise ValueError("Each stack pocket must fit within its half of the plate.")
        guided_seat(a, face, label, pad, p, mismatch=mismatch if sign > 0 else 0, output=crank)
        axis_x = -sign * dx if p.outward else sign * dx
        stacks.append(Stack(a.node(face(1, 0)), a.node(reaction), (axis_x, dy), corners))
        # A horizontal support and diagonal gusset carry the pivot reaction
        # to the wall, leaving the space below free for the actuator.
        root = qx - 2
        brace = 0.62 * root
        block("base", 0, 0, wall, fixed_levels[-1] + 1 if p.nested else under - 1)
        block("base", 0, qy - 2.5, root, top)
        hull(
            "base",
            [pt(0, foot), pt(wall, foot), pt(brace + 2, qy - 2.5), pt(brace, top), pt(0, top)],
        )
        if p.outward:
            for y in spine_levels[1:]:
                a.bar((c, y), pt(2.5, y), wall)
        else:
            beam(2.5, 0, 2.5, foot, 5)
            beam(2.5, foot, 2.5, qy, 5)
        beam(2.5, foot, brace, qy, 6)
        beam(2.5, qy, brace, qy, 5)
        beam(brace, qy, root, qy, 5)
        beam(root, qy, qx + 2, qy, p.hinge, ("base", crank))
        end = SEAT_LENGTH + p.reach
        hull(
            crank,
            [face(end + u, v) for u in (0, 2.5) for v in (-2, 2)]
            + [pt(qx + 2, qy - 1.5), pt(qx + 2, top), pt(tip + 1.5, top), pt(tip + 1.5, top - 4)],
        )
        a.bar(pt(qx + 2, qy), face(end + 1, 0), 4)
        beam(qx + 2, qy, tip, qy, 4)
        beam(tip, qy, tip, top, 3)
        beam(tip, top, tip, under, p.output_web, (crank, "rail"))
        beam(tip, under, tip, rail_y, 3)
        rail_levels = levels[p.rows :] if p.nested else levels
        block("rail", tongue - 2, rail_levels[0] - 1, tongue + 2, under)
        guide_owner = "rail"
        if p.nested:
            guide_owner = label + " floating return"
            block(guide_owner, guide_tip, levels[0] - 1, guide_tip + 4, levels[-1] + 1)
            for y in levels:
                beam(guide_tip, y, guide_tip + 2, y, 2)
            for lo, hi in pairwise(levels):
                beam(guide_tip + 2, lo, guide_tip + 2, hi, 4)
        previous = qy
        for y in fixed_levels:
            if not p.outward:
                beam(2.5, previous, 2.5, y, 5)
            beam(2.5, y, wall, y, 2)
            beam(wall, y, guide_tip, y, p.guide_web, ("base", guide_owner))
            if not p.nested:
                beam(guide_tip, y, tongue, y, 2)
            previous = y
        if p.nested:
            for y in rail_levels:
                beam(tongue, y, tongue + 2, y, 2)
                beam(tongue + 2, y, guide_tip, y, p.guide_web, ("rail", guide_owner))
        for lo, hi in pairwise((*rail_levels, rail_y)):
            beam(tongue, lo, tongue, hi, 4)
    layout = finish_pair(a, rail, stacks, w, h, mirror_outline=not mismatch)
    x1, y1, x2, y2 = layout.polygon.bounds
    if x1 < -1e-6 or y1 < -1e-6 or x2 > w + 1e-6 or y2 > h + 1e-6:
        raise ValueError("The crank must fit within the plate envelope.")
    return layout


def seeds(s):
    """Fit the output moment arm to the gain, bounded by the other branch."""
    angles = [s.stack_angle]
    if s.orientation == "explore":
        angles.extend([50, 55, 60, 63, 65, 67, 69, 72, 75])
    w, _ = s.size
    for angle in dict.fromkeys(angles):
        if angle < 45:
            continue
        variants = [
            (8.0, 4.0, 30, 0.65, 7.0, 0.24, 1.0),
            (7.5, 3.5, 15, 0.31, 7.0, 0.30, 1.07),
            (9.0, 4.5, 27, 0.56, 6.0, 0.25, 1.04),
            (8.0, 4.0, 17, 0.35, 5.0, 0.30, 1.08),
            (10.0, 5.0, 31, 0.68, 8.0, 0.30, 1.05),
            (7.0, 3.0, 28, 0.60, 6.0, 0.24, 1.06),
        ]
        # For higher gains let the rail tongues move closer to the center.
        # Longer guides can be thicker while still permitting axial travel.
        if s.ratio < 0.45:
            for length, radius in ((37, 6.25), (39, 6.5), (42, 6.75), (45, 7)):
                variants.append((radius, 3.0, length, round(length * 0.0215, 3), 7.0, 0.20, 1.0833))
        for radius, link, guide, web, span, out_web, bias in variants:
            *_, qx, _ = geometry(s, angle, link, radius)
            limit = w / 2 - qx - 2
            arm = min(limit, radius * bias / s.ratio)
            if arm < 6:
                continue
            yield Pattern(
                "crank",
                guide,
                max(s.min_web, web),
                split=radius,
                reach=link,
                hinge=max(s.min_web, 0.35 if guide > 31 else 0.25),
                link=max(s.min_web, 0.2 if guide > 31 else 0.25),
                coupler=max(s.min_web, 0.2 if guide > 31 else 0.22),
                stack_angle=angle,
                output_arm=round(arm, 3),
                output_web=max(s.min_web, out_web),
                seat_span=span,
            )


def resize(s, p, measured, jitter=1):
    """Correct leverage without moving the fixed actuators or seat guides."""
    *_, qx, _ = geometry(s, p.stack_angle, p.reach, p.split, p.inset)
    limit = s.size[0] / 2 - qx - 1.9
    target = p.output_arm * min(1.35, max(0.7, measured / s.ratio)) * jitter
    if target > limit:
        # A longer output arm would collide with its mirror. Reducing the
        # input radius also moves the pivot inward, so recheck clearance.
        p = replace(p, split=round(max(6, p.split * limit / target), 3))
        *_, qx, _ = geometry(s, p.stack_angle, p.reach, p.split, p.inset)
        limit = s.size[0] / 2 - qx - 1.9
    return replace(p, output_arm=round(max(6, min(target, limit)), 3))
