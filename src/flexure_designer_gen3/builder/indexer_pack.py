"""Nominal cut drawing and experimental measurement handoff for a series indexer."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from io import BytesIO, StringIO
from textwrap import fill
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from shapely.geometry import Polygon
from shapely.ops import polylabel

from . import indexer
from .export import geometry_to_dxf_bytes


@dataclass(frozen=True)
class _ThreadCentre:
    window: str
    x_mm: float
    y_mm: float
    nearest_cut_edge_mm: float


def _thread_centres(outline: Polygon) -> list[_ThreadCentre]:
    windows = [Polygon(ring) for ring in outline.interiors]
    points = [polylabel(window, tolerance=0.02) for window in windows]
    points.sort(key=lambda point: (-round(point.y, 6), point.x))
    return [
        _ThreadCentre(f"W{number:02d}", point.x, point.y, point.distance(outline.boundary))
        for number, point in enumerate(points, start=1)
    ]


@dataclass(frozen=True)
class _DrawingView:
    center_x: float
    center_y: float
    scale: float

    def xy(self, x: float, y: float) -> tuple[float, float]:
        return (110 + (x - self.center_x) * self.scale, 109 - (y - self.center_y) * self.scale)

    def path(self, outline: Polygon) -> str:
        commands = []
        for ring in (outline.exterior, *outline.interiors):
            points = [self.xy(x, y) for x, y in list(ring.coords)[:-1]]
            commands.append("M " + " L ".join(f"{x:.4f},{y:.4f}" for x, y in points) + " Z")
        return " ".join(commands)

    def rect(self, bounds: Sequence[float], color: str) -> str:
        left, bottom, right, top = bounds
        x, y = self.xy(left, top)
        return (
            f'<rect x="{x:.4f}" y="{y:.4f}" width="{(right - left) * self.scale:.4f}" '
            f'height="{(top - bottom) * self.scale:.4f}" fill="{color}"/>'
        )


def _drawing(
    outline: Polygon,
    layout: dict,
    g: indexer.Cell,
    depth: float,
    scope: str,
    centres: list[_ThreadCentre],
) -> str:
    left, bottom, right, top = outline.bounds
    width, height = right - left, top - bottom
    scale = min(1.0, 142 / width, 102 / height)
    view = _DrawingView((left + right) / 2, (bottom + top) / 2, scale)
    x1, y1 = view.xy(left, top)
    x2, y2 = view.xy(right, bottom)
    path = view.path(outline)
    crossbar = layout["fork_crossbar_bounds_mm"]
    rails = [crossbar, *layout["fork_rail_bounds_mm"]]
    if layout["fork_lower_tie_bounds_mm"] is not None:
        rails.append(layout["fork_lower_tie_bounds_mm"])
    fork = "".join(view.rect(bounds, "#b0dcd5") for bounds in rails)
    fork += view.rect(
        [-g.shuttle_mm / 2, crossbar[3], g.shuttle_mm / 2, g.rise_mm + g.shuttle_mm / 2],
        "#b0dcd5",
    )
    drive = view.rect(layout["drive_bounds_mm"], "#f5cb72")
    drive_x, drive_y = view.xy(*layout["drive_xy"])

    mid_x = g.span_mm / 4 + g.shuttle_mm / 2
    mid_y = g.rise_mm * (0.5 + g.camber)
    b_mid_y = crossbar[1] - g.gap_mm - mid_y
    leaf_marks = []
    for sign in (-1, 1):
        for row_y in (mid_y, mid_y - g.spacing_mm, b_mid_y, b_mid_y - g.spacing_mm):
            x, y = view.xy(sign * mid_x, row_y)
            leaf_marks.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="1.15" class="leaf"/>')

    threading_marks = []
    table_rows = []
    for i, point in enumerate(centres):
        x, y = view.xy(point.x_mm, point.y_mm)
        threading_marks.append(
            f'<path d="M {x - 1.1:.3f},{y:.3f} h 2.2 M {x:.3f},{y - 1.1:.3f} v 2.2" '
            f'class="thread"/><text x="{x + 1.6:.3f}" y="{y + 1:.3f}" '
            f'class="thread-label">{point.window}</text>'
        )
        ty = 221 + i * 5.3
        table_rows.append(
            f'<text x="19" y="{ty:.2f}">{point.window}</text>'
            f'<text x="75" y="{ty:.2f}" class="number">{point.x_mm:+.3f}</text>'
            f'<text x="123" y="{ty:.2f}" class="number">{point.y_mm:+.3f}</text>'
            f'<text x="188" y="{ty:.2f}" class="number">{point.nearest_cut_edge_mm:.3f}</text>'
        )

    scale_text = f"1:{1 / scale:.3g}"
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="210mm" height="297mm" viewBox="0 0 210 297"
     role="img" aria-labelledby="drawing-title drawing-desc">
  <title id="drawing-title">Nominal series indexer workshop drawing</title>
  <desc id="drawing-desc">The cut outline, clamped outside edges, moving fork, drive land, thin
    flexure leaves and illustrative threading centres in the material to be removed.</desc>
  <defs>
    <marker id="dim" viewBox="0 0 4 4" refX="3.5" refY="2" markerWidth="2.4" markerHeight="2.4"
            markerUnits="userSpaceOnUse" orient="auto-start-reverse">
      <path d="M 0,0 L 4,2 L 0,4" fill="none" stroke="#405c67" stroke-width="0.7"/>
    </marker>
    <marker id="drive" viewBox="0 0 4 4" refX="3.5" refY="2" markerWidth="2.6" markerHeight="2.6"
            markerUnits="userSpaceOnUse" orient="auto">
      <path d="M 0,0 L 4,2 L 0,4 Z" fill="#8d4a0b"/>
    </marker>
  </defs>
  <style>
    text {{ font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 3.15px; fill: #142a33; }}
    .kicker {{ font-size: 2.8px; letter-spacing: 0.45px; font-weight: bold; fill: #176354; }}
    .title {{ font-family: Georgia, serif; font-size: 9px; font-weight: bold; }}
    .heading {{ font-size: 4.1px; font-weight: bold; }}
    .quiet {{ fill: #405c67; }}
    .number {{ text-anchor: end; font-variant-numeric: tabular-nums; }}
    .ext, .dim {{ fill: none; stroke: #405c67; stroke-width: 0.25px; }}
    .dim {{ marker-start: url(#dim); marker-end: url(#dim); }}
    .clamp {{ fill: none; stroke: #244e68; stroke-width: 1px; }}
    .leaf {{ fill: #b5402d; stroke: white; stroke-width: 0.28px; }}
    .thread {{ fill: none; stroke: #405c67; stroke-width: 0.3px; }}
    .thread-label {{ font-size: 2.25px; paint-order: stroke; stroke: white; stroke-width: 0.5px; }}
  </style>
  <rect width="210" height="297" fill="white"/>
  <text x="14" y="17" class="kicker">WORKSHOP DRAWING · NOMINAL RESEARCH GEOMETRY</text>
  <text x="14" y="29" class="title">One-piece series indexer</text>
  <text x="14" y="37" class="quiet">{escape(scope)} · {depth:.3g} mm modelled stock thickness</text>
  <path d="M 14,42 H 196" stroke="#8cadab" stroke-width="0.35"/>

  <path d="{path}" fill="#e6edf0" fill-rule="evenodd"/>
  {fork}{drive}
  <path d="{path}" fill="none" stroke="#142a33" stroke-width="0.25"/>
  <path d="M {x1:.3f},{y1 + 0.6:.3f} V {y2 - 0.6:.3f} M {x2:.3f},{y1 + 0.6:.3f} V {y2 - 0.6:.3f}"
        class="clamp"/>
  <path d="M {x1:.3f},{y1 - 1:.3f} V {y1 - 9:.3f} M {x2:.3f},{y1 - 1:.3f} V {y1 - 9:.3f}"
        class="ext"/>
  <path d="M {x1:.3f},{y1 - 7:.3f} H {x2:.3f}" class="dim"/>
  <text x="110" y="{y1 - 8.5:.3f}" text-anchor="middle">{width:.3f} mm</text>
  <path d="M {x1 - 1:.3f},{y1:.3f} H {x1 - 10:.3f} M {x1 - 1:.3f},{y2:.3f} H {x1 - 10:.3f}"
        class="ext"/>
  <path d="M {x1 - 8:.3f},{y1:.3f} V {y2:.3f}" class="dim"/>
  <text transform="translate({x1 - 10:.3f} 109) rotate(-90)" text-anchor="middle">
    {height:.3f} mm</text>
  <g id="leaf-locations">{"".join(leaf_marks)}</g>
  <g id="threading-centres">{"".join(threading_marks)}</g>
  <path d="M {drive_x:.3f},{drive_y - 8:.3f} V {drive_y:.3f}" fill="none" stroke="#8d4a0b"
        stroke-width="0.8" marker-end="url(#drive)"/>

  <path d="M 15,169.8 h 5" class="clamp"/>
  <text x="23" y="171">Clamp both outside edges</text>
  <rect x="15" y="176" width="5" height="3" fill="#b0dcd5" stroke="#387962" stroke-width="0.2"/>
  <text x="23" y="179">Moving fork and A shuttle</text>
  <circle cx="100" cy="169.8" r="1.15" class="leaf"/>
  <text x="104" y="171">Fragile leaves · {g.blade_t_mm:.3f} mm nominal</text>
  <rect x="98" y="176" width="4" height="3" fill="#f5cb72" stroke="#8d4a0b" stroke-width="0.2"/>
  <text x="104" y="179">Drive land · vertical in-plane hand load</text>
  <path d="M 15,185 v 3 m 0,-1.5 h {20 * scale:.3f} m 0,-1.5 v 3"
        stroke="#142a33" stroke-width="0.4" fill="none"/>
  <text x="39" y="188" class="quiet">Diagram {scale_text} · bar is 20 mm on the part and
    {20 * scale:.2f} mm on paper at 100% print size</text>

  <rect x="14" y="195" width="182" height="83" rx="1.5" fill="#f0f5f4"/>
  <text x="19" y="203" class="heading">Provisional wire threading centres</text>
  <text x="19" y="209" class="quiet">Coordinates match the DXF axes. X points right and Y up.</text>
  <text x="19" y="215" class="kicker">WINDOW</text>
  <text x="75" y="215" class="kicker number">X (MM)</text>
  <text x="123" y="215" class="kicker number">Y (MM)</text>
  <text x="188" y="215" class="kicker number">NEAREST CUT EDGE (MM)</text>
  <path d="M 19,217 H 188" stroke="#8cadab" stroke-width="0.25"/>
  {"".join(table_rows)}
  <text x="19" y="268" class="quiet">
    Each mark is in window waste. Edge distance is measured from the centre.</text>
  <text x="19" y="274" class="quiet">
    Review hole size, wire access and lead-in. The DXF contains cut contours only.</text>
  <text x="14" y="286" class="quiet">
    Nominal outline · check scale and process on the intended stock before cutting.</text>
</svg>
'''


def _csv(columns: Sequence[str], rows: Iterable[Sequence[float | str]]) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue()


def _checklist(report: dict, layout: dict, scope: str, plate_check: dict | None) -> str:
    brief, cell, metrics = report["brief"], report["geometry"], report["metrics"]
    pitch = metrics["pitch_mm"]
    blank_size = f"{layout['width_mm']:.3f} × {layout['height_mm']:.3f} mm"
    qualification = (
        "Check stock grade, yield and surface condition, cut tolerances, contact, out-of-plane "
        "behavior and fatigue on the physical prototype. These model values describe the predicted "
        "response. Determine allowable loads and machining feasibility for the actual part."
    )
    if plate_check is None:
        comparison = "The reduced beam model is the available evidence for this design."
    else:
        comparison = (
            "The supplied nonlinear plate comparison passed its model checks. "
            + plate_check.get("reason", "")
        )
    predicted = []
    if plate_check and plate_check.get("levels"):
        level = plate_check["levels"][-1]
        for side in ("up", "down"):
            if side in level:
                values = level[side]
                predicted.append(
                    f"- Plate {side}, fine mesh. Step {values['pitch_mm']:.3f} mm, "
                    f"push {values['effort_n']:.2f} N, return {values['hold_n']:.2f} N."
                )
    for item in (plate_check or {}).get("width_cases", []):
        level = item["plate"]["levels"][-1]
        up, down = level["up"], level["down"]
        predicted.extend(
            [
                f"- Width bias {item['delta_mm']:+.5g} mm, plate, up / down.",
                f"  Push {up['effort_n']:.2f} / {down['effort_n']:.2f} N, "
                f"return {up['hold_n']:.2f} / {down['hold_n']:.2f} N.",
                f"  Step {up['pitch_mm']:.3f} / {down['pitch_mm']:.3f} mm, "
                f"sampled peak {level['peak_stress_mpa']:.1f} MPa.",
            ]
        )
    if report.get("width_check"):
        for row in report["width_check"]["rows"]:
            predicted.append(
                f"- Width bias {row['delta_mm']:+.5g} mm, beam. Push {row['effort_n']:.2f} N, "
                f"return {row['hold_n']:.2f} N, {row['stress_mpa']:.1f} MPa."
            )
    else:
        predicted.append("- Nominal widths only. Review sensitivity to the finished leaf width.")
    return f"""One-piece series indexer | workshop checklist
