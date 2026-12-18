"""3MF and STL export of the builder outline (issue #37).

Checks:
1. Every built-in example exports a 3MF in millimetres whose meshes are closed,
   consistently wound and outward facing, with volume = outline area x thickness.
2. The solid is the DXF outline of the same technique: the mesh footprint area
   equals the DXF polygon area, and the bottom face reproduces the outline.
3. A slot plate with separate parts gives one object and one build item per part.
4. Mixed thickness or mixed material is refused with a clear message.
5. The STL route returns the same solid and names thickness and material.
6. Optional: lib3mf (the 3MF Consortium's reference library) reads the file
   with no warnings and reports every object manifold and oriented. Skipped
   when lib3mf is not installed (`uv run --with lib3mf pytest ...`).
"""
from __future__ import annotations

import copy
import io
import xml.etree.ElementTree as ET
import zipfile

import pytest
import trimesh
from shapely.geometry import MultiPolygon, Polygon

import flexure_designer_gen3.builder  # noqa: F401 - registers modules
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.examples import get_example, list_examples
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.export_3mf import (
    CORE_NS,
    FD_NS,
    composition_sheet_material,
    composition_sheet_thickness_mm,
    extrude_geometry,
    geometry_to_3mf_bytes,
)

NS = {"m": CORE_NS}


def _model(data: bytes) -> ET.Element:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= names
        return ET.fromstring(zf.read("3D/3dmodel.model"))


def _meshes(root: ET.Element) -> list[trimesh.Trimesh]:
    out = []
    for obj in root.findall("m:resources/m:object", NS):
        v = [[float(e.get(k)) for k in "xyz"]
             for e in obj.findall("m:mesh/m:vertices/m:vertex", NS)]
        f = [[int(e.get(k)) for k in ("v1", "v2", "v3")]
             for e in obj.findall("m:mesh/m:triangles/m:triangle", NS)]
        out.append(trimesh.Trimesh(vertices=v, faces=f, process=False))
    return out


def _check_solid(data: bytes, geom, thickness: float) -> ET.Element:
    root = _model(data)
    assert root.get("unit") == "millimeter"
    meshes = _meshes(root)
    assert meshes
    for m in meshes:
        assert m.is_watertight, "mesh has open edges"
        assert m.is_winding_consistent, "mesh winding is inconsistent"
        assert m.volume > 0, "normals point inward"
        assert m.bounds[0][2] == pytest.approx(0.0, abs=1e-9)
        assert m.bounds[1][2] == pytest.approx(thickness, rel=1e-9)
    volume = sum(m.volume for m in meshes)
    assert volume == pytest.approx(geom.area * thickness, rel=1e-6)
    return root


@pytest.mark.parametrize("example_id", [e["id"] for e in list_examples()])
def test_every_example_exports_a_closed_solid(example_id: str) -> None:
    comp = get_example(example_id)
    geom = composition_outline(comp)
    t = composition_sheet_thickness_mm(comp)
    data = geometry_to_3mf_bytes(geom, t, composition_sheet_material(comp))
    _check_solid(data, geom, t)


def test_metadata_and_material() -> None:
    comp = get_example("parallel_guide")
    geom = composition_outline(comp)
    data = geometry_to_3mf_bytes(geom, 4.0, "petg", technique="fdm", creation_date="2026-12-17")
    root = _model(data)
    meta = {e.get("name"): e.text for e in root.findall("m:metadata", NS)}
    for key in ("Title", "Application", "Description", "CreationDate"):
        assert meta.get(key), key
    assert meta["CreationDate"] == "2026-12-17"
    assert meta["fd:sheet_thickness_mm"] == "4"
    assert meta["fd:material"] == "petg"
    assert meta["fd:technique"] == "fdm"
    # Every non-well-known name is namespace-prefixed (3MF Core 1.4.0, 3.4.1).
    assert all(":" in k for k in meta if k not in ("Title", "Application", "Description",
                                                     "CreationDate"))
    raw = zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model").decode()
    assert f'xmlns:fd="{FD_NS}"' in raw
    bases = root.findall("m:resources/m:basematerials/m:base", NS)
    assert [b.get("name") for b in bases] == ["petg"]
    for obj in root.findall("m:resources/m:object", NS):
        assert obj.get("pid") == "1" and obj.get("pindex") == "0"


