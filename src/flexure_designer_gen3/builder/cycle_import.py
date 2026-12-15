"""Analyze one ordered, closed cycle imported from a unit-labeled CSV."""

from __future__ import annotations

import csv
import io
import math
from bisect import bisect_left
from itertools import pairwise

MAX_CSV_BYTES = 256 * 1024
MAX_CSV_ROWS = 2_000
_MAX_SAMPLE_MAGNITUDE = 1e12
_DISPLACEMENT_TO_MM = {"displacement_mm": 1.0, "displacement_um": 0.001}
_FORCE_TO_N = {"force_n": 1.0, "force_mn": 0.001}
_EVENT_BRANCH = {"switch": "loading", "release": "unloading"}


def _columns(header: list[str]) -> tuple[str, str, float, str, float]:
    columns = set(header)
    if len(columns) != len(header) or "direction" not in columns:
        raise ValueError("CSV needs distinct column names and a direction column.")
    fields = columns - {"direction"}
    for displacement, length_scale in _DISPLACEMENT_TO_MM.items():
        for force, force_scale in _FORCE_TO_N.items():
            if fields - {"event"} == {displacement, force}:
                return "mechanical", displacement, length_scale, force, force_scale
        if fields == {"voltage_v", displacement}:
            return "piezo", "voltage_v", 1.0, displacement, 1_000.0 * length_scale
    raise ValueError(
        "Use direction with displacement_mm or displacement_um and force_n or force_mn "
        "(optional event), or with voltage_v and displacement_mm or displacement_um."
    )


def _sample(text: str, scale: float, column: str, line: int) -> float:
    try:
        value = float(text) * scale
    except ValueError:
        raise ValueError(f"CSV line {line}: {column} needs a number.") from None
    if not math.isfinite(value) or abs(value) > _MAX_SAMPLE_MAGNITUDE:
        raise ValueError(
            f"CSV line {line}: {column} must be finite and at most 1e12 in magnitude "
            "after unit conversion."
        )
    return value


def _check_path(loading, unloading, kind, tolerance):
    if min(len(loading), len(unloading)) < 3:
        raise ValueError("Loading and unloading each need at least three samples.")
    units = "N" if kind == "mechanical" else "µm"
    residuals = []
    for label, a, b in (
        ("turnaround", loading[-1], unloading[0]),
        ("closure", unloading[-1], loading[0]),
    ):
        if a[0] != b[0]:
            raise ValueError(f"Cycle {label} requires matching displacement or voltage.")
        residual = abs(a[1] - b[1])
        if residual > tolerance:
            raise ValueError(
                f"Cycle {label} mismatch of {residual:.6g} {units} exceeds "
                "the response tolerance. Check the recording and sensor resolution."
            )
        residuals.append(residual)
    span = loading[-1][0] - loading[0][0]
    if span == 0:
        raise ValueError("The cycle must span more than one displacement or voltage.")
    sweep_sign = 1 if span > 0 else -1
    for branch, points, sign in (
        ("loading", loading, sweep_sign),
        ("unloading", unloading, -sweep_sign),
    ):
        for previous, point in pairwise(points):
            step = sign * (point[0] - previous[0])
            if step < 0 or (step == 0 and kind == "piezo"):
                raise ValueError(
                    f"The {branch} branch must be monotonic in its sweep direction. "
                    "Piezo voltage must change at every sample."
                )
    return residuals


def _interpolate(points: list[list[float]], voltages: list[float], voltage: float) -> float:
    right = bisect_left(voltages, voltage)
    if voltages[right] == voltage:
        return points[right][1]
    left = right - 1
    fraction = (voltage - voltages[left]) / (voltages[right] - voltages[left])
    return points[left][1] + fraction * (points[right][1] - points[left][1])


def _piezo_gap(loading: list[list[float]], unloading: list[list[float]]) -> tuple[float, float]:
    if loading[0][0] > loading[-1][0]:
        loading = loading[::-1]
    else:
        unloading = unloading[::-1]
    loading_volts = [x for x, _ in loading]
    unloading_volts = [x for x, _ in unloading]

    def gap_at(voltage: float) -> float:
        return abs(
            _interpolate(loading, loading_volts, voltage)
            - _interpolate(unloading, unloading_volts, voltage)
        )

    # The absolute gap of two piecewise linear branches peaks at a sample voltage.
    gap_voltage = max(sorted(set(loading_volts + unloading_volts)), key=gap_at)
    return gap_at(gap_voltage), gap_voltage


