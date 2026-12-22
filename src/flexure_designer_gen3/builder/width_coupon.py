"""Nominal leaf and circular-notch web coupons for sheet cutting."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from .width_measurements import measurement_csv

PROCESSES = ("laser", "waterjet", "wire_edm")


def coupon_svg(widths: tuple[float, ...], thickness_mm: float, process: str) -> str:
    """One column per requested width. SVG user units are millimetres."""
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
    cuts = []
    labels = []
    for i, width in enumerate(widths, 1):
        x = pitch * i - pitch // 2
        for profile, center, radius, baseline in (
            ("L", leaf_y, 0, 5),
            ("N", notch_y, 3, 23 + span),
        ):
            name = f"{profile}{i}"
            labels.append(f'<text x="{x}" y="{baseline}">{name} {width} mm</text>')
            for edge, sign in (("top", -1), ("bottom", 1)):
                # The two R3 semicircles point into the stock between the slots.
                face = center + sign * (radius + width / 2)
                outer = face + sign * 4
                if outer == face or center == face - sign * radius:
                    raise ValueError("Width cannot be resolved at this coupon scale.")
                path = f"M {x - 9} {outer} H {x + 9} V {face}"
                if radius:
                    sweep = int(edge == "top")
                    path += f" H {x + 3} A 3 3 0 0 {sweep} {x - 3} {face}"
                cuts.append(f'<path id="{name}-{edge}" d="{path} H {x - 9} Z"/>')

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


def _run(args) -> int:
    widths = tuple(args.widths)
    try:
        svg = coupon_svg(widths, args.thickness, args.process)
        csv = measurement_csv(widths, args.thickness, args.process)
        # A previous run's CSV may already contain measurements.
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out / "coupon.svg").write_text(svg, encoding="utf-8")
        (args.out / "measurements.csv").write_text(csv, encoding="utf-8", newline="")
    except (OSError, ValueError) as exc:
        print(f"width-coupon: {exc}", file=sys.stderr)
        return 2
    print(f"Wrote coupon.svg and measurements.csv in {args.out}")
    return 0


def add_width_coupon_parser(sub) -> None:
    p = sub.add_parser("width-coupon", help="export a nominal web test SVG and measurement CSV")
    p.add_argument(
        "--widths", type=float, nargs="+", required=True, help="nominal web widths in mm"
    )
    p.add_argument("--thickness", type=float, required=True, help="stock thickness in mm")
    p.add_argument("--process", choices=PROCESSES, required=True, help="recorded cutting process")
    p.add_argument("--out", type=Path, required=True, help="new directory for both files")
    p.set_defaults(fn=_run)