def test_bottom_face_is_the_outline() -> None:
    """The z=0 face of the solid is the 2D outline, in place (same polygon as the DXF)."""
    from shapely.ops import unary_union

    comp = get_example("lever_amplifier")
    geom = composition_outline(comp)
    (mesh,) = extrude_geometry(geom, 3.0)
    bottom = [Polygon(tri[:, :2]) for tri in mesh.triangles if abs(tri[:, 2]).max() < 1e-12]
    face = unary_union(bottom)
    assert face.symmetric_difference(geom).area < 1e-6 * geom.area


def test_one_object_and_build_item_per_part() -> None:
    a = Polygon([(0, 0), (10, 0), (10, 5), (0, 5)])
    b = Polygon([(20, 0), (30, 0), (30, 5), (20, 5)], holes=[[(22, 1), (24, 1), (24, 3), (22, 3)]])
    geom = MultiPolygon([a, b])
    data = geometry_to_3mf_bytes(geom, 2.0, "pla")
    root = _check_solid(data, geom, 2.0)
    objects = root.findall("m:resources/m:object", NS)
    items = root.findall("m:build/m:item", NS)
    assert len(objects) == len(items) == 2
    assert {o.get("id") for o in objects} == {i.get("objectid") for i in items}


def _two_blades_differ(key: str, a: object, b: object):
    """parallel_guide with its two blades given different values of ``key``.

    Edited through the serialised form: the example's blades share one parameter dict.
    """
    payload = copy.deepcopy(composition_to_dict(get_example("parallel_guide")))
    blades = [m for m in payload["modules"] if "blade" in m["module_id"]]
    assert len(blades) >= 2
    blades[0]["parameters"] = {**blades[0]["parameters"], key: a}
    blades[1]["parameters"] = {**blades[1]["parameters"], key: b}
    return composition_from_dict(payload)


def test_mixed_thickness_is_refused() -> None:
    comp = _two_blades_differ("out_of_plane_thickness_mm", 3.0, 5.0)
    with pytest.raises(ValueError, match="disagree on sheet thickness"):
        composition_sheet_thickness_mm(comp)


def _all_modules_thickness(value: object) -> dict:
    """parallel_guide payload with ``out_of_plane_thickness_mm`` = value on every module."""
    payload = copy.deepcopy(composition_to_dict(get_example("parallel_guide")))
    for m in payload["modules"]:
        m["parameters"] = {**(m.get("parameters") or {}), "out_of_plane_thickness_mm": value}
    return payload


_BAD_THICKNESS = [0, 0.0, -1.0, "nan", "inf", "-inf", "abc"]


@pytest.mark.parametrize("value", _BAD_THICKNESS)
def test_non_positive_or_non_finite_thickness_is_refused(value: object) -> None:
    comp = composition_from_dict(_all_modules_thickness(value))
    with pytest.raises(ValueError, match="finite number greater than 0 mm"):
        composition_sheet_thickness_mm(comp)


@pytest.mark.parametrize("value", [0.0, -1.0, float("nan"), float("inf")])
def test_extrude_refuses_bad_thickness(value: float) -> None:
    with pytest.raises(ValueError, match="must be > 0 mm"):
        extrude_geometry(Polygon([(0, 0), (1, 0), (1, 1)]), value)


def test_mixed_material_is_refused() -> None:
    comp = _two_blades_differ("material", "petg", "pla")
    with pytest.raises(ValueError, match="disagree on material"):
        composition_sheet_material(comp)


def test_empty_outline_is_refused() -> None:
    with pytest.raises(ValueError, match="empty"):
        geometry_to_3mf_bytes(Polygon(), 3.0, "pla")


