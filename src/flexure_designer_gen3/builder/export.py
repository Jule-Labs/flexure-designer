"""Builder DXF + SVG export.

Both exporters emit the same monolithic 2D cut outline (the boolean union of
all module outline polygons, minus holes). DXF is for CAD/CAM/wire-EDM; SVG is
for browser viewing, sharing, and laser cutters. The same outline extruded to
the sheet thickness is exported as 3MF or STL by ``export_3mf.py``.

Public API:
    composition_outline(comp) -> shapely.geometry.base.BaseGeometry
        Collect all registered modules' world-frame outline polygons, union
        them into one geometry, then subtract any holes. Returns a Polygon,
        MultiPolygon, or empty geometry.

    composition_to_dxf_bytes(comp) -> bytes
        Serialize the outline to a DXF byte stream (ezdxf R2000). One closed
        LWPOLYLINE per exterior ring AND per interior ring (holes), all on the
        "CUT" layer. Handles Polygon, MultiPolygon, and empty compositions.
        Returns UTF-8 bytes.

    composition_to_svg_bytes(comp, margin_mm=2.0) -> bytes
        Serialize the outline to an SVG byte stream. One compound <path> per
        polygon (exterior + hole subpaths, fill-rule evenodd). Coordinates are
        in millimetres; width/height carry an "mm" unit so it opens at real
        scale, and the y axis is flipped (builder y is up, SVG y is down) so the
        part appears upright. Handles Polygon, MultiPolygon, and empty
        compositions. Returns UTF-8 bytes.
"""
from __future__ import annotations

import inspect
import io
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition


def module_outline_and_hole_polys(mi):
    """Return ``(outline_polys, hole_polys)`` for one ModuleInstance in world coords.

    This is the per-member primitive that ``composition_outline`` unions. It is
    factored out so member-preserving consumers (the manufacturability gate's C1
    render) can build the SAME polygons the export uses, guaranteeing their union
    equals ``composition_outline`` by construction.

    Each element is a list of valid, non-empty shapely Polygons (outlines and
    holes respectively). Returns ``([], [])`` for unregistered modules or on any
    geometry-resolution failure.
    """
    from shapely.geometry import Polygon as _Polygon
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model

    if mi.module_id not in MODULE_REGISTRY:
        return [], []
    entry = MODULE_REGISTRY[mi.module_id]
    gfn = resolve_model(entry.geometry_model)
    rotation = getattr(mi, "rotation_deg", 0.0)
    try:
        kwargs: dict = {"rotation_deg": rotation}
        if "mirror_x" in inspect.signature(gfn).parameters:
            kwargs["mirror_x"] = bool(getattr(mi, "mirror_x", False))
        polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm, **kwargs)
    except TypeError:
        # Older geometry functions that don't accept rotation_deg / mirror_x.
        try:
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm)
        except TypeError:
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm)

    outline_polys: list[_Polygon] = []
    hole_polys: list[_Polygon] = []

    for ring in polys.get("outline", []):
        if len(ring) < 3:
            continue
        try:
            p = _Polygon(list(ring))
            if p.is_valid and not p.is_empty:
                outline_polys.append(p)
        except Exception:
            continue

    for ring in polys.get("holes", []):
        if len(ring) < 3:
            continue
        try:
            p = _Polygon(list(ring))
            if p.is_valid and not p.is_empty:
                hole_polys.append(p)
        except Exception:
            continue

    return outline_polys, hole_polys


def composition_outline(comp: "Composition"):
    """Return the shapely union of all module outline polygons minus holes.

    Steps:
    1. For every ModuleInstance whose module_id is in MODULE_REGISTRY, call
       the geometry_model function to get {"outline": [...rings...], "holes": [...rings...]}.
    2. Convert each ring (list of (x, y) tuples with ≥3 points) to a
       shapely.geometry.Polygon.
    3. unary_union all outline polygons.
    4. Subtract the union of all hole polygons (if any).
    5. Return the resulting BaseGeometry (may be empty for an empty composition).
    """
    from shapely.geometry import Polygon as _Polygon
    from shapely.ops import unary_union as _unary_union

    outline_polys: list[_Polygon] = []
    hole_polys: list[_Polygon] = []

    for mi in comp.modules:
        op, hp = module_outline_and_hole_polys(mi)
        outline_polys.extend(op)
        hole_polys.extend(hp)

    if not outline_polys:
        from shapely.geometry import GeometryCollection
        return GeometryCollection()

    union = _unary_union(outline_polys)

    if hole_polys:
        holes_union = _unary_union(hole_polys)
        union = union.difference(holes_union)

    return union


def composition_to_dxf_bytes(comp: "Composition") -> bytes:
    """Serialize the composition outline to a DXF byte stream.

    Uses ezdxf (R2000). Writes one closed LWPOLYLINE per exterior ring and per
    interior ring (holes), all on layer "CUT".

    Returns UTF-8-encoded DXF bytes. For an empty composition, returns a valid
    empty DXF with no entities.
    """
    return geometry_to_dxf_bytes(composition_outline(comp))


