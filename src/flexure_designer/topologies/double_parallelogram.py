"""Double-parallelogram topology seeder.

Two parallel-blade four-bars stacked in series with an intermediate floating
mass between them.  The second stage cancels the parasitic-Y (arc) motion of
the first stage, giving near-ideal straight-line translation.

Cut-set layout (vertical orientation, X-translation DOF):

    ┌────────────────────────────────────────────┐
    │          moving platform (top)             │
    ├──────┬─────────────────────────┬───────────┤
    │      │      blade pair 2       │           │
    │ cut3 │                         │ cut4      │
    │      │   floating mass body    │           │
    │ cut1 │                         │ cut2      │
    │      │      blade pair 1       │           │
    ├──────┴─────────────────────────┴───────────┤
    │          anchor (bottom)                   │
    └────────────────────────────────────────────┘

Four long vertical slots divide the plate into five horizontal bands:

    anchor | blade-pair-1 | floating-mass | blade-pair-2 | platform

Each blade pair is defined by two vertical slots (inner + outer) on the
right half of the plate.  With y-symmetry mirroring, this gives four slots
per pair — but since both pairs share the same x-positions, the inner and
outer cuts are shared, and only the Y extents differ.

We emit 4 Slot cuts:
    cut1 (inner, lower blade zone)  — spans anchor_top .. floating_mass_top
    cut2 (outer, lower blade zone)  — same Y span as cut1
    cut3 (inner, upper blade zone)  — spans floating_mass_bottom .. platform_bottom
    cut4 (outer, upper blade zone)  — same Y span as cut3

The floating mass occupies the middle third of the flex zone.

Reference: Howell et al., *Handbook of Compliant Mechanisms*, Chapter 3;
           Awtar & Slocum (2007), "Constraint-based design of parallel kinematic
           XY flexure mechanisms."
"""

from __future__ import annotations

import math

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.spec import Spec


def seed(
    spec: Spec,
    rng_seed: int = 0,
    floating_mass_height: float | None = None,
) -> Candidate:
    """Produce a double-parallelogram cut-set.

    Parameters
    ----------
    spec:
        Loaded and validated flexure spec.
    rng_seed:
        Ignored (deterministic topology), kept for registry uniformity.
    floating_mass_height:
        Height (mm) of the intermediate floating mass body.  Defaults to
        one-third of the total flex zone height.

    Returns
    -------
    Candidate with 4 vertical Slot cuts (2 per blade pair × 2 pairs).
    With y-symmetry mirroring this produces 8 slots total — 4 slots per
    half-plate — leaving two thin vertical blades in each pair.
    """
    from flexure_designer.geometry import region_polygon

    plate = spec.plate
    minx = min(p[0] for p in plate.outline)
    maxx = max(p[0] for p in plate.outline)

    if spec.symmetry and spec.symmetry.mirror_axis == "y" and spec.symmetry.at_x is not None:
        mirror_x = spec.symmetry.at_x
    else:
        mirror_x = (minx + maxx) / 2.0

    anchor = region_polygon(spec, "fixed_mount")
    platform = region_polygon(spec, "moving_platform")
    flex_y_min = anchor.bounds[3]    # top of anchor
    flex_y_max = platform.bounds[1]  # bottom of platform
    flex_h = flex_y_max - flex_y_min

    # Floating mass: default = middle third of the flex zone.
    fm_h = floating_mass_height if floating_mass_height is not None else flex_h / 3.0
    fm_h = max(spec.fab.min_web_thickness * 4.0, fm_h)

    # Blade zones are symmetric above and below the floating mass.
    blade_zone_h = (flex_h - fm_h) / 2.0
    blade_zone_h = max(spec.fab.min_cut_radius * 4.0, blade_zone_h)

    # Recompute if clamping shifted things.
    fm_h = flex_h - 2.0 * blade_zone_h
    fm_h = max(spec.fab.min_web_thickness * 2.0, fm_h)

    # Y boundaries
    lower_blade_y_min = flex_y_min
    lower_blade_y_max = flex_y_min + blade_zone_h
    fm_y_min = lower_blade_y_max
    fm_y_max = fm_y_min + fm_h
    upper_blade_y_min = fm_y_max
    upper_blade_y_max = flex_y_max

    # X positions — same as seed_parallel_double_blade:
    #   blade at 75% of half-plate from mirror axis to right edge.
    blade_width = max(2.0, spec.fab.min_web_thickness * 1.5)
    half_plate_width = maxx - mirror_x
    blade_x = mirror_x + 0.75 * half_plate_width

    inner_x_min = mirror_x
    inner_x_max = blade_x - blade_width / 2.0
    inner_cx = (inner_x_min + inner_x_max) / 2.0
    inner_w = max(spec.fab.min_cut_radius * 2.0, inner_x_max - inner_x_min)

    outer_x_min = blade_x + blade_width / 2.0
    outer_x_max = maxx
    outer_cx = (outer_x_min + outer_x_max) / 2.0
    outer_w = max(spec.fab.min_cut_radius * 2.0, outer_x_max - outer_x_min)

    def _vslot(cx: float, width: float, y_bot: float, y_top: float) -> Slot:
        """Vertical slot spanning y_bot..y_top centred at cx."""
        length = y_top - y_bot
        cy = (y_bot + y_top) / 2.0
        return Slot(center=(cx, cy), length=length, width=width, angle_deg=90.0)

    cuts = [
        # Lower blade pair
        _vslot(inner_cx, inner_w, lower_blade_y_min, lower_blade_y_max),
        _vslot(outer_cx, outer_w, lower_blade_y_min, lower_blade_y_max),
        # Upper blade pair
        _vslot(inner_cx, inner_w, upper_blade_y_min, upper_blade_y_max),
        _vslot(outer_cx, outer_w, upper_blade_y_min, upper_blade_y_max),
    ]
    return Candidate(cuts=cuts)
