"""Match a width-coupon sheet and optional DXF to the original nominal SVG."""

import csv
import io
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .width_coupon import _dxf, _layout, _svg
from .width_measurements import measurement_csv

_DIMENSIONS = ("nominal_width_mm", "stock_thickness_mm")
_COLUMNS = ("specimen_id", "profile", "process", *_DIMENSIONS)


def _check_dxf(text, layout):
    """Compare the original export's model space, ignoring file and entity IDs."""
    import ezdxf
    from ezdxf.lldxf.tagwriter import TagCollector

    try:
        drawing = ezdxf.read(io.StringIO(text))
    except Exception as exc:
        raise ValueError("Invalid coupon DXF.") from exc
    if drawing.header.get("$INSUNITS") != ezdxf.units.MM:
        raise ValueError("Coupon DXF must use millimetres.")
    if tuple(drawing.header.get("$INSBASE", (0, 0, 0))) != (0, 0, 0):
        raise ValueError("Coupon DXF must use the original insertion base.")
    for name in ("CUT", "ENGRAVE"):
        if name not in drawing.layers:
            raise ValueError(f"Coupon DXF is missing the {name} layer.")
        layer = drawing.layers.get(name)
        if layer.is_off() or layer.is_frozen():
            raise ValueError(f"Coupon DXF layer {name} must be visible.")

    expected = ezdxf.read(io.StringIO(_dxf(layout))).modelspace()
    actual = drawing.modelspace()
    if len(actual) != len(expected):
        raise ValueError("Coupon DXF has a different number of cuts or labels.")

    def tags(entity):
        # Exclude handle and owner. Keep vertices, bulges, closure, label
        # placement and display attributes in the exporter's original order.
        return [tag for tag in TagCollector.dxftags(entity) if tag.code not in (5, 330)]

    for index, (item, original) in enumerate(zip(actual, expected, strict=True), 1):
        if item.dxftype() != original.dxftype() or tags(item) != tags(original):
            raise ValueError(f"Coupon DXF {original.dxf.layer} entity {index} differs from SVG.")


def _template(svg, dxf):
    # Recover the export arguments, then check every label and cut against
    # the generator. This deliberately accepts only the original SVG dialect.
    title = re.search(r"<title>Nominal width coupon, (\w+), (\S+) mm stock</title>", svg)
    labels = re.findall(r">L[0-9]+ (\S+) mm</text>", svg)
    if not title or not labels:
        raise ValueError("Expected the original width-coupon SVG.")
    process, stock = title.groups()
    widths = tuple(map(float, labels))
    thickness = float(stock)
    layout = _layout(widths, thickness, process)
    if _svg(layout, thickness, process) != svg:
        raise ValueError("Drawing differs from the original width-coupon SVG format.")
    if dxf is not None:
        _check_dxf(dxf, layout)
    template = measurement_csv(widths, thickness, process)
    return {row["specimen_id"]: row for row in csv.DictReader(io.StringIO(template))}


def check_pair(svg, sheet, *, dxf=None):
    """Check specimen identity only. Ignore readings, survival and damage."""
    expected = _template(svg, dxf)
    reader = csv.DictReader(sheet, strict=True)
    fields = reader.fieldnames or []
    if len(set(fields)) != len(fields) or not set(_COLUMNS).issubset(fields):
        raise ValueError("Expected unique CSV headers including " + ", ".join(_COLUMNS))
    seen = set()
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"CSV line {reader.line_num} has the wrong number of columns.")
        name = row["specimen_id"].strip()
        if name not in expected:
            raise ValueError(f"CSV line {reader.line_num} has unexpected specimen ID {name!r}.")
        if name in seen:
            raise ValueError(f"Duplicate specimen ID {name}.")
        seen.add(name)
        for key in _COLUMNS[1:]:
            value = row[key].strip()
            target = expected[name][key]
            if key in _DIMENSIONS:
                try:
                    matches = Decimal(value) == Decimal(target)
                except InvalidOperation:
                    matches = False
            else:
                matches = value == target
            if not matches:
                raise ValueError(f"{name}: expected {key} {target}, found {value!r}.")
    missing = [name for name in expected if name not in seen]
    if missing:
        raise ValueError("Missing specimens: " + ", ".join(missing))
    return len(seen)


def _run(args):
    try:
        svg = args.drawing.read_text(encoding="utf-8")
        dxf = args.dxf.read_text(encoding="ascii") if args.dxf else None
        with args.sheet.open(encoding="utf-8-sig", newline="") as stream:
            count = check_pair(svg, stream, dxf=dxf)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"check-width-coupon: {exc}", file=sys.stderr)
        return 2
    drawings = "SVG and DXF" if args.dxf else "SVG"
    print(
        f"Matched {count} specimens to the nominal {drawings}. Measurement values were not checked."
    )
    return 0


def add_check_parser(sub):
    parser = sub.add_parser("check-width-coupon", help="match a specimen CSV to its original SVG")
    parser.add_argument("drawing", type=Path, help="original coupon.svg")
    parser.add_argument("sheet", type=Path, help="blank or filled measurements.csv")
    parser.add_argument("--dxf", type=Path, help="also check the original coupon.dxf")
    parser.set_defaults(fn=_run)
