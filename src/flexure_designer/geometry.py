"""Geometry helpers built on shapely.

Plate outline, region polygons, fixed-hole polygons, and the *design domain*
(the area where the GA may place cuts).
"""

from __future__ import annotations

from typing import Literal

from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from flexure_designer.spec import (
    ActuatorAllowedArea,
    ActuatorPad,
    FixedMount,
    MovingPlatform,
    Spec,
)

RegionName = Literal[
    "fixed_mount", "moving_platform", "actuator_pad", "actuator_allowed_area"
]


def plate_polygon(spec: Spec) -> Polygon:
    """Return the plate outline as a shapely Polygon."""
    return Polygon(spec.plate.outline)


def _region_to_polygon(
    r: FixedMount | MovingPlatform | ActuatorPad | ActuatorAllowedArea,
) -> Polygon:
    if r.shape == "rectangle":
        assert r.xy is not None and r.size is not None
        x, y = r.xy
        w, h = r.size
        return box(x, y, x + w, y + h)
    if r.shape == "circle":
        assert r.center is not None and r.radius is not None
        return Point(*r.center).buffer(r.radius)
    raise ValueError(f"unknown region shape: {r.shape}")


def region_polygon(spec: Spec, name: RegionName) -> Polygon:
    return _region_to_polygon(getattr(spec.regions, name))


def fixed_hole_polygons(spec: Spec) -> list[Polygon]:
    return [Point(*h.center).buffer(h.radius) for h in spec.fixed_holes]


def design_domain(spec: Spec) -> Polygon:
    """The area inside the plate where the GA may place cuts.

    = plate - fixed_mount - moving_platform - actuator_pad - fixed_holes
    (note: actuator_allowed_area is not a keep-out; it is only a placement guide)

    When ``spec.fab.use_end_stops`` is true, end-stop bumper rectangles are
    also keep-outs so that GA-evolved cuts can't slice the bumper in half.
    """
    plate = plate_polygon(spec)
    keep_outs = [
        region_polygon(spec, "fixed_mount"),
        region_polygon(spec, "moving_platform"),
        region_polygon(spec, "actuator_pad"),
    ]
    keep_outs.extend(fixed_hole_polygons(spec))
    if getattr(spec.fab, "use_end_stops", False) and spec.regions.end_stops:
        from shapely.geometry import box as _box

        for region in spec.regions.end_stops:
            bx, by = region.bumper_xy
            bw, bh = region.bumper_size
            keep_outs.append(_box(bx, by, bx + bw, by + bh))
    excluded = unary_union(keep_outs)
    return plate.difference(excluded)


