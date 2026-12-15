"""add_guided_output — give any family a stiff, guided OUTPUT PLATFORM (Option A).

Q-PROPOSER-DIRECTION = OPTION A (user-confirmed 2026-06-16). A guide composes into
multi-DOF because its moving stage is a free, stiff, axis-aligned PLATFORM. Lever /
compound outputs are not (compliant arc / internal stage), and TUNING the existing
recipes to fix that fails (arc 1: `docs/experiments/2026-06-16-option-a-guided-output-stage.md`).

This operator is the literal fix: weld a NEW parallel guide DIRECTLY at the family's
output. The guide's rigid stage is centred on the family output point, so the family's
output-bearing body and the guide stage OVERLAP and merge into one solid (a RIGID weld —
no compliant coupler, so no near-singular transmission). The guide's two blades hold that
stage straight and STIFF against off-axis loads, compliant only along the family's output
axis. The result presents a guide-like host: a stacked top sees a stiff platform instead
of a compliant arc / internal stage.

``add_guided_output(base)`` returns a Composition whose:
  * input  = the base's input (the drive — unchanged),
  * output = the new guide stage's output (a stiff guided platform),
  * mounts = the base's grounds + the new guide's grounds.
The base's own output anchor is consumed (now an internal weld); the added guide's input
port is dropped (the base drives the stage through the weld).
"""
from __future__ import annotations

from dataclasses import replace

from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect
from flexure_designer_gen3.builder.export import module_outline_and_hole_polys
from flexure_designer_gen3.builder.nest import _namespace_inner
from flexure_designer_gen3.builder.recipes import build_guide


def _world_bbox(modules, anchors):
    xs, ys = [], []
    for m in modules:
        outs, _ = module_outline_and_hole_polys(m)
        if outs:
            xs += [min(p.bounds[0] for p in outs), max(p.bounds[2] for p in outs)]
            ys += [min(p.bounds[1] for p in outs), max(p.bounds[3] for p in outs)]
        else:
            xs.append(m.x_mm); ys.append(m.y_mm)
    for a in anchors:
        xs.append(a.x_mm); ys.append(a.y_mm)
    return (min(xs), min(ys), max(xs), max(ys))


def add_guided_output(base: Composition, *, span_mm: float = 20.0,
                      blade_len_mm: float = 18.0, blade_t_mm: float = 0.5,
                      prefix: str = "og") -> Composition:
    """Weld a guided output stage at ``base``'s output. See module docstring.

    The guide's motion axis matches the base output's motion axis; its stage is centred on
    the base output point so the two bodies merge (rigid weld).  ``span_mm`` /
    ``blade_len_mm`` / ``blade_t_mm`` size the output guide (stiffer/larger stage = a
    better host, at the cost of footprint and a small added in-axis stiffness).
    """
    outs = [a for a in base.anchors if a.role == "output"]
    if len(outs) != 1:
        raise ValueError(f"add_guided_output needs exactly one output anchor, found {len(outs)}")
    out = outs[0]
    ax = out.motion_axis or "x"
    gp = {"blade_len_mm": blade_len_mm, "blade_t_mm": blade_t_mm, "span_mm": span_mm}

    # The guide stage is a thin bar PERPENDICULAR to the motion axis (y-guide stage is
    # thin in x; x-guide stage is thin in y). Centring it on the output makes it OVERLAP
    # the family body (the gate then reads the overlap as a crossing, and the stage
    # collides with the body during motion). So offset the stage OUTWARD — away from the
    # family body, along that thin (perpendicular) axis — leaving only a ~1 mm weld strip
    # at the family output and the rest of the stage in free space.
    perp = "x" if ax == "y" else "y"
    fbb = _world_bbox(base.modules, [a for a in base.anchors if a.role != "output"])
    fc = ((fbb[0] + fbb[2]) / 2.0, (fbb[1] + fbb[3]) / 2.0)
    out_perp = out.x_mm if perp == "x" else out.y_mm
    ctr_perp = fc[0] if perp == "x" else fc[1]
    sign = 1.0 if out_perp >= ctr_perp else -1.0   # outward = away from family centroid
    stage_half = 2.0                                # guide stage half-thickness (4 mm bar)
    weld_overlap = 1.0                              # keep a thin weld strip into the body
    shift = sign * (stage_half - weld_overlap)      # stage centre offset from the output

    # Place the guide so the stage CENTRE is offset by `shift` along the perp axis.
    #  - y-guide: stage centre = (cx, y0).        perp = x → cx = out.x + shift.
    #  - x-guide: stage centre = (cx, y0 + L).    perp = y → y0 = out.y + shift - L.
    if ax == "y":
        guide = build_guide(gp, motion_axis="y", cx=out.x_mm + shift, y0=out.y_mm)
    else:
        guide = build_guide(gp, motion_axis="x", cx=out.x_mm, y0=out.y_mm + shift - blade_len_mm)
    gns = _namespace_inner(guide, prefix)

    # DECLARE the weld so it is not a bare geometric overlap. The base's output-bearing
    # body exposes a module port at the output world position; add a coincident
    # extra_snap_point on the guide stage so the connectivity graph links them (an exact-
    # coincidence edge). Without this, the manufacturability gate reads the (real) overlap
    # as illegal "overlap away from any declared joint" and the beam preview leaves the
    # guide a free body (singular). The guide stage is centred on the output, so the weld
    # point is at the stage's local origin.
    stage = next(m for m in gns.modules if m.module_id == "rigid_island")
    wl_x, wl_y = out.x_mm - stage.x_mm, out.y_mm - stage.y_mm
    stage = replace(stage, extra_snap_points=stage.extra_snap_points + (
        {"id": "weld_output", "local_x_mm": wl_x, "local_y_mm": wl_y},))
    gns = replace(gns, modules=tuple(stage if m.module_id == "rigid_island" else m
                                     for m in gns.modules))

    g_out = next(a for a in gns.anchors if a.role == "output")
    g_mounts = [a for a in gns.anchors if a.role == "mount"]

    # Anchors: keep the base's mounts + input; DROP the base output (now an internal weld);
    # add the guide's grounds + the guide's output as the new composite output.
    merged_anchors = (
        tuple(a for a in base.anchors if a.role != "output")
        + tuple(g_mounts)
        + (replace(g_out, id="output"),)
    )
    merged_modules = base.modules + gns.modules

    # Normalise to positive coords (min >= 5 mm) and size an honest envelope.
    bb = _world_bbox(merged_modules, merged_anchors)
    sx = max(0.0, 5.0 - bb[0]); sy = max(0.0, 5.0 - bb[1])
    if sx or sy:
        merged_modules = tuple(replace(m, x_mm=m.x_mm + sx, y_mm=m.y_mm + sy) for m in merged_modules)
        merged_anchors = tuple(replace(a, x_mm=a.x_mm + sx, y_mm=a.y_mm + sy) for a in merged_anchors)
    bb = _world_bbox(merged_modules, merged_anchors)
    return Composition(
        envelope=EnvelopeRect(width_mm=bb[2] + 15.0, height_mm=bb[3] + 15.0),
        anchors=merged_anchors,
        modules=merged_modules,
        connections=base.connections + gns.connections,
        groups=base.groups + gns.groups,
        mounting_holes=base.mounting_holes,
        label=f"{base.label or '?'}+guided_output",
        snap_tolerance_mm=base.snap_tolerance_mm,
        input_stroke_tolerance_frac=base.input_stroke_tolerance_frac,
    )
