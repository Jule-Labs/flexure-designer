"""Synthetic CSV fixtures only. No physical coupon measurements."""

import csv
import io
import json

import pytest

from flexure_designer_gen3.builder.width_coupon import coupon_svg
from flexure_designer_gen3.builder.width_review import review_widths
from flexure_designer_gen3.cli import main

HEADER = (
    "specimen_id,profile,nominal_width_mm,stock_thickness_mm,process,material,setup,"
    "instrument_resolution_mm,survived,width_1_mm,width_2_mm,width_3_mm,damage,notes"
)


def sheet(*rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=HEADER.split(","))
    writer.writeheader()
    for i, row in enumerate(rows, 1):
        defaults = {
            "specimen_id": f"L{i}",
            "profile": "leaf",
            "nominal_width_mm": 0.6,
            "stock_thickness_mm": 3,
            "process": "laser",
        }
        writer.writerow(defaults | row)
    stream.seek(0)
    return stream


def test_blank_template_has_no_implied_survival_or_width():
    result = review_widths(sheet({}, {"specimen_id": "N1", "profile": "notch"}))
    assert [g["profile"] for g in result["groups"]] == ["leaf", "notch"]
    for group in result["groups"]:
        assert (group["unrecorded"], group["survived"], group["failed"]) == (1, 0, 0)
        (row,) = group["specimens"]
        assert row["readings_mm"] == [None] * 3
        assert row["mean_error_mm"] is None


def test_repeat_status_and_signed_errors_are_per_specimen():
    complete = {"survived": "YES", "width_1_mm": 0.58, "width_2_mm": 0.59, "width_3_mm": 0.6}
    (group,) = review_widths(
        sheet(
            complete | {"damage": "warp", "instrument_resolution_mm": 0.01},
            complete | {"width_1_mm": 0.64},
            complete | {"width_1_mm": 0.61},
            {"survived": "no", "damage": "missing"},
            {"survived": "1", "width_2_mm": 0.55},
            complete | {"survived": ""},
        )
    )["groups"]
    assert (group["survived"], group["failed"], group["unrecorded"]) == (4, 1, 1)
    first, high, centered, failed, partial, unknown = group["specimens"]
    assert first["damage"] == "warp" and first["instrument_resolution_mm"] == 0.01
    assert (first["minimum_mm"], first["maximum_mm"]) == (0.58, 0.6)
    assert first["mean_error_mm"] == -0.01
    assert high["mean_error_mm"] == 0.01
    assert centered["mean_error_mm"] == 0
    assert partial["readings_mm"] == [None, 0.55, None]
    for row in (failed, partial, unknown):
        assert row["mean_error_mm"] is row["minimum_mm"] is row["maximum_mm"] is None


def test_separate_material_setup_process_and_dimensions():
    rows = [
        {},
        {"setup": "B"},
        {"material": "sample"},
        {"process": "waterjet"},
        {"process": "wire_edm"},
        {"stock_thickness_mm": 2},
        {"nominal_width_mm": 0.5},
    ]
    assert len(review_widths(sheet(*rows))["groups"]) == len(rows)


@pytest.mark.parametrize(
    "bad,reason",
    [
        ({"width_1_mm": "NaN"}, "width_1_mm"),
        ({"instrument_resolution_mm": 0}, "resolution"),
        ({"stock_thickness_mm": "inf"}, "stock_thickness"),
        ({"nominal_width_mm": -1}, "nominal"),
        ({"survived": "no", "width_1_mm": 0.6}, "failed"),
        ({"survived": "maybe"}, "survived"),
        ({"profile": "other"}, "profile"),
        ({"process": "unknown"}, "process"),
        ({"specimen_id": "L1"}, "duplicate"),
        ({"specimen_id": " "}, "specimen_id"),
    ],
)
def test_bad_row_identifies_line(bad, reason):
    with pytest.raises(ValueError, match=f"line 3: .*{reason}"):
        review_widths(sheet({}, bad))


@pytest.mark.parametrize(
    "data",
    [
        HEADER,
        "width,force\n1,2",
        HEADER + ",damage\n",
        HEADER + "\nL1,leaf",
        HEADER + '\n"unterminated',
    ],
)
def test_bad_file_has_no_partial_report(tmp_path, capsys, data):
    path = tmp_path / "bad.csv"
    path.write_text(data)
    assert main(["review-widths", str(path)]) == 2
    out, err = capsys.readouterr()
    assert not out and "review-widths:" in err and "Traceback" not in err


def test_command_preserves_source_and_quoted_notes(tmp_path, capsys):
    path = tmp_path / "measurements.csv"
    note = 'one, "two"\nthree'
    data = (
        sheet({"notes": note, "survived": "no", "damage": "missing"}).getvalue().encode("utf-8-sig")
    )
    path.write_bytes(data)
    assert main(["review-widths", str(path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["groups"][0]["specimens"][0]["notes"] == note
    assert main(["review-widths", str(path)]) == 0
    text = capsys.readouterr().out
    assert "L1 | failed" in text and "damage: missing" in text
    assert path.read_bytes() == data


@pytest.mark.parametrize(
    "process,reading,error",
    [("laser", "0.61", None), ("waterjet", "0.61", "process"), ("laser", "NaN", "width_1_mm")],
)
def test_review_against_drawing(tmp_path, capsys, process, reading, error):
    drawing = tmp_path / "coupon.svg"
    csv_path = tmp_path / "measurements.csv"
    svg = coupon_svg((0.6,), 3.0, process)
    drawing.write_text(svg, encoding="utf-8")
    data = (
        sheet(
            {"specimen_id": "N1", "profile": "notch", "survived": "no"},
            {"specimen_id": "L1", "survived": "yes", "width_1_mm": reading},
        )
        .getvalue()
        .encode("utf-8-sig")
    )
    csv_path.write_bytes(data)
    args = ["review-widths", str(csv_path), "--drawing", str(drawing)]
    if error:
        assert main([*args, "--json"]) == 2
        out, err = capsys.readouterr()
        assert not out and error in err
    else:
        assert main([*args, "--json"]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["drawing_check"]["matched_specimens"] == 2
        assert main(args) == 0
        assert "Matched 2" in capsys.readouterr().out
    assert csv_path.read_bytes() == data
    assert drawing.read_text(encoding="utf-8") == svg


def test_blank_guide_template_matches_svg_webs():
    import re
    import xml.etree.ElementTree as ET
    from pathlib import Path

    base = Path(__file__).resolve().parents[3] / "examples/guide-6061-width-coupon"
    slots = ET.parse(base.with_suffix(".svg")).findall(".//{*}path")[:4]
    edges = [re.fullmatch(r"M5 ([\d.]+) H55 V([\d.]+) H5 Z", p.attrib["d"]) for p in slots]
    webs = [float(b[1]) - float(a[2]) for a, b in zip(edges, edges[1:], strict=False)]
    with base.with_suffix(".csv").open(newline="", encoding="utf-8") as stream:
        groups = review_widths(stream)["groups"]
    assert [g["nominal_width_mm"] for g in groups] == pytest.approx(webs)
    assert [g["specimens"][0]["specimen_id"] for g in groups] == ["top", "middle", "bottom"]
    assert all(g["unrecorded"] == 1 and g["stock_thickness_mm"] == 3 for g in groups)
