"""Generate motion-port options when only stock and performance are fixed."""

from __future__ import annotations

from flexure_designer_gen3.builder.point_layout import Point
from flexure_designer_gen3.builder.studio import Targets
from flexure_designer_gen3.builder.synthesis import MotionRequest, optimize_many


def motion_options(targets: Targets) -> list[MotionRequest]:
    """Sample ports in the local Y-travel frame, then rotate onto the plate.

    The frame occupies 11 mm at each edge. Allow another 2 mm at free ends.
    The input pivot extends 6 mm behind the input. A folded second pivot
    extends 4 mm beyond the output. A straight lever can use that space.
    """
    across, along = targets.width, targets.height
    if targets.axis == "x":
        across, along = along, across
    width = across - 26
    options = {}

    def point(u, v):
        x, y = (u, v) if targets.axis == "y" else (v, across - u)
        return Point(x=round(x, 4), y=round(y, 4))

    def add(u_in, v_in, u_out, v_out):
        drive, output = point(u_in, v_in), point(u_out, v_out)
        options[drive, output] = MotionRequest(**targets.model_dump(), input=drive, output=output)

    if targets.ratio == 1:
        if width < 12 or along < 33:
            raise ValueError(
                "A guide needs more space around its blades and supports. Enlarge the plate."
            )
        # Leave room for return blades behind the moving platform.
        reach = min(26, width * 0.35)
        offset = min(32, width - reach)
        for center in (along / 2, along / 2 + min(6, (along - 33) / 4)):
            add(13 + offset, center, 13 + offset + reach, center)
            add(across - 13 - offset, center, across - 13 - offset - reach, center)
    else:
        if width < 15 or along <= 35:
            raise ValueError("Leave more space for the two levers, their pivots and the frame.")
        # Same-side ports allow a folded return. Sample both sides so that
        # asymmetric hole patterns can rule out one mounting arrangement.
        separation = min(15, along - 32)
        if separation > 5:
            start = max(17, (along - separation + 1) / 2)
            for edge, sign in ((13, 1), (across - 13, -1)):
                for fraction in (0.25, 0.15):
                    add(edge + sign * width * fraction, start, edge, start + separation)
        # Opposite-side ports also allow straight cascades, including in
        # shorter stock where the far hinge would fall outside the frame.
        separation = min(15, along - 30)
        start = (along - separation + 4) / 2
        add(13, start, across - 13, start + separation)
        add(across - 13, start, 13, start + separation)
    return list(options.values())


def design(targets: Targets) -> dict:
    return optimize_many(motion_options(targets))
