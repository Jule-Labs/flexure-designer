"""Builder 3MF and STL export: the 2D cut outline extruded to the sheet thickness.

The outline is exactly the polygon that the DXF and SVG exports of the same
technique write. It is extruded along +Z to the modules' common
``out_of_plane_thickness_mm``: the outline lies in XY, so every blade is a
vertical wall that bends about Z. Nothing else is added. There are no print
settings (layer height, walls, infill); those are slicer project settings.

3MF follows the open 3MF Core Specification 1.4.0:

- the model unit is ``millimeter`` (section 3.4);
- one ``<object>`` and one build ``<item>`` per connected part, so a slot plate
  with separate islands gives several objects;
- one ``<basematerials>`` group whose ``<base name=...>`` is the design's
  material. The colour has no effect on the print, so the name records intent
  only;
- the well-known metadata ``Title``, ``Application``, ``Description`` and
  ``CreationDate``, plus thickness, technique and material under this
  project's own namespace, because the specification requires every other
  metadata name to carry a namespace prefix (section 3.4.1).

STL (binary) has no unit and no material, so the endpoint puts the thickness
and the material in the file name.

Public API:
    composition_sheet_thickness_mm(comp) -> float
    composition_sheet_material(comp) -> str
    extrude_geometry(geom, thickness_mm) -> list[trimesh.Trimesh]
    geometry_to_3mf_bytes(geom, thickness_mm, material, ...) -> bytes
    geometry_to_stl_bytes(geom, thickness_mm) -> bytes
"""
from __future__ import annotations

import datetime as _dt
import io
import math
import zipfile
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape, quoteattr

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
# Namespace for this project's own metadata names (3MF Core 1.4.0, 3.4.1).
FD_NS = "https://github.com/Jule-Labs/flexure-designer/3mf/2026/12"

# The value every compliant module uses when it has no explicit thickness.
_DEFAULT_THICKNESS_MM = 3.0
_DEFAULT_MATERIAL = "spring_steel"

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" '
    'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>\n"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
    "</Relationships>\n"
)


def _module_values(comp: Composition, key: str, default: object) -> dict[str, object]:
    """Map module id -> the value of ``key`` the solver uses for that module.

    Compliant modules fall back to the same default their mechanics use. Other
    modules (rigid stubs) count only when they declare the parameter.
    """
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS

    out: dict[str, object] = {}
    for mi in comp.modules:
        params = mi.parameters or {}
        if key in params:
            out[mi.instance_id] = params[key]
        elif mi.module_id in COMPLIANT_MODULE_IDS:
            out[mi.instance_id] = default
    return out


def composition_sheet_thickness_mm(comp: Composition) -> float:
    """Return the one sheet thickness that every module uses.

    Raises ValueError if no module gives a thickness, if any module's thickness
    is not a finite number greater than zero, or if the modules disagree: a
    single extrusion cannot represent two thicknesses, and picking one would be
    a guess.
    """
    raw = _module_values(comp, "out_of_plane_thickness_mm", _DEFAULT_THICKNESS_MM)
    if not raw:
        raise ValueError("no module gives a sheet thickness (out_of_plane_thickness_mm)")
    values: dict[str, float] = {}
    bad: list[str] = []
    for k, v in sorted(raw.items()):
        try:
            if isinstance(v, bool):
                raise TypeError
            t = float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            bad.append(f"{k} {v!r}")
            continue
        if not (math.isfinite(t) and t > 0):
            bad.append(f"{k} {v!r}")
            continue
        values[k] = t
    if bad:
        raise ValueError(
            "sheet thickness (out_of_plane_thickness_mm) must be a finite number "
            f"greater than 0 mm on every module; got {', '.join(bad)}. "
            "Set a positive thickness in mm before exporting a solid.")
    distinct = sorted(set(values.values()))
    if len(distinct) > 1:
        detail = ", ".join(f"{k} {v:g} mm" for k, v in sorted(values.items()))
        raise ValueError(
            "modules disagree on sheet thickness (out_of_plane_thickness_mm): "
            f"{detail}. Set one thickness for every module before exporting a solid.")
    return distinct[0]


