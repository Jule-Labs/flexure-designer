"""STACK_STAGES operator: serially stack one flexure stage on another's platform.

``stack_stages(base, top)`` mounts the ``top`` stage onto the MOVING PLATFORM of
the ``base`` stage (the rigid body the base's ``output`` anchor sits on) so the
top stage rides on the base's motion.  The result is a single merged
Composition with two drive inputs (one per stage) and one output (the top's),
i.e. a serial-kinematic multi-DOF stage.

This generalizes the per-case hand assembly that ``xy_stage.build_xy_stage`` /
``xytheta_stage.build_xytheta_stage`` do by wiring blades + islands by hand: it
takes any two standalone, world-grounded stages (one input + one output anchor
each, mounts that ground them) and composes them serially.

How it works (cited reuse of ``nest.py``)
-----------------------------------------
The re-rooting machinery is exactly ``nest(mode="series")``'s: an inner stage
grounds to a moving body by dropping its world ``mount`` anchors and adding one
``extra_snap_point`` to the host body at each former mount's world position
(``nest._ground_inner_to_host``).  The now-unpinned top blade ends coincide with
those snap points and merge into the host's FE node, so the top rides on the
moving platform.  We REUSE ``_namespace_inner``, ``_place_inner`` and
``_ground_inner_to_host`` verbatim.

What differs from ``nest(mode="series")`` is PLACEMENT.  ``nest`` co-locates the
inner on the host's CENTRE (translate inner ground-centroid → host centre,
rotate 180°) — correct for a compound parallelogram where the inner guide is
meant to sit inside the outer stage.  For a SERIAL STACK we instead place the
top CLEAR of the base's other members: the top is translated (no rotation) so
its mount footprint lands ON the platform body while the rest of the top's
geometry sits ``clearance_mm`` clear of every base member that is NOT the
platform.  Because ``build_guide``'s platform is intentionally small (height
4 mm), the operator GROWS the platform island to cover the top's mount
footprint plus a margin — a legitimate part of the stack operation (the
hand-built ``xy_stage`` used a deliberately tall x_stage for exactly this).

Placement: primary + obstacle-aware search
------------------------------------------
``stack_stages`` first builds the PRIMARY placement (top stacked in +y above the
base, platform grown up) and gates it.  For an x-guide base (blades below the
platform) that is clean and is returned unchanged — byte-identical to the
original operator.  When the primary gate-fails (e.g. a motion='y' base, whose
blades sit BESIDE its platform), it falls through to a deterministic
side×perpendicular-offset SEARCH (``_search_placements``): stack the top beyond a
different platform edge, shifting the mount line along that edge so it clears the
base's members, growing the platform to host it, gating every trial and returning
the first gate-clean one.  This closes ``guide[y]⊕guide[x]`` with a rectangular
placement — no L/T platform needed (validated in
``docs/experiments/2026-06-16-stack-placement-search.md``; the earlier
"needs L/T" claim was retracted).

Generality (honest scope)
-------------------------
The re-rooting (mounts → host snap points), the join-preservation (re-pinning the
base's own attachment ports as snap points so a platform resize does not drop
them), the merge, the anchor contract, and now the placement search are
base/top-agnostic for rectangular-platform GUIDE bases (both x and y orientations).
The snap remap is rotation-aware (platform rotation a multiple of 90°; θ=0 is
algebraically identical, so x-guide bases stay byte-identical), so a rotated
platform (e.g. a compound parallelogram's 180° inner stage) BUILDS.  Still out of
scope as USEFUL 2-DOF bases (see ``docs/experiments/2026-06-16-stack-generality-audit.md``
+ Q-STACK-PLACEMENT): a ``lever`` base (no rigid_island; compliant arc output) and a
``compound_parallelogram`` base (builds, but stacking on its internal precision
stage suppresses its motion → the engine rejects the dead base axis).  A rotary top
also remains out of scope (rotational mount footprint + output break the
edge-placement idiom and the linear-x/y anchor relabeling).
"""
from __future__ import annotations

import math
from dataclasses import replace

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.export import module_outline_and_hole_polys
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.nest import (
    _ground_inner_to_host,
    _namespace_inner,
    _place_inner,
)

_TOP_PREFIX = "top"
# Margin (mm) the grown platform extends beyond the top's mount footprint on
# each side, so the top mounts land well inside the platform body (not on its
# very edge) and the gate's dropped_piece / overlap checks see a solid host.
_PLATFORM_MOUNT_MARGIN_MM = 4.0


