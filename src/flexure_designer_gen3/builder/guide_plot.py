"""Render signed guide load cycles as a portable, accessible SVG."""

from __future__ import annotations

import html
import math


def _labels(start, stop):
    ticks = [start + (stop - start) * i / 4 for i in range(5)]
    for precision in range(3, 18):
        labels = [format(tick, f".{precision}g") for tick in ticks]
        if len(set(labels)) == len(ticks):
            return labels
    raise ValueError("Axis range is too narrow for five distinct ticks")


def render_svg(report: dict) -> str:
    """Render loading and unloading comparisons from a measurement report."""
    branches = report["branches"]
    width, height = 900, 650
    left, right, top, bottom, gap = 90, 28, 102, 112, 92
    pw = (width - left - right - gap) / 2
    ph = height - top - bottom
    xs, forces = [], []
    for data in branches.values():
        xs.extend(data["input_mm"])
        for key in ("original_n", "as_built_n", "mean_n"):
            forces.extend(data[key])
        for cycle in data["cycles_n"].values():
            forces.extend(cycle)
    if not all(map(math.isfinite, xs)) or not all(map(math.isfinite, forces)):
        raise ValueError("report needs finite plot values")
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(forces), max(forces)
    if xmin == xmax:
        xmin, xmax = xmin - 0.5, xmax + 0.5
    if ymin == ymax:
        ymin, ymax = ymin - 0.5, ymax + 0.5
    yrange = ymax - ymin
    ymin -= 0.08 * yrange
    ymax += 0.08 * yrange
    xlabels, ylabels = _labels(xmin, xmax), _labels(ymax, ymin)
    colors = {
        "original": "#667085",
        "as built": "#1677a8",
        "measured mean": "#b54708",
    }
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" role="img" font-family="sans-serif" '
            f'aria-labelledby="title desc" viewBox="0 0 {width} {height}">'
        ),
        (
            '<title id="title">Guide force comparison for '
            f"{html.escape(str(report['specimen_id']))}</title>"
        ),
        '<desc id="desc">Signed input force versus displacement in loading and '
        "unloading panels. Lines show original and as-built predictions, measured "
        "cycles and their mean.</desc>",
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="{left}" y="34" font-size="20" font-weight="700">Guide force comparison</text>',
        (
            f'<text x="{left}" y="58" fill="#475467">'
            f"Specimen {html.escape(str(report['specimen_id']))} · "
            f"Fixture {html.escape(str(report['fixture_id']))}</text>"
        ),
    ]
    if report.get("synthetic"):
        out.append(
            f'<rect x="{width - 155}" y="19" width="124" height="29" rx="5" fill="#fff1c2"/>'
            f'<text x="{width - 93}" y="39" text-anchor="middle" '
            'font-size="13" font-weight="700">SYNTHETIC</text>'
        )
    for bi, name in enumerate(("loading", "unloading")):
        d = branches[name]
        x, orig, built, mean = (d[k] for k in ("input_mm", "original_n", "as_built_n", "mean_n"))
        x0 = left + bi * (pw + gap)

        def X(value, panel_x=x0):
            return panel_x + (value - xmin) / (xmax - xmin) * pw

        def Y(value):
            return top + (ymax - value) / (ymax - ymin) * ph

        out.append(
            f'<text x="{x0 + pw / 2:.1f}" y="{top - 17}" text-anchor="middle" '
            f'font-weight="700">{name.title()}</text>'
        )
        for t in range(5):
            yy = top + ph * t / 4
            out.append(
                f'<path d="M{x0:.1f} {yy:.1f}h{pw:.1f}" stroke="#e4e7ec"/>'
                f'<text x="{x0 - 9:.1f}" y="{yy + 4:.1f}" text-anchor="end" '
                f'font-size="11" fill="#475467">{ylabels[t]}</text>'
            )
        out.append(f'<path d="M{x0:.1f} {top}v{ph}h{pw:.1f}" fill="none" stroke="#344054"/>')
        for t in range(5):
            xx = xmin + (xmax - xmin) * t / 4
            px = X(xx)
            out.append(
                f'<text x="{px:.1f}" y="{top + ph + 20}" text-anchor="middle" '
                f'font-size="11" fill="#475467">{xlabels[t]}</text>'
            )

        def line(vals, color, thick, opacity=1, dash="none", inputs=x):
            pts = " ".join(f"{X(a):.2f},{Y(b):.2f}" for a, b in zip(inputs, vals, strict=True))
            out.append(
                f'<polyline points="{pts}" fill="none" stroke="{color}" '
                f'stroke-width="{thick}" opacity="{opacity}" stroke-dasharray="{dash}" '
                'stroke-linejoin="round" stroke-linecap="round"/>'
            )

        line(orig, colors["original"], 2)
        line(built, colors["as built"], 2)
        line(mean, colors["measured mean"], 3, dash="6 4")
        for cycle in d["cycles_n"].values():
            line(cycle, "#d97706", 1, 0.32)

    out.append(
        f'<text transform="translate(22 {top + ph / 2}) rotate(-90)" text-anchor="middle" '
        'font-size="13">Signed input force (N)</text>'
    )
    out.append(
        f'<text x="{left + (width - left - right) / 2:.1f}" '
        f'y="{top + ph + 46}" text-anchor="middle" font-size="13">'
        "Input displacement (mm)</text>"
    )
    legends = [
        (colors["original"], "Original prediction", 1, "none"),
        (colors["as built"], "As-built prediction", 1, "none"),
        ("#d97706", "Measured cycles", 0.55, "none"),
        (colors["measured mean"], "Measured mean", 1, "6 4"),
    ]
    for i, (color, label, opacity, dash) in enumerate(legends):
        lx = left + 20 + i * 195
        out.append(
            f'<path d="M{lx} {height - 34}h23" stroke="{color}" stroke-width="3" '
            f'stroke-dasharray="{dash}" opacity="{opacity}"/>'
            f'<text x="{lx + 29}" y="{height - 30}" font-size="12">{label}</text>'
        )
    out.append("</svg>")
    return "\n".join(out)
