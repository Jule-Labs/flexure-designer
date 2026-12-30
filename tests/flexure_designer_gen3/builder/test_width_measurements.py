import csv
import io

from flexure_designer_gen3.builder.width_measurements import measurement_csv


def test_measurement_csv_is_interleaved_and_blank():
    content = measurement_csv((0.2, 0.4), 3.0, "laser")
    rows = list(csv.DictReader(io.StringIO(content)))
    assert [row["specimen_id"] for row in rows] == ["L1", "N1", "L2", "N2"]
    assert [row["profile"] for row in rows] == ["leaf", "notch", "leaf", "notch"]
    assert [row["nominal_width_mm"] for row in rows] == ["0.2", "0.2", "0.4", "0.4"]
    assert all(row["stock_thickness_mm"] == "3.0" for row in rows)
    assert all(row["process"] == "laser" for row in rows)
    assert list(rows[0]) == [
        "specimen_id",
        "profile",
        "nominal_width_mm",
        "stock_thickness_mm",
        "process",
        "material",
        "setup",
        "instrument_resolution_mm",
        "survived",
        "width_1_mm",
        "width_2_mm",
        "width_3_mm",
        "damage",
        "notes",
    ]
    assert all(not row[key] for row in rows for key in list(row)[5:])


def test_measurement_csv_empty_widths_has_header_only():
    content = measurement_csv((), 1.5, "wire_edm")
    assert len(list(csv.reader(io.StringIO(content)))) == 1
