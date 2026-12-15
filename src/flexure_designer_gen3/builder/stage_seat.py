"""Guided piezo seats with a parallel blade pair and an axial transmission blade."""

from shapely import Polygon

SEAT_LENGTH = 8.5
GUIDE_SPAN = 8.0


def guided_seat(a, face, label, pad, p, *, mismatch, output="rail"):
    """Use local coordinates (axial from stack tip, transverse from center).

    Each guide is perpendicular to the stack. Its ground is a continuous
    post up from the base. The axial blade is free to bend at the rail.
    """
    seat = label + " seat"
    length = SEAT_LENGTH
    back = -pad - (p.seat_span or GUIDE_SPAN)
    start, stop = 1.5, length - 1.5
    feet = [face(u, back) for u in (0, length)]
    if min(y for _, y in feet) < 6:
        raise ValueError("Too little height below the stack for the seat guides.")
    a.blocks["base"].append(Polygon([*feet, (feet[1][0], 5), (feet[0][0], 5)]))
    a.blocks[seat] = [Polygon([face(0, -pad), face(0, pad), face(length, pad), face(length, -pad)])]
    for u in (start, stop):
        x, y = face(u, back)
        a.bar((x, 0), (x, y), min(4, abs(feet[1][0] - feet[0][0]) / 2))
        a.bar(
            face(u, back),
            face(u, -pad),
            p.link + (mismatch if u == start else 0),
            web=("base", seat),
        )
        a.bar(face(u, -pad), face(u, 0), 3)
    for begin, end in ((1, start), (start, stop), (stop, length)):
        a.bar(face(begin, 0), face(end, 0), 2 * pad)
    end = length + p.reach
    a.bar(face(length, 0), face(end, 0), p.coupler, web=(seat, output))
    a.bar(face(end, 0), face(end + 1, 0), 2 * pad)
