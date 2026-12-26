"""Pair original width coupon exports with spreadsheet-edited measurement sheets."""

import csv
import io

import pytest

from flexure_designer_gen3.builder.width_coupon import PROCESSES, coupon_svg
from flexure_designer_gen3.builder.width_coupon_check import check_pair
from flexure_designer_gen3.builder.width_measurements import measurement_csv
from flexure_designer_gen3.cli import main

WIDTHS = (0.4, 0.6, 0.4)


@pytest.mark.parametrize("process", PROCESSES)
def test_sheet_order_and_notes_do_not_change_identity(tmp_path, capsys, process):
    folder = tmp_path / "run"
    assert (
        main(
            [
                "width-coupon",
                "--process",
                process,
                "--thickness",
                "3",
                "--widths",
                *map(str, WIDTHS),
                "--out",
                str(folder),
            ]
        )
        == 0
    )
    svg = folder / "coupon.svg"
    sheet = folder / "measurements.csv"
    rows = list(csv.DictReader(io.StringIO(sheet.read_text())))
    rows[0].update(nominal_width_mm="0.400", stock_thickness_mm="3", notes="note,\nsecond line")
    with sheet.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(reversed(rows[0])))
        writer.writeheader()
        writer.writerows(reversed(rows))
    original = svg.read_bytes(), sheet.read_bytes()
    assert main(["check-width-coupon", str(svg), str(sheet)]) == 0
    assert "Matched 6 specimens" in capsys.readouterr().out
    assert original == (svg.read_bytes(), sheet.read_bytes())


@pytest.mark.parametrize(
    "old,new,error",
    [
        ("N1,notch", "N1,leaf", "N1: expected profile"),
        ("L1,leaf,0.4", "L1,leaf,0.6", "L1: expected nominal_width_mm"),
        ("3.0,laser", "NaN,laser", "stock_thickness_mm"),
        ("laser", "wire_edm", "expected process"),
        ("N2,", "L2,", "Duplicate specimen"),
        ("L2,", "L9,", "unexpected specimen"),
        ("profile,", "process,", "unique CSV headers"),
        ("L1,leaf", "L1,extra,leaf", "wrong number"),
    ],
)
def test_mixed_or_malformed_rows(old, new, error):
    sheet = measurement_csv(WIDTHS, 3.0, "laser").replace(old, new, 1)
    with pytest.raises(ValueError, match=error):
        check_pair(coupon_svg(WIDTHS, 3.0, "laser"), io.StringIO(sheet))


def test_missing_pair_and_modified_cut(tmp_path, capsys):
    drawing = tmp_path / "coupon.svg"
    csv_path = tmp_path / "measurements.csv"
    svg = coupon_svg(WIDTHS, 3.0, "laser")
    drawing.write_text(svg)
    csv_path.write_text(measurement_csv(WIDTHS[:2], 3.0, "laser"))
    assert main(["check-width-coupon", str(drawing), str(csv_path)]) == 2
    assert "Missing specimens: L3, N3" in capsys.readouterr().err
    drawing.write_text(svg.replace("A 3 3", "A 2 2", 1))
    csv_path.write_text(measurement_csv(WIDTHS, 3.0, "laser"))
    assert main(["check-width-coupon", str(drawing), str(csv_path)]) == 2
    assert "Drawing differs" in capsys.readouterr().err
