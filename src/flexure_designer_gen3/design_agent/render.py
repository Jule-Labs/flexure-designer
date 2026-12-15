"""PNG renderer for the design agent's ``render`` tool (task A4).

A vision model reads the PNG to judge its own design, so the image favours
legibility (~1000 px wide, high contrast, large text) over prettiness.

Geometry and deformation are REUSED, never re-derived:

* rest geometry   -> ``fabrication.refine_slot_plate`` (the realized slot plate the
  fabrication + gate pipeline uses) with ``render_members.render_members`` giving the
  per-module member polygons (identity preserved, used for labels and highlights).
  If the plate cannot be built, the member union is drawn and a banner says so.
* deformed shape  -> ``fe_preview.fe_preview`` (linear FE, chord-based outline
  transform) of the FIRST input anchor at its declared ``max_stroke_mm``. Only a
  ``preview_model == "linear_fe"`` result is drawn; anything else (placement-only,
  PRBM fallback, exception) yields a "deformation unavailable: <reason>" banner and
  NO deformed outline. The drawn displacement is ``rest + k * (deformed - rest)``
  with the exaggeration ``k`` stated in the image.

Deterministic: no randomness, no timestamps; identical input -> identical bytes.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

_SS = 2                      # supersampling factor (antialiasing)
_W = 1000                    # output width, px
_MARGIN = 40
_FONT_PX = 22
_SMALL_PX = 18

_BG = (255, 255, 255)
_PLATE = (200, 208, 220)
_PLATE_EDGE = (40, 48, 64)
_MEMBER_EDGE = (90, 100, 120)
_DEFORM = (0, 90, 220)
_HILITE = (225, 20, 20)
_MOUNT = (0, 140, 60)
_INPUT = (235, 120, 0)
_OUTPUT = (160, 0, 170)
_TEXT = (0, 0, 0)
_BANNER = (255, 235, 150)


def _font(px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=px * _SS)
    except TypeError:        # very old Pillow: fixed tiny bitmap font
        return ImageFont.load_default()


def _geoms(g) -> list:
    if g is None or getattr(g, "is_empty", True):
        return []
    if hasattr(g, "geoms"):
        out = []
        for s in g.geoms:
            out.extend(_geoms(s))
        return out
    return [g] if g.geom_type == "Polygon" else []


def _rest_geometry(comp, process: str):
    """-> (plate_geom | None, assembly | None, banners)."""
    banners: list[str] = []
    assembly = None
    plate = None
    try:
        from flexure_designer_gen3.builder.render_members import render_members
        assembly = render_members(comp)
    except Exception as e:  # noqa: BLE001
        banners.append(f"member geometry unavailable: {type(e).__name__}: {e}")
    try:
        from flexure_designer_gen3.builder.fabrication import refine_slot_plate
        plate, _rep = refine_slot_plate(comp, process=process)
        if plate is None or plate.is_empty:
            plate = None
            banners.append("realized plate empty; drawing member union instead")
    except Exception as e:  # noqa: BLE001
        plate = None
        banners.append(f"realized plate unavailable ({type(e).__name__}); drawing member union")
    if plate is None and assembly is not None:
        plate = assembly.union
    return plate, assembly, banners


def _deformation(comp, stroke_mm):
    """-> (preview dict | None, stroke_used, reason | None)."""
    input_anchors = [a for a in comp.anchors if a.role == "input"]
    if stroke_mm is None:
        stroke_mm = float(input_anchors[0].max_stroke_mm) if input_anchors else 0.0
        if stroke_mm <= 0.0:
            stroke_mm = 1.0
    try:
        from flexure_designer_gen3.builder.fe_preview import fe_preview
        pv = fe_preview(comp, float(stroke_mm))
    except Exception as e:  # noqa: BLE001
        return None, stroke_mm, f"fe_preview raised {type(e).__name__}: {e}"
    if pv.get("preview_model") != "linear_fe":
        reason = pv.get("failure_reason") or pv.get("preview_model") or "unknown"
        return None, stroke_mm, f"fe_preview model={pv.get('preview_model')}: {reason}"
    if not pv.get("per_module") or abs(float(pv.get("scale_factor") or 0.0)) == 0.0:
        return None, stroke_mm, "input DOF did not respond (frozen preview)"
    return pv, stroke_mm, None


def _module_rest_rings(m):
    import inspect
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model
    entry = MODULE_REGISTRY[m.module_id]
    gfn = resolve_model(entry.geometry_model)
    kw = {"rotation_deg": float(getattr(m, "rotation_deg", 0.0) or 0.0)}
    if "mirror_x" in inspect.signature(gfn).parameters:
        kw["mirror_x"] = bool(getattr(m, "mirror_x", False))
    return gfn(m.parameters or {}, float(m.x_mm), float(m.y_mm), **kw)["outline"]


def render_composition_png(
    comp,
    out_path,
    *,
    deformed: bool = True,
    highlight_ids: Iterable[str] = (),
    stroke_mm: float | None = None,
    exaggeration: float | None = None,
    process: str = "wire_edm",
    title: str | None = None,
    view: str = "plate",
) -> Path:
    """Render ``comp`` to a PNG at ``out_path`` and return the path.

    ``highlight_ids``: module instance ids (e.g. ``GateFailure.offending_ids``)
    drawn in thick red. ``stroke_mm`` defaults to the first input anchor's
    ``max_stroke_mm``. ``exaggeration`` defaults to an automatic factor putting the
    largest displacement at ~6% of the drawing extent (capped 1..2000); the
    factor used is printed in the image.

    ``view``: ``"plate"`` (default) frames the whole realized plate; ``"mechanism"`` frames the
    mechanism's member bounding box (+ anchors and deformed outline) so the frame/plate does
    not dominate the picture.
    """
    out_path = Path(out_path)
    hl = set(highlight_ids or ())
    plate, assembly, banners = _rest_geometry(comp, process)

    pv = None
    k = 1.0
    stroke_used = stroke_mm
    if deformed:
        pv, stroke_used, why = _deformation(comp, stroke_mm)
        if pv is None:
            banners.append(f"deformation unavailable: {why}")

    # ---- deformed rings with exaggeration -------------------------------------
    drings: list[list[list[tuple[float, float]]]] = []
    if pv is not None:
        mods = {m.instance_id: m for m in comp.modules}
        pairs = []
        max_d = 0.0
        for pm in pv["per_module"]:
            m = mods.get(pm["instance_id"])
            if m is None:
                continue
            try:
                rest = _module_rest_rings(m)
            except Exception:  # noqa: BLE001
                continue
            dr = pm["deformed_outline_world"]
            if len(rest) != len(dr):
                continue
            pairs.append((rest, dr))
            for r0, r1 in zip(rest, dr):
                for p0, p1 in zip(r0, r1):
                    max_d = max(max_d, math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        if not pairs or max_d <= 1e-12:
            pv = None
            banners.append("deformation unavailable: zero displacement field")
        else:
            gb = plate.bounds if plate is not None else (0, 0, 1, 1)
            extent = max(gb[2] - gb[0], gb[3] - gb[1], 1e-6)
            k = float(exaggeration) if exaggeration else min(2000.0, max(1.0, 0.06 * extent / max_d))
            for rest, dr in pairs:
                drings.append([[(p0[0] + k * (p1[0] - p0[0]), p0[1] + k * (p1[1] - p0[1]))
                                for p0, p1 in zip(r0, r1)] for r0, r1 in zip(rest, dr)])

    # ---- world bounds ----------------------------------------------------------
    xs: list[float] = []
    ys: list[float] = []
    framing = plate
    if view == "mechanism" and assembly is not None and not assembly.union.is_empty:
        framing = assembly.union
    if framing is not None and not framing.is_empty:
        b = framing.bounds
        xs += [b[0], b[2]]
        ys += [b[1], b[3]]
    for mods_rings in drings:
        for ring in mods_rings:
            for x, y in ring:
                xs.append(x)
                ys.append(y)
    for a in comp.anchors:
        xs.append(a.x_mm)
        ys.append(a.y_mm)
    if not xs:
        xs, ys = [0.0, 1.0], [0.0, 1.0]
    pad = 0.04 * max(max(xs) - min(xs), max(ys) - min(ys), 1.0) + 4.0
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    wmm, hmm = x1 - x0, y1 - y0

    # ---- layout ----------------------------------------------------------------
    f_big, f_small = _font(_FONT_PX), _font(_SMALL_PX)
    lines = [title or "flexure design", ]
    status = f"rest: {'realized plate (' + process + ')' if plate is not None and assembly is not None and plate is not assembly.union else 'member union'}"
    if pv is not None:
        status += (f"   deformed: linear FE, input '{_first_input_id(comp)}' stroke "
                   f"{stroke_used:g} mm, drawn x{k:.0f} exaggerated")
    lines.append(status)
    head_lines = lines + [f"! {b}" for b in banners]
    line_h = (_FONT_PX + 8)
    head_h = _MARGIN // 2 + line_h * len(head_lines)
    scale = (_W - 2 * _MARGIN) / wmm               # px per mm
    draw_h = int(hmm * scale)
    draw_h = max(250, min(draw_h, 1100))
    scale = min(scale, draw_h / hmm)
    foot_h = 150
    H = head_h + draw_h + foot_h
    img = Image.new("RGB", (_W * _SS, H * _SS), _BG)
    d = ImageDraw.Draw(img)

    def P(x, y):
        px = _MARGIN + (x - x0) * scale
        py = head_h + (y1 - y) * scale             # y up in world
        return (px * _SS, py * _SS)

    def poly(geom, fill=None, outline=None, width=2):
        for g in _geoms(geom):
            if fill is not None:
                d.polygon([P(*c) for c in g.exterior.coords], fill=fill)
                for hole in g.interiors:
                    d.polygon([P(*c) for c in hole.coords], fill=_BG)
            if outline is not None:
                d.line([P(*c) for c in g.exterior.coords], fill=outline, width=width * _SS, joint="curve")
                for hole in g.interiors:
                    d.line([P(*c) for c in hole.coords], fill=outline, width=width * _SS, joint="curve")

    def text(xy, s, font, fill=_TEXT, anchor="la", halo=True):
        if halo:
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                d.text((xy[0] + dx * _SS, xy[1] + dy * _SS), s, font=font, fill=_BG, anchor=anchor)
        d.text(xy, s, font=font, fill=fill, anchor=anchor)

    # header
    d.rectangle([0, 0, _W * _SS, head_h * _SS], fill=(245, 245, 245))
    y = _MARGIN // 4
    for i, ln in enumerate(head_lines):
        is_banner = ln.startswith("! ")
        if is_banner:
            d.rectangle([_MARGIN // 2 * _SS, y * _SS, (_W - _MARGIN // 2) * _SS, (y + line_h - 2) * _SS],
                        fill=_BANNER, outline=(200, 120, 0), width=2 * _SS)
        text((_MARGIN * _SS, (y + 3) * _SS), ln[2:] if is_banner else ln,
             f_big if i == 0 or is_banner else f_small, halo=False)
        y += line_h

    # plate + members
    if plate is not None:
        poly(plate, fill=_PLATE, outline=_PLATE_EDGE, width=3)
    members = assembly.members if assembly is not None else ()
    for mb in members:
        if mb.instance_id in hl:
            poly(mb.polygon, fill=(255, 190, 190), outline=_HILITE, width=5)
        else:
            poly(mb.polygon, fill=None, outline=_MEMBER_EDGE, width=1)
    # deformed overlay
    for mods_rings in drings:
        for ring in mods_rings:
            if len(ring) > 1:
                d.line([P(*c) for c in ring] + [P(*ring[0])], fill=_DEFORM, width=3 * _SS, joint="curve")
    # mount regions are the mount anchors; draw module id labels
    for mb in members:
        c = mb.polygon.representative_point()
        hot = mb.instance_id in hl
        text(P(c.x, c.y), mb.instance_id, f_small, fill=_HILITE if hot else (20, 20, 20), anchor="mm")

    # anchors
    arrow = 0.07 * max(wmm, hmm)
    out_sign = 1.0
    if pv is not None:
        od = float(pv.get("output_displacement_mm") or 0.0)
        out_sign = -1.0 if od < 0 else 1.0
    order = {"mount": 0, "output": 1, "input": 2}
    for a in sorted(comp.anchors, key=lambda a: order.get(a.role, 3)):
        cx, cy = P(a.x_mm, a.y_mm)
        r = 11 * _SS
        if a.role == "mount":
            d.rectangle([cx - r, cy - r, cx + r, cy + r], fill=_MOUNT, outline=(0, 0, 0), width=2 * _SS)
            for off in (-r, 0, r):  # ground hatch ticks
                d.line([cx + off, cy + r, cx + off - r * 0.7, cy + r * 1.8], fill=_MOUNT, width=3 * _SS)
            col, tag = _MOUNT, f"M {a.id}"
        elif a.role == "input":
            col, tag = _INPUT, f"IN {a.id}"
            _arrow(d, a, arrow, P, col, 1.0)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col, outline=(0, 0, 0), width=2 * _SS)
        else:
            col, tag = _OUTPUT, f"OUT {a.id}"
            _arrow(d, a, arrow, P, col, out_sign, axis_attr="motion_axis")
            d.polygon([(cx, cy - r * 1.3), (cx + r * 1.3, cy), (cx, cy + r * 1.3), (cx - r * 1.3, cy)],
                      fill=col, outline=(0, 0, 0))
        dy = {"input": 22, "output": -34, "mount": -34}.get(a.role, -34)
        text((cx + 18 * _SS, cy + dy * _SS), tag, f_small, fill=col)

    # scale bar
    bar_mm = _nice_len(wmm * 0.2)
    bx0 = _MARGIN
    by = head_h + draw_h + 30
    d.line([bx0 * _SS, by * _SS, (bx0 + bar_mm * scale) * _SS, by * _SS], fill=(0, 0, 0), width=5 * _SS)
    for xx in (bx0, bx0 + bar_mm * scale):
        d.line([xx * _SS, (by - 8) * _SS, xx * _SS, (by + 8) * _SS], fill=(0, 0, 0), width=3 * _SS)
    text(((bx0 + bar_mm * scale / 2) * _SS, (by + 14) * _SS), f"{bar_mm:g} mm", f_big, anchor="ma", halo=False)

    # legend
    lx, ly = _MARGIN + 250, head_h + draw_h + 14
    items = [(_MOUNT, "mount (ground)"), (_INPUT, "input drive + arrow"),
             (_OUTPUT, "output + arrow"), (_DEFORM, "deformed (exaggerated)"),
             (_HILITE, "highlighted offender")]
    for i, (c, s) in enumerate(items):
        yy = ly + (i % 3) * 26
        xx = lx + (i // 3) * 260
        d.rectangle([xx * _SS, yy * _SS, (xx + 18) * _SS, (yy + 18) * _SS], fill=c)
        text(((xx + 26) * _SS, yy * _SS), s, f_small, halo=False)
    if hl:
        text((_MARGIN * _SS, (H - 30) * _SS), "highlighted: " + ", ".join(sorted(hl)), f_small,
             fill=_HILITE, halo=False)

    out = img.resize((_W, H), Image.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path, format="PNG", optimize=False)
    return out_path


def _first_input_id(comp) -> str:
    for a in comp.anchors:
        if a.role == "input":
            return a.id
    return "?"


def _nice_len(v: float) -> float:
    if v <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(v))
    for m in (5, 2, 1):
        if m * e <= v:
            return float(m * e)
    return float(e)


def _arrow(d, a, length_mm, P, col, sign, axis_attr="force_axis"):
    axis = getattr(a, axis_attr, "y")
    dx, dy = (1.0, 0.0) if axis == "x" else (0.0, 1.0)
    sx, sy = P(a.x_mm, a.y_mm)
    ex, ey = P(a.x_mm + sign * dx * length_mm, a.y_mm + sign * dy * length_mm)
    d.line([sx, sy, ex, ey], fill=col, width=5 * _SS)
    ang = math.atan2(ey - sy, ex - sx)
    h = 18 * _SS
    for s in (-0.45, 0.45):
        d.line([ex, ey, ex - h * math.cos(ang + s), ey - h * math.sin(ang + s)], fill=col, width=5 * _SS)
