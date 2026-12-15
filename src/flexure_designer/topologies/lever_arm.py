"""Lever-arm topology seeder.

A single rigid lever pivoted at one end via a notch hinge (small pair of
opposed circular cuts) and driven at a second point.  The lever converts an
input force/displacement near the pivot to an amplified (or de-amplified)
output at the far end.

Cut-set layout (for the toy 80 × 80 mm plate, horizontal lever at mid-height):

    ┌──────────────────────────────────────────────┐
    │            moving platform                   │
    ├──────────────────────────────────────────────┤
    │  ○ ○  ←notch hinge (pivot end)               │  ← lever beam at mid-height
    │                       ● ← actuator contact   │
    ├──────────────────────────────────────────────┤
    │            fixed mount (anchor)              │
    └──────────────────────────────────────────────┘

Two large slot cuts above and below a thin horizontal beam isolate the lever.
A notch hinge (pair of small Hole cuts) at the pivot end provides the
compliant joint.  The mechanical advantage is:

    MA = input_arm / output_arm  ≈  ``mechanical_advantage`` parameter.

Reference: Howell et al., *Handbook of Compliant Mechanisms*, Chapter 5.
"""

from __future__ import annotations

import math

from flexure_designer.encoding import Candidate, Cut, Hole, Slot
from flexure_designer.spec import Spec


def seed(
    spec: Spec,
    rng_seed: int = 0,
    mechanical_advantage: float = 2.0,
) -> Candidate:
    """Produce a lever-arm cut-set.

    Parameters
    ----------
    spec:
        Loaded and validated flexure spec.
    rng_seed:
        Ignored (deterministic topology), kept for registry uniformity.
    mechanical_advantage:
        Desired input_arm / output_arm ratio.  Typical values: 2–4.
        The pivot is placed so that output_arm = plate_half_width / MA.

    Returns
    -------
    Candidate with:
      * 1 horizontal clearance slot above the lever beam (separates lever from
        moving platform).
      * 1 horizontal clearance slot below the lever beam (separates lever from
        fixed mount).
      * 2 small Hole cuts forming the notch hinge at the pivot end.
    """
    from flexure_designer.geometry import region_polygon

    plate = spec.plate
    minx = min(p[0] for p in plate.outline)
    maxx = max(p[0] for p in plate.outline)
    miny = min(p[1] for p in plate.outline)
    maxy = max(p[1] for p in plate.outline)
    plate_w = maxx - minx
    plate_h = maxy - miny

    anchor = region_polygon(spec, "fixed_mount")
    platform = region_polygon(spec, "moving_platform")
    flex_y_min = anchor.bounds[3]   # top of anchor / bottom of flex zone
    flex_y_max = platform.bounds[1] # bottom of platform / top of flex zone
    flex_h = flex_y_max - flex_y_min

    # Lever beam: horizontal stripe at the middle of the flex zone.
    beam_thickness = max(spec.fab.min_web_thickness * 3.0, 3.0)
    beam_cy = (flex_y_min + flex_y_max) / 2.0

    # Clearance slots above and below the beam.
    gap = max(spec.fab.min_web_thickness, spec.fab.min_cut_radius * 2.0)
    slot_h_above = (flex_y_max - (beam_cy + beam_thickness / 2.0)) - gap
    slot_h_below = ((beam_cy - beam_thickness / 2.0) - flex_y_min) - gap
    slot_h_above = max(gap, slot_h_above)
    slot_h_below = max(gap, slot_h_below)

    # Lever spans from left plate edge to right plate edge (full width).
    lever_cx = (minx + maxx) / 2.0
    lever_len = plate_w

    # Slot above the beam (between beam top and platform bottom).
    above_cy = beam_cy + beam_thickness / 2.0 + slot_h_above / 2.0 + gap / 2.0
    # Slot below the beam (between anchor top and beam bottom).
    below_cy = beam_cy - beam_thickness / 2.0 - slot_h_below / 2.0 - gap / 2.0

    # Notch hinge: two small holes straddling the beam at the pivot end.
    # Pivot is near the left end (mirror axis side) for a right-half seeder.
    # Distance from left plate edge to pivot: mechanical_advantage × output_arm.
    # We place output_arm = plate_w / (2 * MA) so pivot is at ~plate_w/(2*MA) from left.
    ma = max(1.0, mechanical_advantage)
    output_arm = plate_w / (2.0 * ma)
    pivot_x = minx + output_arm
    notch_r = max(spec.fab.min_cut_radius, spec.fab.min_web_thickness * 0.5)
    notch_offset = beam_thickness / 2.0 + notch_r * 0.5

    cuts: list[Cut] = [
        # Clearing slot above the beam
        Slot(
            center=(lever_cx, above_cy),
            length=lever_len,
            width=slot_h_above,
            angle_deg=0.0,
        ),
        # Clearing slot below the beam
        Slot(
            center=(lever_cx, below_cy),
            length=lever_len,
            width=slot_h_below,
            angle_deg=0.0,
        ),
        # Notch hinge: upper notch hole
        Hole(
            center=(pivot_x, beam_cy + notch_offset),
            radius=notch_r,
        ),
        # Notch hinge: lower notch hole
        Hole(
            center=(pivot_x, beam_cy - notch_offset),
            radius=notch_r,
        ),
    ]
    return Candidate(cuts=cuts)