def realize_candidate(candidate, spec: Spec) -> Polygon:
    """Apply a candidate's cuts to the plate while preserving the keep-out regions.

    Every cut is intersected with the design domain (plate minus all keep-out
    regions) before being subtracted, so the fixed mount, moving platform,
    actuator pad, and fixed holes remain solid no matter what cuts the GA
    proposes. This is the function production code (FE solver, exporters,
    rendering) should use; ``apply_cuts`` is the lower-level primitive that
    skips this clipping (kept for testing).
    """
    from flexure_designer.encoding import (  # avoid cycle
        EndStop,
        expand_compound_cuts,
        mirror_cuts,
    )

    plate = plate_polygon(spec)
    domain = design_domain(spec)

    cuts = list(candidate.cuts)

    # --- Phase 3 #15 hookup --------------------------------------------------
    # End-stops belong to the *spec*, not the candidate (they're a designed
    # mechanical safety feature, not something the GA evolves). Inject them
    # here so every realisation path — FEA, parser, exporters, polish — picks
    # them up uniformly. Trade-off: candidate.cuts as serialized to JSON does
    # NOT include end-stops, which is intentional — re-loading a candidate
    # against a different spec applies that spec's end-stops, not the
    # original's. Mutation/crossover operators (in optimizer.py) therefore
    # don't need to be aware of end-stops; the cuts list they act on is
    # end-stop-free.
    if getattr(spec.fab, "use_end_stops", False) and spec.regions.end_stops:
        es_cut_width = spec.fab.end_stop_cut_width_mm
        if es_cut_width is None:
            es_cut_width = max(2.0 * spec.fab.min_cut_radius, 0.4)
        for region in spec.regions.end_stops:
            cuts.append(
                EndStop(
                    anchor_xy=region.anchor_xy,
                    bumper_xy=region.bumper_xy,
                    bumper_size=region.bumper_size,
                    cut_width_mm=es_cut_width,
                )
            )
    # ------------------------------------------------------------------------

    if spec.symmetry is not None:
        if spec.symmetry.mirror_axis == "y":
            assert spec.symmetry.at_x is not None
            cuts = cuts + mirror_cuts(cuts, axis="y", at=spec.symmetry.at_x)
        else:
            assert spec.symmetry.at_y is not None
            cuts = cuts + mirror_cuts(cuts, axis="x", at=spec.symmetry.at_y)

    # Expand any compound cuts (e.g. EndStop -> 3 Slots) into primitives.
    primitive_cuts = expand_compound_cuts(cuts)

    # Clip each cut to the design domain so it can't damage keep-out regions.
    clipped_cut_geoms = []
    for c in primitive_cuts:
        clipped = c.to_polygon().intersection(domain)
        if not clipped.is_empty:
            clipped_cut_geoms.append(clipped)

    result = (
        plate if not clipped_cut_geoms else plate.difference(unary_union(clipped_cut_geoms))
    )

    # Keep only the largest connected piece (junk corners drop out).
    if hasattr(result, "geoms"):
        polys = [g for g in result.geoms if isinstance(g, Polygon)]
        if not polys:
            return result
        polys.sort(key=lambda p: p.area, reverse=True)
        result = polys[0]

    # Sliver / micro-edge cleanup + corner rounding. Slots and Holes use 64
    # quad_segs each, so a candidate with many overlapping circular caps
    # produces a polygon whose boundary has hundreds of edges shorter than
    # 0.01 mm. gmsh nominally accepts these but its 2D mesher silently aborts
    # when boundary edge sizes are orders of magnitude below
    # ``Mesh.MeshSizeMin``. ``simplify`` collapses those micro-edges; the
    # subsequent ``buffer(-eps).buffer(+eps)`` morphological opening rounds
    # the remaining sharp polygon corners. The corner rounding is critical
    # because sharp vertices in a CST mesh produce a stress singularity
    # (peak_stress blowing up to 10000+ MPa on bridge-amplifier geometry).
    if isinstance(result, Polygon) and not result.is_empty:
        # Step 1: simplify to collapse micro-edges. ``buffer(0)`` heals any
        # self-touching boundary that simplify might create.
        simp = result.simplify(0.05, preserve_topology=True).buffer(0)
        if hasattr(simp, "geoms"):
            spolys = [g for g in simp.geoms if isinstance(g, Polygon)]
            if spolys:
                spolys.sort(key=lambda p: p.area, reverse=True)
                simp = spolys[0]
        # Adopt simplify only if area is preserved within 1 % and result is
        # still a valid Polygon — otherwise stick with the unmodified result
        # (still better than crashing gmsh).
        if (
            isinstance(simp, Polygon)
            and not simp.is_empty
            and simp.is_valid
            and abs(simp.area - result.area) / max(result.area, 1e-9) < 0.01
        ):
            result = simp

        # Step 2: round sharp corners via morphological opening. Use a small
        # eps (well below ``min_cut_radius``) to avoid eroding genuine small
        # features. ``join_style=1`` = round, ``quad_segs=8`` = ~8 segments
        # per quarter circle. Stress is largely insensitive to eps in this
        # range — the singularity dies as soon as vertices have *any* finite
        # radius.
        eps = min(0.05, max(spec.fab.min_cut_radius / 2, 0.01))
        rounded = result.buffer(-eps, join_style=1, quad_segs=8).buffer(
            eps, join_style=1, quad_segs=8
        )
        # Buffer-shrink-then-expand can split a connected polygon at narrow
        # webs — keep the largest piece.
        if hasattr(rounded, "geoms"):
            rpolys = [g for g in rounded.geoms if isinstance(g, Polygon)]
            if rpolys:
                rpolys.sort(key=lambda p: p.area, reverse=True)
                rounded = rpolys[0]
        # Adopt rounding if it preserves at least 80 % of the area and stays
        # a valid Polygon — otherwise fall back to the simplify-only result.
        if (
            isinstance(rounded, Polygon)
            and not rounded.is_empty
            and rounded.is_valid
            and rounded.area / max(result.area, 1e-9) >= 0.80
        ):
            result = rounded
    return result
