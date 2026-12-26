"""Review one width coupon without inferring process limits or changing its CSV."""

import csv
import io
import json
import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from .width_coupon_check import check_pair

_READINGS = ("width_1_mm", "width_2_mm", "width_3_mm")
_COLUMNS = {
    "specimen_id",
    "profile",
    "nominal_width_mm",
    "stock_thickness_mm",
    "process",
    "material",
    "setup",
    "instrument_resolution_mm",
    "survived",
    *_READINGS,
    "damage",
    "notes",
}
_SURVIVAL = {
    "yes": True,
    "no": False,
    "true": True,
    "false": False,
    "1": True,
    "0": False,
    "": None,
}
_LIMIT = "Observed widths only. Review damage and missing data before choosing a process limit."


def _mm(row, key, *, optional=False):
    cell = row[key]
    if optional and not cell:
        return None
    try:
        value = float(cell)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be a positive finite number in mm")
    return value


def _specimen(row, nominal):
    if not row["specimen_id"]:
        raise ValueError("missing specimen_id")
    if row["profile"] not in ("leaf", "notch"):
        raise ValueError("profile must be leaf or notch")
    if row["process"] not in ("laser", "wire_edm", "waterjet"):
        raise ValueError("process must be laser, wire_edm or waterjet")
    flag = row["survived"].lower()
    if flag not in _SURVIVAL:
        raise ValueError("survived must be yes, no or blank")
    survived = _SURVIVAL[flag]
    readings = [_mm(row, key, optional=True) for key in _READINGS]
    values = [value for value in readings if value is not None]
    if survived is False and values:
        raise ValueError("leave widths blank for a failed specimen")
    complete = survived is True and len(values) == 3
    # Subtract the nominal in decimal so symmetric readings do not report
    # a spurious signed error from binary floating point subtraction.
    error = None
    if complete:
        error = float(sum(Decimal(str(v)) - Decimal(str(nominal)) for v in values) / 3)
    return {
        "specimen_id": row["specimen_id"],
        "survived": survived,
        "readings_mm": readings,
        "instrument_resolution_mm": _mm(row, "instrument_resolution_mm", optional=True),
        "damage": row["damage"],
        "notes": row["notes"],
        "minimum_mm": min(values) if complete else None,
        "maximum_mm": max(values) if complete else None,
        "mean_error_mm": error,
    }