def _module_world_bbox(mi: ModuleInstance) -> tuple[float, float, float, float] | None:
    """World-coordinate (min_x, min_y, max_x, max_y) of a module's outline."""
    outlines, _holes = module_outline_and_hole_polys(mi)
    if not outlines:
        return None
    xs_lo = min(p.bounds[0] for p in outlines)
    ys_lo = min(p.bounds[1] for p in outlines)
    xs_hi = max(p.bounds[2] for p in outlines)
    ys_hi = max(p.bounds[3] for p in outlines)
    return (xs_lo, ys_lo, xs_hi, ys_hi)


def _comp_world_bbox(modules, anchors) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for m in modules:
        bb = _module_world_bbox(m)
        if bb is not None:
            xs += [bb[0], bb[2]]
            ys += [bb[1], bb[3]]
        else:
            xs.append(m.x_mm)
            ys.append(m.y_mm)
    for a in anchors:
        xs.append(a.x_mm)
        ys.append(a.y_mm)
    return (min(xs), min(ys), max(xs), max(ys))


def _find_platform(base: Composition) -> ModuleInstance:
    """Identify the base's moving platform: the rigid_island whose world
    rectangle contains the base's output anchor.

    Falls back to the unique rigid_island if no island contains the output
    (robust for stages whose output port sits on the island edge midpoint, which
    is on the rectangle boundary).
    """
    outs = [a for a in base.anchors if a.role == "output"]
    if not outs:
        raise ValueError("base has no output anchor; cannot identify its moving platform")
    if len(outs) != 1:
        raise ValueError(f"base has {len(outs)} output anchors; stack_stages needs exactly one")
    out = outs[0]

    islands = [m for m in base.modules if m.module_id == "rigid_island"]
    if not islands:
        raise ValueError(
            "base has no rigid_island to host the top stage; stack_stages needs the "
            "base's moving platform to be a rigid_island body")

    # Pick the island whose (slightly grown) world rectangle contains the output.
    def contains(mi: ModuleInstance, px: float, py: float, pad: float = 0.5) -> bool:
        bb = _module_world_bbox(mi)
        if bb is None:
            return False
        return (bb[0] - pad <= px <= bb[2] + pad) and (bb[1] - pad <= py <= bb[3] + pad)

    hits = [m for m in islands if contains(m, out.x_mm, out.y_mm)]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        # Disambiguate by nearest centre to the output anchor.
        return min(hits, key=lambda m: (m.x_mm - out.x_mm) ** 2 + (m.y_mm - out.y_mm) ** 2)
    if len(islands) == 1:
        return islands[0]
    # Multiple islands, none clearly containing the output: nearest centre.
    return min(islands, key=lambda m: (m.x_mm - out.x_mm) ** 2 + (m.y_mm - out.y_mm) ** 2)


def _primary_placement(base, platform, top_ns, plat_bb, base_top_y,
                       tm_lo_x, tm_hi_x, tm_lo_y, tm_hi_y, tm_cx, tm_cy, clearance_mm):
    """The historical +y placement: top stacked above the base, platform grown up.

    Returns ``(top_placed, grow_box)`` where ``grow_box = (lo_x, lo_y, hi_x, hi_y)``.
    Correct whenever the base's non-platform members lie below the platform (the
    motion='x' guide case).  Reproduces the original inline behavior exactly.
    """
    top_geo_bb = _comp_world_bbox(top_ns.modules, top_ns.anchors)
    body_cx = (top_geo_bb[0] + top_geo_bb[2]) / 2.0

    m = _PLATFORM_MOUNT_MARGIN_MM
    band_lo_y = max(base_top_y, plat_bb[3]) + clearance_mm
    target_mount_lo_y = band_lo_y + m
    target_mount_x = plat_bb[0] if body_cx <= tm_cx else plat_bb[2]
    dx = target_mount_x - tm_cx
    dy = target_mount_lo_y - tm_lo_y
    top_placed = _place_inner(top_ns, pivot=(tm_cx, tm_cy), rot_deg=0.0, translate=(dx, dy))

    placed_mounts = [a for a in top_placed.anchors if a.role == "mount"]
    pm_lo_x = min(a.x_mm for a in placed_mounts)
    pm_hi_x = max(a.x_mm for a in placed_mounts)
    pm_hi_y = max(a.y_mm for a in placed_mounts)
    grow_box = (min(plat_bb[0], pm_lo_x), plat_bb[1],
                max(plat_bb[2], pm_hi_x), max(plat_bb[3], pm_hi_y + m))
    return top_placed, grow_box


