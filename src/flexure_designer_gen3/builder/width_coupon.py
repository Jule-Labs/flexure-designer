"""Nominal leaf and circular-notch web coupons for sheet cutting."""

from __future__ import annotations

import io
import math
import sys
from pathlib import Path
from typing import NamedTuple

from .width_measurements import measurement_csv

PROCESSES = ("laser", "waterjet", "wire_edm")


class _Slot(NamedTuple):
    name: str
    x: int
    outer: float
    face: float
    radius: int
    sign: int


class _Layout(NamedTuple):
    length: int
    height: float
    slots: list[_Slot]
    labels: list[tuple[int, float, str]]


def _layout(widths: tuple[float, ...], thickness_mm: float, process: str) -> _Layout:
    """One column per width in millimetres, measured down from the top left."""
    if process not in PROCESSES:
        raise ValueError(f"Unknown cutting process {process!r}")
    if not widths or any(not math.isfinite(v) or v <= 0 for v in (*widths, thickness_mm)):
        raise ValueError("Supply finite positive widths and stock thickness in mm.")

    # Use the widest specimen to reserve room for both rows and their labels.
    span = max(widths)
    leaf_y = 11 + span / 2
    notch_y = 32 + 1.5 * span
    height = 43 + 2 * span
    if not math.isfinite(height):
        raise ValueError("Coupon dimensions exceed the SVG coordinate range.")
    # Widen columns for long decimal labels or large specimen numbers.
    longest = max(len(f"L{i} {w} mm") for i, w in enumerate(widths, 1))
    pitch = max(26, 2 * longest + 4)
    length = pitch * len(widths)
    slots = []
    labels = []
    for i, width in enumerate(widths, 1):
        x = pitch * i - pitch // 2
        for profile, center, radius, baseline in (
            ("L", leaf_y, 0, 5),
            ("N", notch_y, 3, 23 + span),
        ):
            name = f"{profile}{i}"
            labels.append((x, baseline, f"{name} {width} mm"))
            for edge, sign in (("top", -1), ("bottom", 1)):
                # The two R3 semicircles point into the stock between the slots.
                face = center + sign * (radius + width / 2)
                outer = face + sign * 4
                if outer == face or center == face - sign * radius:
                    raise ValueError("Width cannot be resolved at this coupon scale.")
                slots.append(_Slot(f"{name}-{edge}", x, outer, face, radius, sign))
    return _Layout(length, height, slots, labels)


def coupon_svg(widths: tuple[float, ...], thickness_mm: float, process: str) -> str:
    return _svg(_layout(widths, thickness_mm, process), thickness_mm, process)


def _svg(layout: _Layout, thickness_mm: float, process: str) -> str:
    length, height, slots, captions = layout
    labels = [f'<text x="{x}" y="{y}">{text}</text>' for x, y, text in captions]
    cuts = []
    for name, x, outer, face, radius, sign in slots:
        path = f"M {x - 9} {outer} H {x + 9} V {face}"
        if radius:
            sweep = int(sign < 0)
            path += f" H {x + radius} A {radius} {radius} 0 0 {sweep} {x - radius} {face}"
        cuts.append(f'<path id="{name}" d="{path} H {x - 9} Z"/>')

    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{length}mm" height="{height}mm" '
            f'viewBox="0 0 {length} {height}">',
            f"<title>Nominal width coupon, {process}, {thickness_mm} mm stock</title>",
            "<desc>Engrave blue labels. Cut black outlines. No kerf compensation.</desc>",
            '<g id="engrave" fill="blue" font-family="sans-serif" '
            'font-size="2" text-anchor="middle">',
            *labels,
            "</g>",
            '<g id="cut" fill="none" stroke="black" stroke-width="0.01">',
            *cuts,
            f'<rect width="{length}" height="{height}"/>',
            "</g>",
            "</svg>",
            "",
        ]
    )


def _dxf(layout: _Layout) -> str:
    """Mirror Y for CAD and keep each slot closed, including its semicircle."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2000", units=ezdxf.units.MM)
    doc.layers.add("CUT", color=7)
    doc.layers.add("ENGRAVE", color=5)
    space = doc.modelspace()
    length, height, slots, labels = layout
    for slot in slots:
        x, r = slot.x, slot.radius
        outer, face = height - slot.outer, height - slot.face
        points = [(x - 9, outer, 0), (x + 9, outer, 0), (x + 9, face, 0)]
        if r:
            # A bulge of ±1 spans 180°. The upper slot bows down towards the web.
            points.extend([(x + r, face, slot.sign), (x - r, face, 0)])
        points.append((x - 9, face, 0))
        space.add_lwpolyline(points, format="xyb", close=True, dxfattribs={"layer": "CUT"})
    space.add_lwpolyline(
        [(0, 0), (length, 0), (length, height), (0, height)],
        close=True,
        dxfattribs={"layer": "CUT"},
    )
    for x, baseline, text in labels:
        label = space.add_text(text, height=2, dxfattribs={"layer": "ENGRAVE"})
        label.set_placement((x, height - baseline), align=TextEntityAlignment.CENTER)
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue()


def _run(args) -> int:
    widths = tuple(args.widths)
    try:
        layout = _layout(widths, args.thickness, args.process)
        svg = _svg(layout, args.thickness, args.process)
        dxf = _dxf(layout) if args.dxf else None
        csv = measurement_csv(widths, args.thickness, args.process)
        # A previous run's CSV may already contain measurements.
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out / "coupon.svg").write_text(svg, encoding="utf-8")
        if dxf is not None:
            (args.out / "coupon.dxf").write_text(dxf, encoding="ascii", newline="")
        (args.out / "measurements.csv").write_text(csv, encoding="utf-8", newline="")
    except (OSError, ValueError) as exc:
        print(f"width-coupon: {exc}", file=sys.stderr)
        return 2
    drawings = "coupon.svg, coupon.dxf" if args.dxf else "coupon.svg"
    print(f"Wrote {drawings} and measurements.csv in {args.out}")
    return 0


def add_width_coupon_parser(sub) -> None:
    p = sub.add_parser("width-coupon", help="export a nominal web test SVG and measurement CSV")
    p.add_argument(
        "--widths", type=float, nargs="+", required=True, help="nominal web widths in mm"
    )
    p.add_argument("--thickness", type=float, required=True, help="stock thickness in mm")
    p.add_argument("--process", choices=PROCESSES, required=True, help="recorded cutting process")
    p.add_argument("--dxf", action="store_true", help="also export a nominal millimetre DXF")
    p.add_argument("--out", type=Path, required=True, help="new directory for the coupon files")
    p.set_defaults(fn=_run)