Nominal research prototype · {scope}

Model and stock
- Nominal blank {blank_size} on {brief["depth_mm"]:.3g} mm sheet.
- Nominal leaf width {cell["blade_t_mm"]:.3f} mm. Young's modulus {brief["young_gpa"]:.3g} GPa.
- Midspan crown {1000 * cell["rise_mm"] * cell["camber"]:.1f} µm relative to the leaf chord.
  Check the as-cut centreline independently of the finished width.
- Beam model rests at 0 and ±{pitch:.3f} mm from the as-cut centre.
- Peak beam switching and return efforts {metrics["effort_n"]:.3f} and {metrics["hold_n"]:.3f} N.
- Smallest sampled gap {metrics["gap"]["min_gap_mm"]:.3f} mm.
  Peak beam stress {metrics["stress_mpa"]:.1f} MPa.
{chr(10).join(predicted)}

trace.csv gives the beam path. See recipe.json for the full comparison.

{fill(comparison, 76)}
{fill(qualification, 76)}

Before cutting
- Open nominal-mm.dxf in mm. Check overall size and the closed exterior and
  interior contours. The drawing is for setup and inspection.
- Review flatness, thickness, actual material properties, tool access, cut
  compensation and attainable leaf width with the shop process and stock.
  Support the blank as material comes away. Keep handling loads off the leaves.