def analyze_csv(text: str, response_tolerance: float = 0) -> dict:
    """Return normalized branches and metrics for a single measured cycle.

    Mechanical axes use mm and N. Piezo axes use V and µm. Loading may increase
    or decrease the command. The first and final rows and the two turnaround
    rows must match on the command axis. An explicit sensor tolerance in N
    or µm can allow a small mismatch on the response axis only.
    """
    if not isinstance(text, str):
        raise ValueError("Cycle data must be CSV text.")
    if type(response_tolerance) not in (int, float) or not 0 <= response_tolerance <= 1e12:
        raise ValueError("Enter a finite, nonnegative response tolerance.")
    try:
        if len(text) > MAX_CSV_BYTES or len(text.encode("utf-8")) > MAX_CSV_BYTES:
            raise ValueError("Cycle CSV exceeds 256 KiB.")
    except UnicodeEncodeError:
        raise ValueError("Cycle CSV must be valid UTF-8 text.") from None

    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    branches: dict[str, list[list[float]]] = {"loading": [], "unloading": []}
    events: dict[str, float] = {}
    try:
        header = [column.strip().lower() for column in next(reader, [])]
        kind, x_column, x_scale, y_column, y_scale = _columns(header)
        for row_number, row in enumerate(reader, 1):
            line = reader.line_num
            if row_number > MAX_CSV_ROWS:
                raise ValueError("Cycle CSV exceeds 2,000 data rows.")
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"CSV line {line}: expected {len(header)} columns.")
            values = dict(zip(header, (value.strip() for value in row), strict=True))
            direction = values["direction"].lower()
            if direction not in branches:
                raise ValueError(f"CSV line {line}: direction must be loading or unloading.")
            if direction == "loading" and branches["unloading"]:
                raise ValueError(
                    f"CSV line {line}: loading must precede unloading in a single cycle."
                )
            x = _sample(values[x_column], x_scale, x_column, line)
            y = _sample(values[y_column], y_scale, y_column, line)
            branches[direction].append([x, y])
            event = values.get("event", "").lower()
            if event:
                if _EVENT_BRANCH.get(event) != direction or event in events:
                    raise ValueError(
                        f"CSV line {line}: mark at most one switch on loading and one release "
                        "on unloading."
                    )
                events[event] = x
    except csv.Error as error:
        raise ValueError(f"Invalid CSV near line {reader.line_num}: {error}.") from None

    loading, unloading = branches["loading"], branches["unloading"]
    turn, closure = _check_path(loading, unloading, kind, response_tolerance)
    work_mj = gap_um = gap_at_v = None
    if kind == "mechanical":
        work_mj = math.fsum(
            (next_x - x) * ((y + next_y) / 2)
            for points in (loading, unloading)
            for (x, y), (next_x, next_y) in pairwise(points)
        )
        notes = [
            "Signed mechanical work uses trapezoidal integration in acquisition order.",
            "Switch and release positions come from explicit CSV event marks.",
        ]
    else:
        gap_um, gap_at_v = _piezo_gap(loading, unloading)
        notes = ["Peak absolute displacement gap uses linear interpolation at equal voltage."]

    if response_tolerance:
        unit = "N" if kind == "mechanical" else "µm"
        notes.append(
            f"Response tolerance {response_tolerance:g} {unit}. "
            f"Turnaround mismatch {turn:.5g} {unit}, closure mismatch {closure:.5g} {unit}. "
            "Recorded samples are unchanged."
        )
    return {
        "kind": kind,
        "loading": loading,
        "unloading": unloading,
        "metrics": {
            "work_mj": work_mj,
            "gap_um": gap_um,
            "gap_at_v": gap_at_v,
            "switch_mm": events.get("switch"),
            "release_mm": events.get("release"),
        },
        "notes": notes,
    }