def _search_placements(base, platform, top_ns, plat_bb, clearance_mm):
    """Yield ``(top_placed, grow_box)`` for obstacle-aware rectangular placements.

    The deterministic side x perpendicular-offset search validated in
    docs/experiments/2026-06-16-stack-placement-search.md: stack the top beyond one
    platform edge (N/S/E/W), shifting the mount line along that edge by ``off`` so it
    clears the base's non-platform members, and grow the platform to host it.  Tried
    only when the primary placement gate-fails; the caller gates each yield.  Order
    puts the empirically winning candidates (N then W) first.
    """
    m = _PLATFORM_MOUNT_MARGIN_MM
    tmounts = [a for a in top_ns.anchors if a.role == "mount"]
    tlx = min(a.x_mm for a in tmounts); thx = max(a.x_mm for a in tmounts)
    tly = min(a.y_mm for a in tmounts); thy = max(a.y_mm for a in tmounts)
    tcx = (tlx + thx) / 2.0; tcy = (tly + thy) / 2.0
    obs = [mm for mm in base.modules if mm.instance_id != platform.instance_id]
    obb = _comp_world_bbox(obs, [a for a in base.anchors if a.role != "output"]) if obs else plat_bb
    pcx = (plat_bb[0] + plat_bb[2]) / 2.0
    pcy = (plat_bb[1] + plat_bb[3]) / 2.0

    for side in ("N", "W", "E", "S"):
        for off in (-10.0, 10.0, -5.0, 5.0, 0.0):
            pivot = (tcx, tcy)
            if side in ("W", "E"):
                if side == "W":
                    dx = (min(plat_bb[0], obb[0]) - clearance_mm - m) - thx
                else:
                    dx = (max(plat_bb[2], obb[2]) + clearance_mm + m) - tlx
                dy = pcy + off - tcy
            else:
                if side == "N":
                    dy = (max(plat_bb[3], obb[3]) + clearance_mm + m) - tly
                else:
                    dy = (min(plat_bb[1], obb[1]) - clearance_mm - m) - thy
                dx = pcx + off - tcx
            placed = _place_inner(top_ns, pivot=pivot, rot_deg=0.0, translate=(dx, dy))
            pm = [a for a in placed.anchors if a.role == "mount"]
            plx = min(a.x_mm for a in pm); phx = max(a.x_mm for a in pm)
            ply = min(a.y_mm for a in pm); phy = max(a.y_mm for a in pm)
            if side == "W":
                grow = (min(plat_bb[0], plx - m), min(plat_bb[1], ply - m),
                        plat_bb[2], max(plat_bb[3], phy + m))
            elif side == "E":
                grow = (plat_bb[0], min(plat_bb[1], ply - m),
                        max(plat_bb[2], phx + m), max(plat_bb[3], phy + m))
            elif side == "N":
                grow = (min(plat_bb[0], plx - m), plat_bb[1],
                        max(plat_bb[2], phx + m), max(plat_bb[3], phy + m))
            else:  # S
                grow = (min(plat_bb[0], plx - m), min(plat_bb[1], ply - m),
                        max(plat_bb[2], phx + m), plat_bb[3])
            yield placed, grow


