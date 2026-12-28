"""ZIP for 3D printing: the standard 3MF plus a short PRINT.md (issue #38).

The 3MF is the file that ``export_3mf.geometry_to_3mf_bytes`` writes, byte for byte,
so it stays a plain core-spec 3MF with no slicer settings. PRINT.md holds what a 3MF
cannot carry: orientation, wall construction, material assumptions, suggested
settings and warnings for this design. Its numbers come from the composition, the
exported outline, the material registry and the process assumptions that the
manufacturability checks already use. Nothing here is a print test.

Public API:
    flexure_widths(comp) -> list[tuple[str, float]]
    print_warnings(comp, geom, thickness_mm, material, technique) -> list[str]
    print_notes(comp, geom, thickness_mm, material, technique) -> str
    print_package_bytes(comp, geom, thickness_mm, material, technique) -> bytes
"""
from __future__ import annotations

import io
import math
import zipfile
from typing import TYPE_CHECKING

from flexure_designer_gen3.builder.export_3mf import _polygons, geometry_to_3mf_bytes
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM, _find_fusing_gaps
from flexure_designer_gen3.builder.materials import MATERIALS
from flexure_designer_gen3.builder.tolerance import _PROCESS_TOLERANCE_MM

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

# The extrusion width that the wall count assumes. PRINT.md states it, with the rule
# for another width.
LINE_WIDTH_MM = 0.4

# The in-plane flexing width of each compliant module and the default its mechanics use.
_WIDTH_PARAMETER = {
    "fixed_guided_blade": ("thickness_mm", 0.5),
    "fixed_fixed_blade": ("thickness_mm", 0.5),
    "lever": ("hinge_thickness_mm", 0.5),
    "notch_hinge": ("notch_thickness_mm", 0.4),
    "cross_spring_pivot": ("blade_width_mm", 0.5),
}

_TECHNIQUES = {
    "raw": "raw outline",
    "fdm": "3D print: frame + mounting",
    "wire_edm": "wire EDM slots",
    "slot_plate_fdm": "slot plate, FDM",
    "slot_plate_edm": "slot plate, wire EDM",
    "slot_plate_laser": "slot plate, laser",
}


def flexure_widths(comp: Composition) -> list[tuple[str, float]]:
    """(module id, width in mm) of every flexure, narrowest first."""
    out = []
    for module in comp.modules:
        if module.module_id in _WIDTH_PARAMETER:
            key, default = _WIDTH_PARAMETER[module.module_id]
            name = str(module.instance_id).replace("|", "/")  # it goes in a Markdown table
            out.append((name, float((module.parameters or {}).get(key, default))))
    return sorted(out, key=lambda item: (item[1], item[0]))


def _wall_loops(width_mm: float) -> int:
    """Wall loops that fill ``width_mm``: each loop puts one line on either side."""
    return max(1, math.ceil(width_mm / (2 * LINE_WIDTH_MM) - 1e-9))


def print_warnings(comp: Composition, geom, thickness_mm: float, material: str,
                   technique: str) -> list[str]:
    """Warnings that apply to this design and outline. Empty if none do."""
    floor = _PROCESS_FLOOR_MM["fdm"]
    widths = flexure_widths(comp)
    out = []
    if technique == "raw":
        out.append("This is the raw outline. It has no frame and no mounting holes. Choose "
                   "**3D print: frame + mounting** or **Slot plate, FDM** under **Export > For** "
                   "for a part you can mount.")
    elif technique not in ("fdm", "slot_plate_fdm"):
        out.append(f"This outline was made for another process "
                   f"({_TECHNIQUES.get(technique, technique)}). "
                   "Choose an FDM technique under **Export > For** for a printed part.")
    props = MATERIALS.get(material)
    if props is None:
        out.append(f"The app has no data for the material `{material}`.")
    elif not props.is_print:
        out.append(f"The design's material is `{material}`, which is not one of the app's print "
                   "materials. Its stiffness and stress results do not describe a plastic print. "
                   "Set the material to the filament you will use and validate the design again.")
    thin = [(name, w) for name, w in widths if w < floor]
    if thin:
        names = ", ".join(f"{name} ({w:g} mm)" for name, w in thin)
        out.append(f"Narrower than the {floor:g} mm the app assumes a printer can make: {names}. "
                   "The slicer may drop these walls or the printer may fuse them. Widen them or "
                   "choose a finer process.")
    flat = [(name, w) for name, w in widths if w >= thickness_mm]
    if flat:
        names = ", ".join(f"{name} ({w:g} mm)" for name, w in flat)
        out.append(f"At least as wide as the part is tall ({thickness_mm:g} mm): {names}. "
                   "These bend out of the plane at least as easily as in it.")
    gaps = _find_fusing_gaps(geom, floor)
    if gaps:
        places = ", ".join(f"({(x0 + x1) / 2:.1f}, {(y0 + y1) / 2:.1f})" for x0, y0, x1, y1 in gaps)
        out.append(f"Enclosed gaps narrower than {floor:g} mm may print closed and lock the "
                   f"mechanism. Their centres (x, y) in mm: {places}.")
    parts = len(_polygons(geom))
    if parts > 1:
        out.append(f"The outline has {parts} separate parts, so the 3MF has {parts} objects. "
                   "They are not joined to each other. Check that this is what you want.")
    return out