- Crosses W01 onward are illustrative wire threading centres in window waste.
  Check access, drill radius, lead-in, edge distance and cut order for the
  actual machine. There are no threading holes in the nominal cut geometry.

Fixture and limits
- Hold both outside vertical edges. Keep the two shuttles, fork and leaves
  clear of the fixture across the stroke. Put the drive on the centre of
  the marked square land and apply vertical in-plane displacement through a
  hand-operated fixture with a force gauge and travel readout. Avoid side
  thrust, out-of-plane bending and touching the leaves during movement.
- Set fixture travel limits before loading. Use ±{pitch:.3f} mm as the nominal
  endpoints for the first two controlled legs, with any independently set
  force or travel limit taking precedence. Stop for contact, twisting, loss
  of position control, an abrupt departure from the expected force trace,
  or a permanent offset. Unload before examining the part.

Measure the two legs from zero
1. Start in the unloaded as-cut configuration. Zero measured travel at the
   output land and tare the force gauge. Positive travel and applied force
   both point down. Record the signed applied force at each settled position.
2. From zero, advance slowly toward the positive endpoint using the positive
   travel rows in measurement-template.csv. Control displacement
   when force changes sign. Log actual travel and force in mm and N.
3. Use a separate run for the negative leg, beginning at the verified as-cut
   configuration. Return under displacement control and check that both cells
   and the fork are back at their original positions before zeroing again.
   A centre output reading alone does not identify that configuration.