def composition_sheet_material(comp: Composition) -> str:
    """Return the one material that every module uses.

    Raises ValueError if the modules disagree, for the same reason as the
    thickness. A composition with no material parameter uses the solver default.
    """
    values = {k: str(v) for k, v in _module_values(comp, "material", _DEFAULT_MATERIAL).items()}
    distinct = sorted(set(values.values()))
    if not distinct:
        return _DEFAULT_MATERIAL
    if len(distinct) > 1:
        detail = ", ".join(f"{k} {v}" for k, v in sorted(values.items()))
        raise ValueError(
            f"modules disagree on material: {detail}. "
            "Set one material for every module before exporting a solid.")
    return distinct[0]


def _polygons(geom) -> list:
    """Flatten a shapely Polygon / MultiPolygon / collection into Polygons."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    out: list = []
    for sub in getattr(geom, "geoms", []):
        out.extend(_polygons(sub))
    return out


def extrude_geometry(geom, thickness_mm: float) -> list:
    """Extrude each connected polygon of ``geom`` from z=0 to z=thickness_mm.

    Returns one closed, consistently wound ``trimesh.Trimesh`` per polygon.
    """
    import trimesh

    if not (math.isfinite(thickness_mm) and thickness_mm > 0):
        raise ValueError(f"sheet thickness must be > 0 mm; got {thickness_mm}")
    meshes = []
    for poly in _polygons(geom):
        mesh = trimesh.creation.extrude_polygon(poly, float(thickness_mm))
        mesh.merge_vertices()
        if mesh.volume < 0:
            mesh.invert()
        meshes.append(mesh)
    return meshes


def _num(v: float) -> str:
    return format(float(v), ".9g")


def _mesh_xml(mesh) -> str:
    verts = "".join(
        f'<vertex x="{_num(x)}" y="{_num(y)}" z="{_num(z)}"/>' for x, y, z in mesh.vertices)
    tris = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in mesh.faces)
    return f"<mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh>"


def geometry_to_3mf_bytes(
    geom,
    thickness_mm: float,
    material: str,
    *,
    title: str = "Flexure",
    technique: str = "raw",
    application: str = "flexure-designer",
    creation_date: str | None = None,
) -> bytes:
    """Write ``geom`` extruded to ``thickness_mm`` as a core-spec 3MF package.

    Raises ValueError for an empty outline: a 3MF build needs at least one item.
    """
    meshes = extrude_geometry(geom, thickness_mm)
    if not meshes:
        raise ValueError("the outline is empty; there is nothing to export")
    if creation_date is None:
        creation_date = _dt.date.today().isoformat()

    description = (
        f"Flat sheet part, {thickness_mm:g} mm thick, outline in XY, extruded along +Z. "
        f"Material: {material}. Outline technique: {technique}. "
        "No print settings are included.")
    meta = [
        ("Title", title),
        ("Application", application),
        ("Description", description),
        ("CreationDate", creation_date),
        ("fd:sheet_thickness_mm", _num(thickness_mm)),
        ("fd:material", material),
        ("fd:technique", technique),
    ]
    meta_xml = "".join(
        f'<metadata name={quoteattr(k)}>{escape(v)}</metadata>' for k, v in meta)

    objects = []
    items = []
    for i, mesh in enumerate(meshes):
        oid = i + 2  # id 1 is the base-material group
        objects.append(
            f'<object id="{oid}" type="model" pid="1" pindex="0" '
            f'name={quoteattr(f"part {i + 1}")}>{_mesh_xml(mesh)}</object>')
        items.append(f'<item objectid="{oid}"/>')

    model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE_NS}" xmlns:fd="{FD_NS}">'
        f"{meta_xml}"
        "<resources>"
        f'<basematerials id="1"><base name={quoteattr(material)} displaycolor="#B0BEC5FF"/>'
        "</basematerials>"
        f"{''.join(objects)}"
        "</resources>"
        f"<build>{''.join(items)}</build>"
        "</model>\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _RELS)
        zf.writestr("3D/3dmodel.model", model)
    return buf.getvalue()


def geometry_to_stl_bytes(geom, thickness_mm: float) -> bytes:
    """Write ``geom`` extruded to ``thickness_mm`` as one binary STL (all parts)."""
    import trimesh

    meshes = extrude_geometry(geom, thickness_mm)
    if not meshes:
        raise ValueError("the outline is empty; there is nothing to export")
    mesh = meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)
    return bytes(mesh.export(file_type="stl"))