def _wall_section(comp: Composition) -> list[str]:
    widths = flexure_widths(comp)
    if not widths:
        return ["This design has no flexure modules, so there is no wall count to suggest."]
    tolerance = _PROCESS_TOLERANCE_MM["fdm"][0]
    narrow, loops = widths[0][1], _wall_loops(widths[-1][1])
    lines = [
        f"The flexures must be solid walls with no sparse infill inside. Set **{loops} wall "
        f"loop{'' if loops == 1 else 's'}** or more for the whole part.",
        "",
        "| Flexure | Width (mm) | Wall loops that fill it |",
        "|---|---:|---:|",
        *(f"| {name} | {w:g} | {_wall_loops(w)} |" for name, w in widths),
        "",
        f"The count assumes {LINE_WIDTH_MM:g} mm lines. For another line width, divide the flexure "
        "width by twice the line width and round up.",
        "",
        "Look at the sliced preview, layer by layer. Every flexure should be continuous wall lines "
        "along its full length.",
    ]
    if narrow > tolerance:
        high, low = ((1 + s * tolerance / narrow) ** 3 - 1 for s in (1, -1))
        lines += [
            "",
            "Bending stiffness goes with the cube of the width. At the app's assumed FDM tolerance "
            f"of ±{tolerance:.2f} mm, the narrowest flexure ({narrow:g} mm) could be "
            f"{-100 * low:.0f} % softer to {100 * high:.0f} % stiffer. "
            "Measure the printed width before you compare forces.",
        ]
    return lines


def _material_section(material: str) -> list[str]:
    props = MATERIALS.get(material)
    if props is None:
        return [f"Design material: `{material}`. The app has no data for it."]
    comparison = []
    if props.is_print:
        modulus = props.property_source("E_mpa")
        strength = props.property_source("yield_mpa")
        if modulus and strength and modulus.source == strength.source:
            comparison = [modulus.source, "", modulus.conditions, strength.conditions, ""]
    return [
        f"Design material: `{material}`. The app's results use an elastic modulus of "
        f"{props.E_mpa:g} MPa and a yield strength of {props.yield_mpa:g} MPa.",
        "",
        *([f"Basis: {props.source}.", ""] if props.is_print else []),
        *comparison,
        "The app treats the material as the same in every direction. It does not model layer "
        "adhesion, creep, heat or ageing. Your filament and settings will differ. Do not leave "
        "the part loaded in a bent position unless you have tested that.",
    ]


def print_notes(comp: Composition, geom, thickness_mm: float, material: str,
                technique: str) -> str:
    """PRINT.md for this design."""
    x0, y0, x1, y1 = geom.bounds
    warnings = print_warnings(comp, geom, thickness_mm, material, technique)
    name = " ".join((getattr(comp, "label", "") or "Flexure").split())
    return "\n".join([
        f"# Print notes: {name}",
        "",
        "For `flexure.3mf` in this ZIP. The 3MF holds the shape in millimetres and the material "
        "name. It has no slicer settings, so set these yourself. They are starting points "
        "calculated from the design. No print has been tested.",
        "",
        f"- Size: {x1 - x0:.1f} × {y1 - y0:.1f} × {thickness_mm:g} mm",
        f"- Outline: {_TECHNIQUES.get(technique, technique)}",
        "",
        "## Warnings for this design",
        "",
        *([f"- {w}" for w in warnings] or [
            "None of the app's print checks found a problem: flexure width, enclosed gaps, "
            "separate parts, material and technique."]),
        "",
        "## Orientation",
        "",
        f"Print flat, as the file opens: the outline on the bed and the {thickness_mm:g} mm "
        "thickness upright. Each flexure is then an upright wall, and its lines run along its "
        "length. Do not stand the part on edge. The shape has no overhangs, so it "
        "needs no supports.",
        "",
        "## Walls",
        "",
        *_wall_section(comp),
        "",
        "## Material",
        "",
        *_material_section(material),
        "",
        "## Suggested settings",
        "",
        "| Setting | Value |",
        "|---|---|",
        "| Scale | 100 %, millimetres |",
        "| Wall loops | See **Walls** |",
        "| Infill | 100 %, to match the solid material the app assumes |",
        "| Supports | Off |",
        "| Seam | On the frame or a thick body, away from the flexures |",
        "| Layer height, temperatures, speed, cooling | Your slicer's profile for the filament |",
        "",
        "## After printing",
        "",
        "1. Check that every gap is open and nothing is fused to the frame.",
        "2. Measure the width of each flexure and compare it with the table above.",
        "3. Move the part by hand through a small part of its stroke first. Then measure travel "
        "and force.",
        "",
    ])


def print_package_bytes(comp: Composition, geom, thickness_mm: float, material: str,
                        technique: str = "raw") -> bytes:
    """ZIP with ``flexure.3mf`` and ``PRINT.md``. Raises ValueError for an empty outline."""
    model = geometry_to_3mf_bytes(geom, thickness_mm, material, technique=technique)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("flexure.3mf", model)
        zf.writestr("PRINT.md", print_notes(comp, geom, thickness_mm, material, technique))
    return buf.getvalue()