def _finish_stack(base, top, platform, top_placed, grow_box):
    """Grow the platform to ``grow_box``, re-root the placed top, merge, normalize.

    Direction-agnostic assembly shared by the primary and search placements.  Grows
    the platform rectangle to ``grow_box = (lo_x, lo_y, hi_x, hi_y)`` while re-pinning
    the base's own attachment ports as snap points so no base->platform join is lost.
    """
    new_lo_x, new_lo_y, new_hi_x, new_hi_y = grow_box
    new_w = new_hi_x - new_lo_x
    new_h = new_hi_y - new_lo_y
    new_cx = (new_lo_x + new_hi_x) / 2.0
    new_cy = (new_lo_y + new_hi_y) / 2.0

    # Rotation-aware local<->world remap so a ROTATED platform (e.g. a compound
    # parallelogram's 180° inner stage) keeps its joins after the grow + recentre.
    # The platform rectangle must stay AXIS-ALIGNED in world for the grow_box
    # (world-axis-aligned) to map onto width_mm/height_mm — i.e. rotation a multiple
    # of 90°. For θ=0 this is byte-identical to the original (cos=1, sin=0).
    th = math.radians(platform.rotation_deg)
    cth, sth = math.cos(th), math.sin(th)
    if abs(math.sin(2.0 * th)) > 1e-6:
        raise ValueError(
            "stack_stages supports a base platform rotated by a multiple of 90° only; "
            f"platform {platform.instance_id!r} has rotation_deg={platform.rotation_deg}")
    old_cx, old_cy = platform.x_mm, platform.y_mm

    def _local_to_world(lx: float, ly: float) -> tuple[float, float]:
        return (old_cx + cth * lx - sth * ly, old_cy + sth * lx + cth * ly)

    def _world_to_new_local(wx: float, wy: float) -> tuple[float, float]:
        dx, dy = wx - new_cx, wy - new_cy           # R(-θ)·(world - new_centre)
        return (cth * dx + sth * dy, -sth * dx + cth * dy)

    def _remap(lx: float, ly: float) -> tuple[float, float]:
        return _world_to_new_local(*_local_to_world(lx, ly))

    remapped_snaps = []
    for sp in platform.extra_snap_points:
        nlx, nly = _remap(float(sp["local_x_mm"]), float(sp["local_y_mm"]))
        remapped_snaps.append({**sp, "local_x_mm": nlx, "local_y_mm": nly})
    old_w = float(platform.parameters.get("width_mm", 30.0))
    old_h = float(platform.parameters.get("height_mm", 20.0))
    # Re-pin the base's own EDGE-MIDPOINT ports (local positions, rotated to world)
    # so resizing the rectangle does not drop any base→platform join.
    port_locals = {
        "keep_port_n": (0.0, old_h / 2.0),
        "keep_port_e": (old_w / 2.0, 0.0),
        "keep_port_s": (0.0, -old_h / 2.0),
        "keep_port_w": (-old_w / 2.0, 0.0),
    }
    for sid, (plx, ply) in port_locals.items():
        nlx, nly = _remap(plx, ply)
        remapped_snaps.append({"id": sid, "local_x_mm": nlx, "local_y_mm": nly})
    remapped_snaps = tuple(remapped_snaps)
    # World grow box → LOCAL rect dims (swap w/h for a 90°/270° platform).
    if abs(cth) > 0.5:                  # θ = 0 or 180
        new_loc_w, new_loc_h = new_w, new_h
    else:                               # θ = 90 or 270
        new_loc_w, new_loc_h = new_h, new_w
    grown_platform = replace(
        platform,
        x_mm=new_cx,
        y_mm=new_cy,
        parameters={**platform.parameters, "width_mm": new_loc_w, "height_mm": new_loc_h},
        extra_snap_points=remapped_snaps,
    )

    grown_platform, top_grounded = _ground_inner_to_host(grown_platform, top_placed)

    merged_modules = tuple(
        grown_platform if mm.instance_id == platform.instance_id else mm
        for mm in base.modules
    ) + top_grounded.modules

    base_input = next(a for a in base.anchors if a.role == "input")
    top_input = next(a for a in top_grounded.anchors if a.role == "input")
    top_output = next(a for a in top_grounded.anchors if a.role == "output")

    drive_base = replace(base_input, id="drive_base")
    drive_top = replace(top_input, id="drive_top")
    out_anchor = replace(top_output, id="output")

    merged_anchors = tuple(a for a in base.anchors if a.role == "mount") + (
        drive_base, drive_top, out_anchor,
    )

    geo_bb = _comp_world_bbox(merged_modules, merged_anchors)
    shift_x = max(0.0, 5.0 - geo_bb[0])
    shift_y = max(0.0, 5.0 - geo_bb[1])
    if shift_x or shift_y:
        merged_modules = tuple(
            replace(mm, x_mm=mm.x_mm + shift_x, y_mm=mm.y_mm + shift_y) for mm in merged_modules
        )
        merged_anchors = tuple(
            replace(a, x_mm=a.x_mm + shift_x, y_mm=a.y_mm + shift_y) for a in merged_anchors
        )

    geo_bb = _comp_world_bbox(merged_modules, merged_anchors)
    env_w = geo_bb[2] + 15.0
    env_h = geo_bb[3] + 15.0

    return Composition(
        envelope=EnvelopeRect(width_mm=env_w, height_mm=env_h),
        anchors=merged_anchors,
        modules=merged_modules,
        connections=base.connections + top_grounded.connections,
        groups=base.groups + top_grounded.groups,
        mounting_holes=base.mounting_holes,
        label=f"stack({base.label or '?'} ⊂ {top.label or '?'})",
        snap_tolerance_mm=base.snap_tolerance_mm,
        input_stroke_tolerance_frac=base.input_stroke_tolerance_frac,
    )


