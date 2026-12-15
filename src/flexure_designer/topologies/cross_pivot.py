"""Cross-pivot topology seeder.

Two crossed leaf-springs forming a rotational hinge.  The cut-set consists of
two diagonal capsule-slots that intersect near the centroid of the design
domain.  Material left between and outside the slots forms two thin crossed
blades — the canonical small-angle rotational pivot.

Reference: Howell et al., *Handbook of Compliant Mechanisms*, Chapter 3.
"""

from __future__ import annotations

import math

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.spec import Spec


def seed(
    spec: Spec,
    rng_seed: int = 0,
    crossing_angle_deg: float = 45.0,
) -> Candidate:
    """Produce a cross-pivot cut-set.

    Parameters
    ----------
    spec:
        Loaded and validated flexure spec.
    rng_seed:
        Ignored (topology is deterministic), kept for registry uniformity.
    crossing_angle_deg:
        Half-angle of each blade from vertical.  Default 45° gives a symmetric
        X-cross (90° between blades).  Range: 15°–75°.

    Returns
    -------
    Candidate with two diagonal Slot cuts crossing at the domain centroid.
    Each slot is oriented at ±crossing_angle_deg from the vertical (90° axis)
    so the pair spans the full plate diagonal while leaving two thin crossed
    blades at the centre.
    """
    from flexure_designer.geometry import region_polygon

    plate = spec.plate
    minx = min(p[0] for p in plate.outline)
    maxx = max(p[0] for p in plate.outline)
    miny = min(p[1] for p in plate.outline)
    maxy = max(p[1] for p in plate.outline)
    plate_w = maxx - minx
    plate_h = maxy - miny

    # Centroid of the design domain (mid-plate is a good approximation; the
    # flex zone sits between anchor top and platform bottom).
    anchor = region_polygon(spec, "fixed_mount")
    platform = region_polygon(spec, "moving_platform")
    flex_y_min = anchor.bounds[3]
    flex_y_max = platform.bounds[1]
    cx = (minx + maxx) / 2.0
    cy = (flex_y_min + flex_y_max) / 2.0

    # Diagonal of the flex zone — make slots long enough to span corner-to-corner.
    half_diag = math.hypot(plate_w / 2.0, (flex_y_max - flex_y_min) / 2.0) * 1.1

    # Blade width respects fabrication minimum.
    blade_w = max(spec.fab.min_web_thickness, spec.fab.min_cut_radius * 2.0)

    # Each slot is a wide clearing cut flanking one side of the crossed blade.
    # We emit two slots per diagonal (one on each side of the blade), but
    # because realize_candidate mirrors across symmetry, two well-placed slots
    # at ±crossing_angle_deg are sufficient — the mirror provides the fourth arm.
    #
    # If the spec has y-symmetry we emit only the right-half cuts; the mirror
    # adds the left half automatically.  Without symmetry we emit both.
    angle_a = 90.0 - crossing_angle_deg   # e.g. 45° for 45° crossing
    angle_b = 90.0 + crossing_angle_deg   # e.g. 135° for 45° crossing

    # Slot width: enough to clear all material except the blade.
    # The two slots together span the full plate width minus the blade itself.
    slot_w = max(spec.fab.min_cut_radius * 2.0, blade_w * 1.5)

    cuts = [
        Slot(
            center=(cx, cy),
            length=half_diag * 2.0,
            width=slot_w,
            angle_deg=angle_a,
        ),
        Slot(
            center=(cx, cy),
            length=half_diag * 2.0,
            width=slot_w,
            angle_deg=angle_b,
        ),
    ]
    return Candidate(cuts=cuts)
