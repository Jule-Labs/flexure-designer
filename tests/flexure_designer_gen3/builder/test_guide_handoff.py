"""Use the real Studio plate, stubbing only the expensive full verification verdict."""

import hashlib
import json
from pathlib import Path

import pytest
from shapely import affinity
from shapely.geometry import Point, Polygon

from flexure_designer_gen3.builder import studio
from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes
from flexure_designer_gen3.builder.guide_dxf import read_plate
from flexure_designer_gen3.builder.guide_handoff import handoff, load_guide

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"


@pytest.fixture(scope="module")
def plate():
    with studio.compliant_body_model():
        return studio._measure(load_guide(EXAMPLE))[1]


@pytest.fixture
def exported(tmp_path, monkeypatch, plate):
    guide = load_guide(EXAMPLE)
    monkeypatch.setattr(studio, "verify", lambda _: ({"verified": True, "status": "pass"}, plate))
    folder = tmp_path / "guide"
    handoff(guide, folder)
    return guide, folder


def test_read_back_nominal_guide(exported, plate):
    guide, folder = exported
    info = handoff(guide, folder, check=True)
    imported = read_plate((folder / "guide.dxf").read_bytes())
    assert imported.bounds == (0, 0, 150, 90)
    assert imported.equals(plate)
    assert info["thickness_mm"] == guide.depth == 3
    assert (info["material_id"], info["process"]) == ("Al6061T6", "laser")
    assert len(imported.interiors) == 7
    centers = {(4, 4), (146, 4), (4, 86), (146, 86)}
    assert {(h["x"], h["y"]) for h in info["mounting_holes_mm"]} == centers
    for ring in imported.interiors:
        hole = Polygon(ring)
        if hole.bounds[2] - hole.bounds[0] == pytest.approx(3.2):
            centers.remove((round(hole.centroid.x, 6), round(hole.centroid.y, 6)))
    assert not centers
    with pytest.raises(ValueError, match="new directory"):
        handoff(guide, folder)


@pytest.mark.parametrize("field", ["units", "revision", "thickness_mm", "verification"])
def test_missing_metadata(exported, field):
    guide, folder = exported
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    del manifest[field]
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="units|revision|Manifest"):
        handoff(guide, folder, check=True)


def test_different_revision_even_with_same_shape(exported):
    guide, folder = exported
    edited = guide.model_dump()
    edited["spec"]["max_force"] += 1
    with pytest.raises(ValueError, match="revision"):
        handoff(studio.Selection.model_validate(edited), folder, check=True)


def test_wrong_scale_even_with_updated_checksum(exported, plate):
    guide, folder = exported
    data = geometry_to_dxf_bytes(affinity.scale(plate, xfact=2, yfact=2, origin=(0, 0)))
    (folder / "guide.dxf").write_bytes(data)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["dxf_sha256"] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="outline"):
        handoff(guide, folder, check=True)


def test_verification_required_for_both_actions(exported, monkeypatch):
    guide, folder = exported
    monkeypatch.setattr(
        studio, "verify", lambda _: ({"verified": True, "status": "incomplete"}, None)
    )
    with pytest.raises(ValueError, match="did not pass"):
        handoff(guide, folder, check=True)
    other = folder.parent / "other"
    with pytest.raises(ValueError, match="did not pass"):
        handoff(guide, other)
    assert not other.exists()


def test_edited_drawing_rejected_before_solving(exported, monkeypatch):
    guide, folder = exported
    (folder / "guide.dxf").write_bytes(b"edited")
    monkeypatch.setattr(studio, "verify", lambda _: pytest.fail("unexpected solve"))
    with pytest.raises(ValueError, match="DXF"):
        handoff(guide, folder, check=True)


def test_boolean_cannot_replace_numeric_stroke(exported):
    guide, folder = exported
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    assert manifest["verification"]["stroke_mm"] == manifest["selection"]["spec"]["stroke"] == 1
    manifest["verification"]["stroke_mm"] = manifest["selection"]["spec"]["stroke"] = True
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Manifest"):
        handoff(guide, folder, check=True)


@pytest.mark.parametrize("x,radius", [(4.1, 1.6), (4, 1.5), (4, None)])
def test_shared_plate_and_drawing_error_rejected(exported, plate, monkeypatch, x, radius):
    guide, folder = exported
    wrong = plate.union(Point(4, 4).buffer(1.6, quad_segs=32))
    if radius is not None:
        wrong = wrong.difference(Point(x, 4).buffer(radius, quad_segs=32))
    monkeypatch.setattr(studio, "verify", lambda _: ({"verified": True, "status": "pass"}, wrong))
    other = folder.parent / "other"
    with pytest.raises(ValueError, match=r"mounting hole at \(4, 4\).*3.2"):
        handoff(guide, other)
    assert not other.exists()

    data = geometry_to_dxf_bytes(wrong)
    (folder / "guide.dxf").write_bytes(data)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["dxf_sha256"] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="mounting hole"):
        handoff(guide, folder, check=True)


def test_custom_holes_match_once_each(tmp_path, monkeypatch):
    data = load_guide(EXAMPLE).model_dump()
    holes = [{"x": 4.25, "y": 5.5, "diameter": 2.8}, {"x": 145.5, "y": 86, "diameter": 3.6}]
    data["spec"]["holes"] = holes
    guide = studio.Selection.model_validate(data)
    with studio.compliant_body_model():
        plate = studio._measure(guide)[1]
    monkeypatch.setattr(studio, "verify", lambda _: ({"verified": True, "status": "pass"}, plate))
    folder = tmp_path / "custom"
    handoff(guide, folder)
    assert handoff(guide, folder, check=True)["mounting_holes_mm"] == holes

    data["spec"]["holes"].append(holes[0])
    duplicate = studio.Selection.model_validate(data)
    with pytest.raises(ValueError, match="distinct mounting hole"):
        handoff(duplicate, tmp_path / "duplicate")


@pytest.mark.parametrize(
    "original, replacement",
    [
        ('"version": 1', '"version": 99, "version": 1'),
        ('"max_force": 30', r'"max_\u0066orce": 5, "max_force": 30'),
        ('"version": 1', '"version": true'),
        ('"version": 1', '"version": 1, "version": 1'),
    ],
)
def test_ambiguous_project_rejected(tmp_path, original, replacement):
    path = tmp_path / "project.json"
    text = EXAMPLE.read_text(encoding="utf-8")
    assert original in text
    path.write_text(text.replace(original, replacement, 1), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate|version"):
        load_guide(path)


@pytest.mark.parametrize(
    "key, value",
    [("units", '"inch"'), ("revision", '"old"'), ("thickness_mm", "6"), ("status", '"fail"')],
)
def test_repeated_manifest_fields_rejected_before_solving(exported, monkeypatch, key, value):
    guide, folder = exported
    path = folder / "manifest.json"
    text = path.read_text(encoding="utf-8")
    field = f'"{key}":'
    assert field in text
    path.write_text(text.replace(field, f"{field} {value}, {field}", 1), encoding="utf-8")
    monkeypatch.setattr(studio, "verify", lambda _: pytest.fail("unexpected verification"))
    with pytest.raises(ValueError, match=f"Duplicate.*{key}"):
        handoff(guide, folder, check=True)