def stack_stages(base: Composition, top: Composition, *, clearance_mm: float = 4.0,
                 process: str = "wire_edm") -> Composition:
    """Serially stack ``top`` onto ``base``'s moving platform.

    Mounts ``top`` (its grounded ends) ONTO the rigid_island body that ``base``'s
    output anchor rides on, so ``top`` is carried by ``base``'s motion.  Returns a
    single merged Composition whose anchors are: ``base``'s ground mounts, a
    ``drive_base`` input (the base's input), a ``drive_top`` input (the top's),
    and one ``output`` (the top's output).

    Parameters
    ----------
    base, top:
        Standalone, world-grounded stages.  Each must have exactly one ``input``
        and one ``output`` anchor and at least one ``mount`` anchor.  ``base``
        must have a rigid_island platform under its output.
    clearance_mm:
        Minimum gap between the placed top's geometry and the base's non-platform
        members.

    Notes
    -----
    The operator may GROW the base platform island to cover the top's mount
    footprint — a legitimate part of stacking (the platform must physically host
    the top's grounded ends as one solid body).
    """
    # --- validate the two stages -------------------------------------------------
    for name, comp in (("base", base), ("top", top)):
        ins = [a for a in comp.anchors if a.role == "input"]
        outs = [a for a in comp.anchors if a.role == "output"]
        mounts = [a for a in comp.anchors if a.role == "mount"]
        if len(ins) != 1:
            raise ValueError(f"{name} must have exactly one input anchor, found {len(ins)}")
        if len(outs) != 1:
            raise ValueError(f"{name} must have exactly one output anchor, found {len(outs)}")
        if not mounts:
            raise ValueError(f"{name} must have at least one mount anchor to re-root")

    platform = _find_platform(base)

    # --- top's mount footprint (world, pre-placement) ----------------------------
    top_ns = _namespace_inner(top, _TOP_PREFIX)
    top_mounts = [a for a in top_ns.anchors if a.role == "mount"]
    tm_lo_x = min(a.x_mm for a in top_mounts)
    tm_hi_x = max(a.x_mm for a in top_mounts)
    tm_lo_y = min(a.y_mm for a in top_mounts)
    tm_hi_y = max(a.y_mm for a in top_mounts)
    tm_cx = (tm_lo_x + tm_hi_x) / 2.0
    tm_cy = (tm_lo_y + tm_hi_y) / 2.0

    # --- base obstacle band: every base member that is NOT the platform ----------
    base_obstacles = [m for m in base.modules if m.instance_id != platform.instance_id]
    obs_bb = _comp_world_bbox(base_obstacles, [a for a in base.anchors if a.role != "output"]) \
        if base_obstacles else _module_world_bbox(platform)
    base_top_y = obs_bb[3]            # highest point of the base's non-platform members

    plat_bb = _module_world_bbox(platform)

    # --- PRIMARY placement: the historical +y stack ------------------------------
    # Correct for x-guide bases (blades below the platform); byte-identical to the
    # original operator there.  Built and gated first.
    top_placed, grow_box = _primary_placement(
        base, platform, top_ns, plat_bb, base_top_y,
        tm_lo_x, tm_hi_x, tm_lo_y, tm_hi_y, tm_cx, tm_cy, clearance_mm)
    primary = _finish_stack(base, top, platform, top_placed, grow_box)
    # Blade thickness does not depend on the placement, so it must not steer this search.
    thickness = {"min_feature_thickness"}
    if gate_manufacturability(primary, process, make_overlay=False).passed_except(thickness):
        return primary

    # --- SEARCH: obstacle-aware rectangular placements ---------------------------
    # The primary failed (e.g. a y-guide base, whose blades sit BESIDE its platform).
    # Try a deterministic side x offset search, gating every trial, and return the
    # first gate-clean one.  This closes guide[y]+guide[x] without an L/T platform
    # (validated in docs/experiments/2026-06-16-stack-placement-search.md).
    for placed, grow in _search_placements(base, platform, top_ns, plat_bb, clearance_mm):
        cand = _finish_stack(base, top, platform, placed, grow)
        if gate_manufacturability(cand, process, make_overlay=False).passed_except(thickness):
            return cand

    # No placement gate-cleared: return the primary as a graceful fallback (the
    # caller's own gate will surface the failure, preserving the prior contract).
    return primary
