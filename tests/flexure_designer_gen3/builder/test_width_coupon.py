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
