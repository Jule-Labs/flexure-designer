"""The print ZIP: the standard 3MF plus PRINT.md (issue #38)."""
from __future__ import annotations

import io
import zipfile

import pytest
from shapely.geometry import MultiPolygon, box

import flexure_designer_gen3.builder  # noqa: F401 - registers modules
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.examples import get_example, list_examples
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.export_3mf import (
    composition_sheet_material,
    composition_sheet_thickness_mm,
    geometry_to_3mf_bytes,
)
from flexure_designer_gen3.builder.fabrication import refine_for_fdm
from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, MATERIALS, with_material
from flexure_designer_gen3.builder.print_package import (
    _WIDTH_PARAMETER,
    _wall_loops,
    flexure_widths,
    print_notes,
    print_package_bytes,
    print_warnings,
)
from flexure_designer_gen3.builder.registry import list_catalog

SECTIONS = ("## Warnings for this design", "## Orientation", "## Walls", "## Material",
            "## Suggested settings")


def _printable(width_mm: float = 1.0, material: str = "petg"):
    """The parallel guide as a printed part: both blades ``width_mm`` wide."""
    comp = with_material(get_example("parallel_guide"), material)
    for module in comp.modules:
        if module.module_id in COMPLIANT_MODULE_IDS:
            module.parameters["thickness_mm"] = width_mm
    return comp


def _warnings(comp, geom=None, technique="fdm"):
    geom = refine_for_fdm(comp) if geom is None else geom
    return print_warnings(comp, geom, composition_sheet_thickness_mm(comp),
                          composition_sheet_material(comp), technique)


def test_every_compliant_module_has_a_width_parameter() -> None:
    """A new flexure module must be added here, or PRINT.md would leave it out."""
    assert set(_WIDTH_PARAMETER) == set(COMPLIANT_MODULE_IDS)
    parameters = {e.id: {p.name for p in e.parameters} for e in list_catalog()}
    for module_id, (key, _default) in _WIDTH_PARAMETER.items():
        assert key in parameters[module_id]


@pytest.mark.parametrize("example_id", [e["id"] for e in list_examples()])
def test_zip_holds_the_standard_3mf_and_the_notes(example_id: str) -> None:
    comp = get_example(example_id)
    geom = composition_outline(comp)
    t, material = composition_sheet_thickness_mm(comp), composition_sheet_material(comp)
    with zipfile.ZipFile(io.BytesIO(print_package_bytes(comp, geom, t, material))) as zf:
        assert zf.namelist() == ["flexure.3mf", "PRINT.md"]
        inner, notes = zf.read("flexure.3mf"), zf.read("PRINT.md").decode("utf-8")
    alone = geometry_to_3mf_bytes(geom, t, material)
    with zipfile.ZipFile(io.BytesIO(inner)) as a, zipfile.ZipFile(io.BytesIO(alone)) as b:
        assert a.namelist() == b.namelist()  # no slicer project files
        assert a.read("3D/3dmodel.model") == b.read("3D/3dmodel.model")
    for heading in SECTIONS:
        assert heading in notes
    for name, width in flexure_widths(comp):
        assert f"| {name} | {width:g} |" in notes
    assert f"{MATERIALS[material].E_mpa:g} MPa" in notes


def test_wall_loops_fill_the_width() -> None:
    # Two 0.4 mm lines per loop.
    assert [_wall_loops(w) for w in (0.3, 0.8, 0.81, 1.6, 2.0)] == [1, 1, 2, 2, 3]
    comp = _printable(1.0)
    comp.modules[-1].parameters.setdefault("thickness_mm", 1.0)
    notes = print_notes(comp, refine_for_fdm(comp), 3.0, "petg", "fdm")
    assert "Set **2 wall loops** or more" in notes


def test_stiffness_note_uses_the_cube_of_the_width() -> None:
    notes = print_notes(_printable(1.0), box(0, 0, 10, 10), 3.0, "petg", "fdm")
    assert "±0.10 mm" in notes and "27 % softer to 33 % stiffer" in notes  # 1.1³ and 0.9³


def test_a_printable_design_has_no_warning() -> None:
    comp = _printable(1.0)
    assert _warnings(comp) == []
    notes = print_notes(comp, refine_for_fdm(comp), 3.0, "petg", "fdm")
    assert "None of the app's print checks found a problem" in notes


def test_warnings_are_specific_to_the_design() -> None:
    (thin,) = _warnings(_printable(0.5))
    assert "0.8 mm" in thin and "left_blade (0.5 mm)" in thin
    (metal,) = _warnings(_printable(1.0, "spring_steel"))
    assert "spring_steel" in metal and "validate the design again" in metal
    comp = _printable(3.0)
    assert any("as wide as the part is tall" in w for w in _warnings(comp))


def test_outline_warnings() -> None:
    comp = _printable(1.0)
    assert "no frame" in _warnings(comp, technique="raw")[0]
    assert "another process (slot plate, laser)" in _warnings(comp, technique="slot_plate_laser")[0]
    slotted = box(0, 0, 20, 10).difference(box(5, 4, 15, 4.5))
    (gap,) = _warnings(comp, slotted)
    assert "(10.0, 4.2)" in gap
    (parts,) = _warnings(comp, MultiPolygon([box(0, 0, 5, 5), box(10, 0, 15, 5)]))
    assert "2 separate parts" in parts


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app
    return TestClient(app)


@pytest.mark.parametrize("technique", ["raw", "fdm", "slot_plate_fdm"])
def test_route(client, technique: str) -> None:
    payload = composition_to_dict(_printable(1.0))
    r = client.post(f"/api/builder/export/print?technique={technique}", json=payload)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert 'filename="flexure-print.zip"' in r.headers["content-disposition"]
    alone = client.post(f"/api/builder/export/3mf?technique={technique}", json=payload)
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        inner = zf.read("flexure.3mf")
        assert "petg" in zf.read("PRINT.md").decode("utf-8")
    with (zipfile.ZipFile(io.BytesIO(inner)) as a,
          zipfile.ZipFile(io.BytesIO(alone.content)) as b):
        assert a.read("3D/3dmodel.model") == b.read("3D/3dmodel.model")


def test_route_refuses_what_the_3mf_route_refuses(client) -> None:
    payload = composition_to_dict(_printable(1.0))
    blades = [m for m in payload["modules"] if "blade" in m["module_id"]]
    blades[0]["parameters"] = {**blades[0]["parameters"], "out_of_plane_thickness_mm": 5.0}
    r = client.post("/api/builder/export/print", json=payload)
    assert r.status_code == 422 and "disagree on sheet thickness" in r.json()["detail"]


@pytest.mark.parametrize("name,xy,z", [("pla", "52.3", "40.5"), ("petg", "50.8", "42.8")])
def test_print_notes_distinguish_tensile_data_from_yield(name, xy, z):
    comp = _printable(material=name)
    notes = print_notes(comp, refine_for_fdm(comp), 3.0, name, "fdm")
    assert f"PolyLite {name.upper()}" in notes
    assert f"{xy} MPa in X-Y and {z} MPa in Z" in notes
    assert "do not establish yield" in notes
    assert f"yield strength of {MATERIALS[name].yield_mpa:g} MPa" in notes