# ---------------------------------------------------------------------------
# HTTP routes
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app
    return TestClient(app)


@pytest.mark.parametrize("technique", ["raw", "fdm", "slot_plate_fdm"])
def test_3mf_route_matches_dxf_outline(client, technique: str) -> None:
    """The 3MF solid has the area of the DXF outline of the same technique."""
    import ezdxf

    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)
    r = client.post(f"/api/builder/export/3mf?technique={technique}", json=payload)
    assert r.status_code == 200, r.text
    assert "flexure.3mf" in r.headers["content-disposition"]

    d = client.post(f"/api/builder/export/dxf?technique={technique}", json=payload)
    assert d.status_code == 200, d.text
    doc = ezdxf.read(io.StringIO(d.content.decode("utf-8")))
    rings = [Polygon([(p[0], p[1]) for p in e.get_points()])
             for e in doc.modelspace() if e.dxftype() == "LWPOLYLINE"]
    # Outer rings and holes alternate in the DXF; the even-odd area is the
    # symmetric difference of all rings.
    dxf_area = 0.0
    acc = Polygon()
    for ring in rings:
        acc = acc.symmetric_difference(ring)
    dxf_area = acc.area

    t = composition_sheet_thickness_mm(comp)
    meshes = _meshes(_model(r.content))
    assert sum(m.volume for m in meshes) == pytest.approx(dxf_area * t, rel=1e-6)


def test_stl_route(client) -> None:
    comp = get_example("parallel_guide")
    t = composition_sheet_thickness_mm(comp)
    mat = composition_sheet_material(comp)
    r = client.post("/api/builder/export/stl", json=composition_to_dict(comp))
    assert r.status_code == 200, r.text
    assert f'filename="flexure-{t:g}mm-{mat}.stl"' in r.headers["content-disposition"]
    mesh = trimesh.load(io.BytesIO(r.content), file_type="stl")
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(composition_outline(comp).area * t, rel=1e-6)


def test_route_refuses_mixed_thickness(client) -> None:
    comp = _two_blades_differ("out_of_plane_thickness_mm", 3.0, 5.0)
    for fmt in ("3mf", "stl"):
        r = client.post(f"/api/builder/export/{fmt}", json=composition_to_dict(comp))
        assert r.status_code == 422
        assert "disagree on sheet thickness" in r.json()["detail"]


@pytest.mark.parametrize("fmt", ["3mf", "stl"])
@pytest.mark.parametrize("value", _BAD_THICKNESS)
def test_route_refuses_bad_thickness(client, fmt: str, value: object) -> None:
    """Zero, negative, non-finite or non-numeric thickness is a 422, not a 500."""
    r = client.post(f"/api/builder/export/{fmt}", json=_all_modules_thickness(value))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "out_of_plane_thickness_mm" in detail
    assert "finite number greater than 0 mm" in detail
    assert "left_blade" in detail


# ---------------------------------------------------------------------------
# Reference reader (optional)
# ---------------------------------------------------------------------------


def test_lib3mf_strict_read(tmp_path) -> None:
    lib3mf = pytest.importorskip("lib3mf")
    comp = get_example("parallel_guide")
    geom = composition_outline(comp).union(
        Polygon([(500, 0), (510, 0), (510, 10), (500, 10)]))  # a second part
    path = tmp_path / "flexure.3mf"
    path.write_bytes(geometry_to_3mf_bytes(geom, 3.0, "petg"))

    wrapper = lib3mf.get_wrapper()
    model = wrapper.CreateModel()
    reader = model.QueryReader("3mf")
    reader.SetStrictModeActive(True)
    reader.ReadFromFile(str(path))
    assert reader.GetWarningCount() == 0
    assert model.GetUnit() == lib3mf.ModelUnit.MilliMeter
    it = model.GetMeshObjects()
    count = 0
    while it.MoveNext():
        mesh = it.GetCurrentMeshObject()
        assert mesh.IsManifoldAndOriented()
        count += 1
    assert count == 2