def geometry_to_dxf_bytes(geom) -> bytes:
    """Serialize a shapely geometry (Polygon/MultiPolygon/empty) to DXF bytes:
    one closed LWPOLYLINE per exterior and interior ring, on layer 'CUT'. UTF-8."""
    import ezdxf  # type: ignore

    doc = ezdxf.new(dxfversion="R2000", units=ezdxf.units.MM)
    if "CUT" not in doc.layers:
        doc.layers.add("CUT", color=1)
    msp = doc.modelspace()

    def _add_ring(pts: list) -> None:
        """Add a single closed LWPOLYLINE ring to modelspace."""
        # Deduplicate the closing point if present (ezdxf close=True handles it).
        ring_pts = list(pts)
        if len(ring_pts) >= 2 and ring_pts[0] == ring_pts[-1]:
            ring_pts = ring_pts[:-1]
        if len(ring_pts) < 2:
            return
        msp.add_lwpolyline(
            ring_pts,
            close=True,
            dxfattribs={"layer": "CUT"},
        )

    if not geom.is_empty:
        from shapely.geometry import MultiPolygon as _MultiPolygon, Polygon as _Polygon

        def _process_polygon(poly: "_Polygon") -> None:
            # Exterior ring.
            ext_coords = list(poly.exterior.coords)
            _add_ring(ext_coords)
            # Interior rings (holes).
            for interior in poly.interiors:
                int_coords = list(interior.coords)
                _add_ring(int_coords)

        if geom.geom_type == "Polygon":
            _process_polygon(geom)
        elif geom.geom_type == "MultiPolygon":
            for sub_poly in geom.geoms:
                _process_polygon(sub_poly)
        else:
            # GeometryCollection or other: try to extract polygons.
            for sub in getattr(geom, "geoms", []):
                if sub.geom_type in ("Polygon", "MultiPolygon"):
                    if sub.geom_type == "Polygon":
                        _process_polygon(sub)
                    else:
                        for sp in sub.geoms:
                            _process_polygon(sp)

    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def composition_to_svg_bytes(comp: "Composition", margin_mm: float = 2.0) -> bytes:
    """Serialize the composition outline to an SVG byte stream.

    The monolithic 2D cut outline is rendered as one compound ``<path>`` per
    polygon: the exterior ring followed by each interior (hole) ring, with
    ``fill-rule="evenodd"`` so holes are cut out of the filled material.

    Coordinates are millimetres. The SVG ``width``/``height`` carry an ``mm``
    unit so it opens at real scale, and the y axis is flipped (builder y is up,
    SVG y is down) so the part appears upright. A small margin pads the viewBox
    so the stroke is not clipped at the edges.

    Handles Polygon, MultiPolygon, and (defensively) GeometryCollection. An
    empty composition returns a minimal but valid empty SVG.

    Returns UTF-8-encoded SVG bytes.
    """
    return geometry_to_svg_bytes(composition_outline(comp), margin_mm=margin_mm)


def geometry_to_svg_bytes(geom, margin_mm: float = 2.0) -> bytes:
    """Serialize a shapely geometry to SVG bytes (compound <path> per polygon,
    fill-rule evenodd, mm units, y-flipped upright)."""
    # Collect the polygons to render.
    polys: list = []
    if not geom.is_empty:
        if geom.geom_type == "Polygon":
            polys = [geom]
        elif geom.geom_type == "MultiPolygon":
            polys = list(geom.geoms)
        else:
            for sub in getattr(geom, "geoms", []):
                if sub.geom_type == "Polygon":
                    polys.append(sub)
                elif sub.geom_type == "MultiPolygon":
                    polys.extend(sub.geoms)

    if not polys:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'width="1mm" height="1mm" viewBox="0 0 1 1"></svg>\n'
        ).encode("utf-8")

    minx, miny, maxx, maxy = geom.bounds
    flip = miny + maxy  # svg_y = flip - y keeps coords within [miny, maxy]

    def _ring_to_subpath(coords) -> str:
        pts = list(coords)
        if pts and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) < 3:
            return ""
        cmds = []
        for i, (x, y) in enumerate(pts):
            cmd = "M" if i == 0 else "L"
            cmds.append(f"{cmd}{x:.4f} {flip - y:.4f}")
        cmds.append("Z")
        return " ".join(cmds)

    path_data: list[str] = []
    for poly in polys:
        subpaths = [_ring_to_subpath(poly.exterior.coords)]
        for interior in poly.interiors:
            subpaths.append(_ring_to_subpath(interior.coords))
        d = " ".join(s for s in subpaths if s)
        if d:
            path_data.append(d)

    m = float(margin_mm)
    width = (maxx - minx) + 2 * m
    height = (maxy - miny) + 2 * m
    vb_x = minx - m
    vb_y = miny - m

    body = "\n".join(
        f'  <path d="{d}" fill="#cfd8dc" fill-rule="evenodd" '
        f'stroke="#37474f" stroke-width="0.2" />'
        for d in path_data
    )

    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{width:.4f}mm" height="{height:.4f}mm" '
        f'viewBox="{vb_x:.4f} {vb_y:.4f} {width:.4f} {height:.4f}">\n'
        f"{body}\n"
        "</svg>\n"
    )
    return svg.encode("utf-8")