4. Put the measurements in measurement-template.csv in increasing travel
   order with one centre row. Keep any repeats or return legs in their own
   files. Compare both signed legs with trace.csv. The trace's a_mm is fork
   descent and z_mm is output rise relative to the fork, so travel_mm = a_mm − z_mm.
"""


def unverified(report: dict, plate_check: dict | None) -> bytes:
    """Nominal cut outline of a beam-passing design whose plate check did not finish.

    This is not the workshop pack. It has no drawing, forces or measurement plan, and
    every file name and the notice say that the plate check has not verified it.
    """
    if report.get("passed") is not True:
        raise ValueError("A passing beam report is required for the unverified outline.")
    if plate_check is not None and plate_check.get("passed") is True:
        raise ValueError("The plate check passed. Use the workshop pack.")
    outline, layout = indexer.profile(indexer.Cell(**report["geometry"]))
    if plate_check is None:
        status = "The plate check was not run for this design."
    else:
        status = "The plate check did not finish. " + plate_check.get("reason", "")
    notice = f"""UNVERIFIED nominal outline | one-piece series indexer

Only the reduced beam model supports this design. The nonlinear plate check,
which bends the frame and the leaves together, has not verified it.

{fill(status, 76)}

The workshop ZIP requires a passing plate check on both meshes. This archive
has only the nominal cut contours, so that the outline can be reviewed, nested
or checked with another solver. Do not treat it as a reviewed workshop file.

