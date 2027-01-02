"""TDD tests for builder DXF export (Part 1 + 2 + 3).

Tests:
1. test_outline_is_connected_for_lever — composition_outline returns a single
   connected Polygon with positive area for lever_amplifier.
2. test_dxf_bytes_valid_for_examples — for every example, composition_to_dxf_bytes
   returns non-empty bytes parseable by ezdxf, with ≥1 LWPOLYLINE entity.
3. test_export_endpoint — POST /api/builder/export/dxf returns 200, Content-Disposition
   attachment header, and non-empty body.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration
from flexure_designer_gen3.builder.examples import get_example, list_examples
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.export import (
    composition_outline,
    composition_to_dxf_bytes,
    composition_to_svg_bytes,
)


# ---------------------------------------------------------------------------
# 1. Outline union: lever_amplifier should yield one connected polygon.
# ---------------------------------------------------------------------------


def test_outline_is_connected_for_lever() -> None:
    """lever_amplifier has 3 overlapping rectangles → union is one Polygon."""
    comp = get_example("lever_amplifier")
    geom = composition_outline(comp)

    assert not geom.is_empty, "composition_outline returned an empty geometry for lever_amplifier"
    assert geom.area > 0, f"geometry area should be positive, got {geom.area}"
    assert geom.geom_type == "Polygon", (
        f"lever_amplifier should union to a single Polygon, got {geom.geom_type!r}"
    )


# ---------------------------------------------------------------------------
# 2. DXF bytes valid for every example.
# ---------------------------------------------------------------------------


def test_dxf_bytes_valid_for_examples() -> None:
    """For each example, composition_to_dxf_bytes produces valid ezdxf-parseable output
    with at least one LWPOLYLINE entity in model space.
    """
    import ezdxf  # type: ignore

    for info in list_examples():
        example_id = info["id"]
        comp = get_example(example_id)
        data = composition_to_dxf_bytes(comp)

        assert isinstance(data, bytes), f"{example_id}: expected bytes, got {type(data)}"
        assert len(data) > 0, f"{example_id}: DXF bytes are empty"

        # Parse back with ezdxf.
        doc = ezdxf.read(io.StringIO(data.decode("utf-8")))
        msp = doc.modelspace()
        lwpolylines = [e for e in msp if e.dxftype() == "LWPOLYLINE"]
        assert len(lwpolylines) >= 1, (
            f"{example_id}: expected ≥1 LWPOLYLINE in modelspace, found {len(lwpolylines)}"
        )


# ---------------------------------------------------------------------------
# 3. HTTP endpoint (TestClient).
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    """Return a TestClient or skip if dependencies are unavailable."""
    try:
        from fastapi.testclient import TestClient
        from flexure_designer_gen3.server import app
        return TestClient(app)
    except ImportError:
        pytest.skip("fastapi.testclient not available")


def test_export_endpoint(client) -> None:
    """POST /api/builder/export/dxf returns 200 + attachment header + non-empty body."""
    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)

    response = client.post("/api/builder/export/dxf", json=payload)
    assert response.status_code == 200, (
        f"Expected 200, got {response.status_code}: {response.text}"
    )

    # Content-Disposition must be an attachment.
    cd = response.headers.get("content-disposition", "")
    assert "attachment" in cd, f"Expected attachment in Content-Disposition, got: {cd!r}"
    assert "flexure.dxf" in cd, f"Expected 'flexure.dxf' in Content-Disposition, got: {cd!r}"

    # Body must be non-empty.
    assert len(response.content) > 0, "Response body is empty"


# ---------------------------------------------------------------------------
# 4. SVG export — well-formed vector outline for every example.
# ---------------------------------------------------------------------------


def test_svg_bytes_valid_for_examples() -> None:
    """For each example, composition_to_svg_bytes returns well-formed SVG with a
    viewBox and at least one <path> carrying a non-empty 'd'."""
    for info in list_examples():
        example_id = info["id"]
        comp = get_example(example_id)
        data = composition_to_svg_bytes(comp)

        assert isinstance(data, bytes), f"{example_id}: expected bytes, got {type(data)}"
        assert len(data) > 0, f"{example_id}: SVG bytes are empty"

        # Well-formed XML rooted at <svg> with a viewBox.
        root = ET.fromstring(data.decode("utf-8"))
        assert root.tag.endswith("svg"), f"{example_id}: root is not <svg>: {root.tag!r}"
        assert root.get("viewBox"), f"{example_id}: SVG missing viewBox"

        paths = [el for el in root.iter() if el.tag.endswith("path")]
        assert len(paths) >= 1, f"{example_id}: expected ≥1 <path>, found {len(paths)}"
        assert any((p.get("d") or "").strip() for p in paths), (
            f"{example_id}: no <path> has a non-empty 'd'"
        )


def test_svg_export_endpoint(client) -> None:
    """POST /api/builder/export/svg returns 200 + attachment header + non-empty body."""
    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)

    response = client.post("/api/builder/export/svg", json=payload)
    assert response.status_code == 200, (
        f"Expected 200, got {response.status_code}: {response.text}"
    )

    cd = response.headers.get("content-disposition", "")
    assert "attachment" in cd, f"Expected attachment in Content-Disposition, got: {cd!r}"
    assert "flexure.svg" in cd, f"Expected 'flexure.svg' in Content-Disposition, got: {cd!r}"

    assert len(response.content) > 0, "Response body is empty"


def test_geometry_bytes_match_composition_bytes() -> None:
    """The refactor delegates correctly: geometry_to_* on the composition outline
    matches composition_to_*. SVG is deterministic (byte-equal); DXF embeds a
    random per-document fingerprint GUID, so compare structurally instead."""
    import ezdxf
    from flexure_designer_gen3.builder.export import (
        geometry_to_dxf_bytes, geometry_to_svg_bytes,
    )
    comp = get_example("parallel_guide")
    geom = composition_outline(comp)
    # SVG: byte-identical.
    assert geometry_to_svg_bytes(geom) == composition_to_svg_bytes(comp)
    # DXF: same LWPOLYLINE count (bytes differ only by the fingerprint GUID).
    def _n_lwpolyline(data: bytes) -> int:
        return sum(
            1 for e in ezdxf.read(io.StringIO(data.decode("utf-8"))).modelspace()
            if e.dxftype() == "LWPOLYLINE"
        )
    n_geom = _n_lwpolyline(geometry_to_dxf_bytes(geom))
    n_comp = _n_lwpolyline(composition_to_dxf_bytes(comp))
    assert n_geom == n_comp >= 1, f"DXF LWPOLYLINE mismatch: {n_geom} vs {n_comp}"


@pytest.mark.parametrize("route", ["dxf", "svg", "stl", "3mf", "print"])
@pytest.mark.parametrize(
    "technique,with_holes,expected",
    [("raw", True, "4"), ("wire_edm", True, "4"), ("raw", False, None),
     ("wire_edm", False, None), ("fdm", True, None), ("slot_plate_edm", True, None)],
)
def test_export_omitted_mounting_holes(client, route, technique, with_holes, expected) -> None:
    """Only count saved holes skipped by the selected export technique."""
    from dataclasses import replace
    from flexure_designer_gen3.builder.fabrication import default_mounting_holes

    comp = get_example("parallel_guide")
    if with_holes:
        comp = replace(comp, mounting_holes=default_mounting_holes(comp))
    url = f"/api/builder/export/{route}?technique={technique}"
    if technique == "wire_edm":
        url += "&min_slot_mm=5"
    response = client.post(url, json=composition_to_dict(comp))
    assert response.status_code == 200, response.text
    assert response.headers.get("x-flexure-omitted-holes") == expected
    if technique == "wire_edm":
        assert "x-flexure-limit-warning" in response.headers


def test_export_dxf_fdm_technique(client) -> None:
    """technique=fdm returns the framed part (more entities than raw)."""
    import ezdxf, io as _io
    from flexure_designer_gen3.builder.examples import get_example as _ge
    from flexure_designer_gen3.builder.fabrication import default_mounting_holes
    from dataclasses import replace
    comp = _ge("precision_reducer")
    comp = replace(comp, mounting_holes=default_mounting_holes(comp))
    payload = composition_to_dict(comp)

    raw = client.post("/api/builder/export/dxf?technique=raw", json=payload)
    fdm = client.post("/api/builder/export/dxf?technique=fdm", json=payload)
    assert raw.status_code == 200 and fdm.status_code == 200
    n_raw = sum(1 for e in ezdxf.read(_io.StringIO(raw.content.decode())).modelspace())
    n_fdm = sum(1 for e in ezdxf.read(_io.StringIO(fdm.content.decode())).modelspace())
    assert n_fdm > n_raw, f"fdm should add frame+holes entities: raw={n_raw} fdm={n_fdm}"


def test_default_holes_endpoint(client) -> None:
    from flexure_designer_gen3.builder.examples import get_example as _ge
    comp = _ge("precision_reducer")
    r = client.post("/api/builder/frame/default_holes", json=composition_to_dict(comp))
    assert r.status_code == 200
    holes = r.json()["mounting_holes"]
    assert len(holes) == 4
    assert {"id", "x_mm", "y_mm", "diameter_mm"} <= set(holes[0].keys())


def test_export_dxf_wire_edm_technique(client) -> None:
    """technique=wire_edm returns a part distinct from raw."""
    from flexure_designer_gen3.builder.examples import get_example as _ge
    comp = _ge("parallel_guide")
    payload = composition_to_dict(comp)
    raw = client.post("/api/builder/export/dxf?technique=raw", json=payload)
    we = client.post("/api/builder/export/dxf?technique=wire_edm", json=payload)
    assert raw.status_code == 200 and we.status_code == 200
    import ezdxf, io as _io
    def _n(resp):
        return sum(1 for e in ezdxf.read(_io.StringIO(resp.content.decode())).modelspace()
                   if e.dxftype() == "LWPOLYLINE")
    n_raw, n_we = _n(raw), _n(we)
    # wire_edm adds interior slot loops -> structurally more entities than the bare
    # raw outline. (DXF bytes always differ by a random fingerprint GUID, so compare
    # structure, not bytes.)
    assert n_we > n_raw >= 1, f"wire_edm should add slot loops vs raw: raw={n_raw} we={n_we}"
