import csv
import xml.etree.ElementTree as ET

import pytest

from flexure_designer_gen3.builder.width_coupon import coupon_svg
from flexure_designer_gen3.cli import main


def test_coupon_structure_and_labels():
    root = ET.fromstring(coupon_svg((1.0, 2.0), 3.0, "laser"))
    assert root.attrib["width"].endswith("mm")
    assert root.attrib["height"].endswith("mm")
    assert root.attrib["viewBox"]
    cut = root.find(".//*[@id='cut']")
    engrave = root.find(".//*[@id='engrave']")
    assert cut is not None and engrave is not None
    assert len(cut.findall(".//{*}rect")) == 1
    paths = cut.findall(".//{*}path")
    assert len(paths) == 8
    assert {p.attrib["id"] for p in paths} == {
        f"{label}-{edge}" for label in ("L1", "N1", "L2", "N2") for edge in ("top", "bottom")
    }
    for p in paths:
        d = p.attrib["d"]
        assert d.startswith("M ") and d.endswith(" Z")
        assert d.count(" Z") == 1
    labels = " ".join(t.text or "" for t in engrave.findall(".//{*}text"))
    assert all(label in labels for label in ("L1", "N1", "L2", "N2", "1.0", "2.0"))


def test_slot_geometry_web_and_arc():
    widths = (0.3, 0.6, 1.0, 0.3)
    root = ET.fromstring(coupon_svg(widths, 3.0, "laser"))
    paths = {p.attrib["id"]: p.attrib["d"].split() for p in root.findall(".//{*}path")}
    for i, width in enumerate(widths, 1):
        for profile, radius in (("L", 0), ("N", 3)):
            faces = []
            for edge, sweep in (("top", "1"), ("bottom", "0")):
                path = paths[f"{profile}{i}-{edge}"]
                left = float(path[1])
                assert float(path[4]) - left == 18
                face = float(path[path.index("V") + 1])
                faces.append(face)
                if radius:
                    arc = path.index("A")
                    assert path[arc + 1 : arc + 6] == ["3", "3", "0", "0", sweep]
                    assert float(path[arc - 1]) == left + 12
                    assert float(path[arc + 6]) == left + 6
                    assert float(path[arc + 7]) == face
                else:
                    assert "A" not in path
            assert faces[1] - faces[0] - 2 * radius == pytest.approx(width)


@pytest.mark.parametrize("process", ["laser", "wire_edm", "waterjet"])
def test_export_and_preserve_measurements(tmp_path, process, capsys):
    out = tmp_path / "run"
    args = [
        "width-coupon",
        "--process",
        process,
        "--widths",
        "0.8",
        "0.4",
        "0.8",
        "--thickness",
        "3",
        "--out",
        str(out),
    ]
    assert main(args) == 0
    assert not (out / "coupon.dxf").exists()
    root = ET.parse(out / "coupon.svg").getroot()
    assert root.attrib["viewBox"] == "0 0 78 44.6"
    assert process in root.find("{*}title").text
    labels = {t.text for t in root.findall(".//{*}text")}
    sheet = out / "measurements.csv"
    with sheet.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 6
    assert {f"{r['specimen_id']} {r['nominal_width_mm']} mm" for r in rows} == labels
    assert all(r["process"] == process for r in rows)
    sheet.write_text("existing observations")
    assert main(args) == 2
    assert sheet.read_text() == "existing observations"
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["nan", "inf", "0", "-1"])
def test_invalid_width_writes_nothing(tmp_path, bad, capsys):
    out = tmp_path / "invalid"
    assert (
        main(
            [
                "width-coupon",
                "--process",
                "laser",
                "--widths",
                bad,
                "--thickness",
                "3",
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()
    assert "finite positive" in capsys.readouterr().err


@pytest.mark.parametrize("widths,thickness", [((0,), 1), ((-1,), 1), ((1,), 0), ((1,), -1)])
def test_rejects_nonpositive_dimensions(widths, thickness):
    with pytest.raises(ValueError):
        coupon_svg(widths, thickness, "laser")


def test_dxf_round_trip_matches_coupon_and_measurement_ids(tmp_path):
    import ezdxf
    from ezdxf import bbox

    out = tmp_path / "drawing"
    widths = (0.3, 0.8, 1.0, 0.3)
    args = [
        "width-coupon",
        "--process",
        "wire_edm",
        "--thickness",
        "3",
        "--widths",
        *map(str, widths),
        "--out",
        str(out),
        "--dxf",
    ]
    assert main(args) == 0
    doc = ezdxf.readfile(out / "coupon.dxf")
    assert doc.units == ezdxf.units.MM
    assert not doc.audit().errors
    model = doc.modelspace()
    cuts = model.query('LWPOLYLINE[layer=="CUT"]')
    texts = model.query('TEXT[layer=="ENGRAVE"]')
    assert len(model) == len(cuts) + len(texts)
    assert len(cuts) == 4 * len(widths) + 1 and all(e.closed for e in cuts)
    svg = ET.parse(out / "coupon.svg").getroot()
    _, _, length, height = map(float, svg.attrib["viewBox"].split())
    outline = bbox.extents([cuts[-1]])
    assert tuple(outline.extmin) == (0, 0, 0)
    assert tuple(outline.extmax) == (length, height, 0)
    with (out / "measurements.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    for label, svg_text, row in zip(texts, svg.findall(".//{*}text"), rows, strict=True):
        assert (
            label.dxf.text == svg_text.text == f"{row['specimen_id']} {row['nominal_width_mm']} mm"
        )
        assert label.dxf.align_point.x == float(svg_text.attrib["x"])
        assert label.dxf.align_point.y == pytest.approx(height - float(svg_text.attrib["y"]))
    for i, width in enumerate(widths):
        leaf_top, leaf_bottom, notch_top, notch_bottom = cuts[4 * i : 4 * i + 4]
        assert not leaf_top.has_arc and not leaf_bottom.has_arc
        for top, bottom in ((leaf_top, leaf_bottom), (notch_top, notch_bottom)):
            upper, lower = bbox.extents([top]), bbox.extents([bottom])
            assert upper.size.x == lower.size.x == 18
            assert upper.extmin.y - lower.extmax.y == pytest.approx(width)
        for notch in (notch_top, notch_bottom):
            (arc,) = [e for e in notch.virtual_entities() if e.dxftype() == "ARC"]
            assert arc.dxf.radius == pytest.approx(3)
            assert (arc.dxf.end_angle - arc.dxf.start_angle) % 360 == pytest.approx(180)
    sheet = out / "measurements.csv"
    sheet.write_text("existing observations")
    assert main(args) == 2
    assert sheet.read_text() == "existing observations"
