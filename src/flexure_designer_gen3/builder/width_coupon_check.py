"""Match a width-coupon measurement sheet to its original nominal SVG."""

import csv
import io
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .width_coupon import coupon_svg
from .width_measurements import measurement_csv

_DIMENSIONS = ("nominal_width_mm", "stock_thickness_mm")
_COLUMNS = ("specimen_id", "profile", "process", *_DIMENSIONS)


def _template(svg):
    # Recover the export arguments, then check every label and cut against
    # the generator. This deliberately accepts only the original SVG dialect.
    title = re.search(r"<title>Nominal width coupon, (\w+), (\S+) mm stock</title>", svg)
    labels = re.findall(r">L[0-9]+ (\S+) mm</text>", svg)
    if not title or not labels:
        raise ValueError("Expected the original width-coupon SVG.")
    process, stock = title.groups()
    widths = tuple(map(float, labels))
    thickness = float(stock)
    if coupon_svg(widths, thickness, process) != svg:
        raise ValueError("Drawing differs from the original width-coupon SVG format.")
    template = measurement_csv(widths, thickness, process)
    return {row["specimen_id"]: row for row in csv.DictReader(io.StringIO(template))}


def check_pair(svg, sheet):
    """Check specimen identity only. Ignore readings, survival and damage."""
    expected = _template(svg)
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
        with args.sheet.open(encoding="utf-8-sig", newline="") as stream:
            count = check_pair(svg, stream)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"check-width-coupon: {exc}", file=sys.stderr)
        return 2
    print(f"Matched {count} specimens to the nominal SVG. Measurement values were not checked.")
    return 0


def add_check_parser(sub):
    parser = sub.add_parser("check-width-coupon", help="match a specimen CSV to its original SVG")
    parser.add_argument("drawing", type=Path, help="original coupon.svg")
    parser.add_argument("sheet", type=Path, help="blank or filled measurements.csv")
    parser.set_defaults(fn=_run)