def _repeat_errors(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare signed specimen means without pooling individual readings."""
    complete = [row for row in rows if row["mean_error_mm"] is not None]
    errors = [row["mean_error_mm"] for row in complete]
    bounds = [min(errors), max(errors)] if len(errors) >= 2 else None

    def ids_at(value: float) -> list[str]:
        return [row["specimen_id"] for row in complete if row["mean_error_mm"] == value]

    return {
        "count": len(complete),
        "range_mm": bounds,
        "minimum_ids": ids_at(bounds[0]) if bounds else [],
        "maximum_ids": ids_at(bounds[1]) if bounds else [],
        "damaged_ids": [row["specimen_id"] for row in complete if row["damage"]],
    }


def review_widths(stream: TextIO) -> dict:
    """Group repeats by stock, setup, profile and nominal width. Never pool readings."""
    reader = csv.DictReader(stream, strict=True)
    fields = reader.fieldnames or []
    missing = _COLUMNS.difference(fields)
    if missing:
        raise ValueError("missing columns: " + ", ".join(sorted(missing)))
    if len(set(fields)) != len(fields):
        raise ValueError("duplicate CSV column")
    groups = {}
    seen = set()
    for raw in reader:
        try:
            if None in raw or None in raw.values():
                raise ValueError("wrong number of CSV fields")
            row = {key: value.strip() for key, value in raw.items()}
            if row["specimen_id"] in seen:
                raise ValueError(f"duplicate specimen_id {row['specimen_id']!r}")
            seen.add(row["specimen_id"])
            nominal = _mm(row, "nominal_width_mm")
            specimen = _specimen(row, nominal)
            key = (
                row["process"],
                row["material"],
                _mm(row, "stock_thickness_mm"),
                row["setup"],
                row["profile"],
                nominal,
            )
            groups.setdefault(key, []).append(specimen)
        except ValueError as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from exc
    if not seen:
        raise ValueError("no specimen rows")
    results = []
    for key, rows in sorted(groups.items()):
        process, material, thickness, setup, profile, nominal = key
        results.append(
            {
                "process": process,
                "material": material,
                "stock_thickness_mm": thickness,
                "setup": setup,
                "profile": profile,
                "nominal_width_mm": nominal,
                "survived": sum(r["survived"] is True for r in rows),
                "failed": sum(r["survived"] is False for r in rows),
                "unrecorded": sum(r["survived"] is None for r in rows),
                "repeat_errors": _repeat_errors(rows),
                "specimens": rows,
            }
        )
    return {"groups": results, "scope": _LIMIT}


def _text(report):
    if "drawing_check" in report:
        check = report["drawing_check"]
        print(f"Matched {check['matched_specimens']} specimens to nominal SVG. {check['scope']}")
    for group in report["groups"]:
        print(
            f"{group['process']} | {group['material'] or '?'} "
            f"{group['stock_thickness_mm']:g} mm | {group['setup'] or '?'} | "
            f"{group['profile']} {group['nominal_width_mm']:g} mm"
        )
        print(
            f"  {group['survived']} survived, {group['failed']} failed, "
            f"{group['unrecorded']} unrecorded"
        )
        repeats = group["repeat_errors"]
        if repeats["range_mm"] is not None:
            low, high = repeats["range_mm"]
            print(
                f"  Mean width error across {repeats['count']} specimens: "
                f"{low:+.6g} mm ({', '.join(repeats['minimum_ids'])}) to "
                f"{high:+.6g} mm ({', '.join(repeats['maximum_ids'])})"
            )
            if repeats["damaged_ids"]:
                print("  Included with damage notes: " + ", ".join(repeats["damaged_ids"]))
        for r in group["specimens"]:
            status = {True: "survived", False: "failed", None: "unrecorded"}[r["survived"]]
            details = [status]
            if r["mean_error_mm"] is not None:
                details.append(
                    f"{r['minimum_mm']:g} to {r['maximum_mm']:g} mm, "
                    f"mean error {r['mean_error_mm']:+.6g} mm"
                )
            elif r["survived"] is not False:
                count = sum(x is not None for x in r["readings_mm"])
                details.append(f"{count}/3 readings, no error calculated")
            if r["instrument_resolution_mm"] is not None:
                details.append(f"resolution {r['instrument_resolution_mm']:g} mm")
            if r["damage"]:
                details.append(f"damage: {r['damage']}")
            if r["notes"]:
                details.append(r["notes"])
            print(f"  {r['specimen_id']} | " + " | ".join(details))
    print(report["scope"])


def _run(args):
    try:
        with args.csv.open(encoding="utf-8-sig", newline="") as stream:
            if args.drawing is None:
                report = review_widths(stream)
            else:
                # Check and review the same snapshot, even if the sheet changes on disk.
                sheet = io.StringIO(stream.read(), newline="")
                count = check_pair(args.drawing.read_text(encoding="utf-8"), sheet)
                sheet.seek(0)
                report = review_widths(sheet)
                report["drawing_check"] = {
                    "matched_specimens": count,
                    "scope": "Nominal layout only. Cut quality and readings are unverified.",
                }
    except (OSError, ValueError, csv.Error) as exc:
        print(f"review-widths: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        _text(report)
    return 0


def add_review_parser(sub):
    parser = sub.add_parser("review-widths", help="review as-cut coupon widths and survival")
    parser.add_argument("csv", type=Path, help="measurement CSV for one coupon")
    parser.add_argument(
        "--drawing", type=Path, help="require a match with the original width-coupon SVG"
    )
    parser.add_argument("--json", action="store_true", help="include all individual readings")
    parser.set_defaults(fn=_run)
