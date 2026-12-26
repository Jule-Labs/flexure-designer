"""Read the nominal Studio DXF dialect used for guide plates."""

from __future__ import annotations

import io

from shapely.geometry import Polygon


def read_plate(data: bytes) -> Polygon:
    """Read visible, closed, straight CUT LWPOLYLINE contours in millimetres.

    The first contour is the exterior; remaining contours are holes. Only the
    exact 2D format emitted by ``geometry_to_dxf_bytes`` is accepted.
    """
    if not isinstance(data, bytes):
        raise TypeError("DXF data must be bytes")
    try:
        import ezdxf

        doc = ezdxf.read(io.StringIO(data.decode("utf-8")))
    except Exception as exc:
        raise ValueError("Invalid DXF data") from exc
    if doc.header.get("$INSUNITS") != ezdxf.units.MM:
        raise ValueError("DXF units must be millimetres")
    # Insertion can shift a drawing even when all model-space vertices match.
    if doc.header.get("$INSBASE", (0, 0, 0)) != (0, 0, 0):
        raise ValueError("DXF insertion base must be at the origin")
    contours = []
    entities = list(doc.modelspace())
    if not entities:
        raise ValueError("DXF has no contours")
    # Hidden contours still contribute to polygon equality.
    if "CUT" in doc.layers:
        layer = doc.layers.get("CUT")
        if layer.is_off() or layer.is_frozen():
            raise ValueError("CUT layer must be visible (on and thawed)")
    for entity in entities:
        if entity.dxftype() != "LWPOLYLINE" or entity.dxf.layer != "CUT":
            raise ValueError("Only CUT LWPOLYLINE entities are supported")
        if entity.dxf.invisible:
            raise ValueError("All CUT contours must be visible")
        if not entity.closed:
            raise ValueError("CUT contours must be closed")
        if entity.dxf.get("elevation", 0) != 0 or entity.dxf.get("thickness", 0) != 0:
            raise ValueError("Only 2D contours are supported")
        if entity.dxf.extrusion != (0, 0, 1) or entity.dxf.const_width != 0:
            raise ValueError("Expected unscaled planar centerlines in XY")
        pts = []
        for x, y, start_width, end_width, bulge in entity:
            if bulge != 0 or start_width != 0 or end_width != 0:
                raise ValueError("Bulges and widths are unsupported")
            pts.append((x, y))
        if len(pts) < 3:
            raise ValueError("Contours need at least three vertices")
        # Polygon equality ignores repeated vertices. Include the implicit
        # closing segment from the last vertex to the first.
        for index, point in enumerate(pts):
            if point == pts[index - 1]:
                raise ValueError(f"CUT contour {len(contours) + 1} has a zero-length segment")
        contours.append(pts)
    polygon = Polygon(contours[0], contours[1:])
    if not polygon.is_valid or polygon.is_empty or polygon.area <= 0:
        raise ValueError("Contours do not form one valid polygon")
    return polygon