- unverified-nominal-mm.dxf: closed contours in mm on layer CUT.
- Blank {layout["width_mm"]:.3f} × {layout["height_mm"]:.3f} mm,
  leaf width {report["geometry"]["blade_t_mm"]:.3f} mm,
  sheet {report["brief"]["depth_mm"]:.3g} mm.
- recipe.json: the request and the beam report.
"""
    recipe = {
        "version": 1,
        "status": "unverified",
        "evidence": "Beam model only, plate check not passed",
        "request": {k: report[k] for k in ("brief", "family", "geometry")},
        "report": {k: v for k, v in report.items() if k not in {"curve", "frames", "parts"}},
        "plate_check": plate_check,
    }
    output = BytesIO()
    with ZipFile(output, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("UNVERIFIED.txt", notice)
        archive.writestr("unverified-nominal-mm.dxf", geometry_to_dxf_bytes(outline))
        archive.writestr("recipe.json", json.dumps(recipe, indent=2, allow_nan=False) + "\n")
    return output.getvalue()


def pack(report: dict, plate_check: dict | None = None) -> bytes:
    """Export a nominal workshop bundle for a passing indexer report."""
    if report.get("passed") is not True:
        raise ValueError("A passing beam report is required for the nominal workshop pack.")
    if plate_check is None:
        plate_check = report.get("plate_check")
    if plate_check is not None and plate_check.get("passed") is not True:
        raise ValueError("The supplied nonlinear plate comparison must pass to export the pack.")

    g = indexer.Cell(**report["geometry"])
    outline, layout = indexer.profile(g)
    centres = _thread_centres(outline)
    scope = "Beam model only" if plate_check is None else "Beam model + nonlinear plate comparison"
    pitch = float(report["metrics"]["pitch_mm"])
    summary = {k: v for k, v in report.items() if k not in {"curve", "frames", "parts"}}
    summary["layout"] = layout
    if plate_check is not None:
        summary["plate_check"] = plate_check
    recipe = {
        "version": 1,
        "status": "nominal_research",
        "evidence": scope,
        "request": {k: report[k] for k in ("brief", "family", "geometry")},
        "report": summary,
        "illustrative_threading_centres_mm": [asdict(point) for point in centres],
    }

    output = BytesIO()
    with ZipFile(output, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("nominal-mm.dxf", geometry_to_dxf_bytes(outline))
        archive.writestr(
            "workshop-drawing.svg",
            _drawing(outline, layout, g, report["brief"]["depth_mm"], scope, centres),
        )
        archive.writestr(
            "trace.csv",
            _csv(("travel_mm", "force_n", "energy_mj", "a_mm", "z_mm"), report["curve"]),
        )
        archive.writestr("recipe.json", json.dumps(recipe, indent=2, allow_nan=False) + "\n")
        archive.writestr("shop-checklist.txt", _checklist(report, layout, scope, plate_check))
        archive.writestr(
            "measurement-template.csv",
            _csv(("travel_mm", "force_n"), ((pitch * (i / 10), "") for i in range(-10, 11))),
        )
    return output.getvalue()
