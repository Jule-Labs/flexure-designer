"""Interactive flexure composer (V0).

Two pre-validated modules:

- ``lever_then_lever_reducer`` — wraps the lever_then_lever family at the
  refined-fidelity numerics of canonical seed ``lever_then_lever_cand_0024``
  (refined signed_ratio 77.09, bending 1093 MPa). One parametric knob:
  target reduction ratio (default 100; warning below 50 or above 130).
- ``parallel_blade_z_guide`` — minimal hand-designed Z-stage guide:
  two parallel blades + output plate + mount tabs. Closed-form PRBM:
  vertical translation guide, parasitic-x (lateral) approximation
  ``stroke**2 / (2 * blade_length)`` for the single-stage parallel guide.

Both modules expose typed ports for composition. A composition is a list of
modules + a list of (output_port -> input_port) connections + a frame
rectangle + a mount-tab list.

The composer is intentionally narrow: no FEA, no audit, no canonical-pool
mutations. Kinematics are PRBM only and target ``<30 ms`` per pose.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import struct
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Iterable, Literal


# ---------------------------------------------------------------------------
# Module library — V0 has exactly two modules.
# ---------------------------------------------------------------------------

PortRole = Literal["input", "output", "mount"]
DofAxis = Literal["x", "y"]


@dataclass(frozen=True)
class PortSpec:
    name: str
    role: PortRole
    dof_axis: DofAxis
    # Position in the module's local coordinate frame, mm.
    x_mm: float
    y_mm: float


@dataclass(frozen=True)
class ModuleSchema:
    """Static schema for one V0 module.

    ``parameters`` is the list of dial-able knobs (name, default, min, max,
    unit, label). ``footprint_mm`` is the local-frame bounding rectangle that
    the canvas draws when rendering an instance.
    """

    id: str
    name: str
    family_id: str
    tier: str
    headline: str
    ports: tuple[PortSpec, ...]
    parameters: tuple[dict[str, Any], ...]
    footprint_mm: tuple[float, float]


# The cand_0024 refined ratio is the floor: at 100:1 nominal the seed
# delivers 77.09 of input motion reduction. Below the [70, 130] band the
# canonical pool has cand_0067 at refined ratio 56.66 (50:1 spec). Above the
# band, no production seed exists.
_LEVER_CAND_0024_REFINED_RATIO = 77.09
_LEVER_CAND_0024_FOOTPRINT_MM = (120.0, 80.0)
_LEVER_CAND_0024_BENDING_MPA = 1093.0


_LEVER_MODULE = ModuleSchema(
    id="lever_then_lever_reducer",
    name="Two-stage lever reducer",
    family_id="lever_then_lever",
    tier="production-credible",
    headline="WLI-class motion reducer; default 100:1 from cand_0024 (refined 77.09).",
    ports=(
        # Input on the left edge, mid-height. y-axis displacement.
        PortSpec(name="input", role="input", dof_axis="y", x_mm=0.0, y_mm=40.0),
        # Output on the right edge, mid-height. y-axis (same-sign per family).
        PortSpec(name="output", role="output", dof_axis="y", x_mm=120.0, y_mm=40.0),
        # Mount tabs at the four corners.
        PortSpec(name="mount_bl", role="mount", dof_axis="y", x_mm=0.0, y_mm=0.0),
        PortSpec(name="mount_br", role="mount", dof_axis="y", x_mm=120.0, y_mm=0.0),
    ),
    parameters=(
        {
            "name": "target_ratio",
            "label": "Target reduction (input:output)",
            "default": 100.0,
            "min": 10.0,
            "max": 250.0,
            "unit": "x",
        },
        {
            "name": "plate_thickness_mm",
            "label": "Plate thickness",
            "default": 3.0,
            "min": 1.0,
            "max": 12.0,
            "unit": "mm",
        },
    ),
    footprint_mm=_LEVER_CAND_0024_FOOTPRINT_MM,
)


_Z_GUIDE_BLADE_LENGTH_MM = 35.0
_Z_GUIDE_BLADE_THICKNESS_MM = 0.55
_Z_GUIDE_PLATE_WIDTH_MM = 60.0
_Z_GUIDE_PLATE_HEIGHT_MM = 60.0
_Z_GUIDE_FOOTPRINT_MM = (_Z_GUIDE_PLATE_WIDTH_MM, _Z_GUIDE_PLATE_HEIGHT_MM)


_Z_GUIDE_MODULE = ModuleSchema(
    id="parallel_blade_z_guide",
    name="Parallel-blade Z guide",
    family_id="parallel_blade_z_guide_v0",
    tier="minimal V0 module (kinematic-only)",
    headline="Two parallel blades + output plate + mount tabs. 1:1 collinear y-translation.",
    ports=(
        PortSpec(name="input", role="input", dof_axis="y", x_mm=0.0, y_mm=30.0),
        PortSpec(name="output", role="output", dof_axis="y", x_mm=60.0, y_mm=30.0),
        PortSpec(name="mount_top", role="mount", dof_axis="y",
                 x_mm=0.0, y_mm=60.0),
        PortSpec(name="mount_bot", role="mount", dof_axis="y",
                 x_mm=0.0, y_mm=0.0),
    ),
    parameters=(
        {
            "name": "blade_length_mm",
            "label": "Blade length",
            "default": _Z_GUIDE_BLADE_LENGTH_MM,
            "min": 10.0,
            "max": 80.0,
            "unit": "mm",
        },
        {
            "name": "blade_thickness_mm",
            "label": "Blade thickness",
            "default": _Z_GUIDE_BLADE_THICKNESS_MM,
            "min": 0.2,
            "max": 2.0,
            "unit": "mm",
        },
        {
            "name": "plate_thickness_mm",
            "label": "Plate thickness",
            "default": 3.0,
            "min": 1.0,
            "max": 12.0,
            "unit": "mm",
        },
    ),
    footprint_mm=_Z_GUIDE_FOOTPRINT_MM,
)


MODULE_LIBRARY: dict[str, ModuleSchema] = {
    _LEVER_MODULE.id: _LEVER_MODULE,
    _Z_GUIDE_MODULE.id: _Z_GUIDE_MODULE,
}


def module_library_payload() -> dict[str, Any]:
    """Return the V0 module library as a JSON-serializable dict."""
    return {
        "schema_version": 1,
        "modules": [
            {
                "id": m.id,
                "name": m.name,
                "family_id": m.family_id,
                "tier": m.tier,
                "headline": m.headline,
                "footprint_mm": list(m.footprint_mm),
                "ports": [
                    {
                        "name": p.name,
                        "role": p.role,
                        "dof_axis": p.dof_axis,
                        "x_mm": p.x_mm,
                        "y_mm": p.y_mm,
                    }
                    for p in m.ports
                ],
                "parameters": list(m.parameters),
            }
            for m in MODULE_LIBRARY.values()
        ],
    }


# ---------------------------------------------------------------------------
# Composition model.
# ---------------------------------------------------------------------------


@dataclass
class CompositionModule:
    """A placed module instance in a composition."""

    module_id: str
    instance_id: str
    x_mm: float
    y_mm: float
    parameters: dict[str, float] = field(default_factory=dict)


@dataclass
class CompositionConnection:
    """A typed-port connection between two placed modules."""

    from_instance: str
    from_port: str
    to_instance: str
    to_port: str


@dataclass
class Composition:
    modules: list[CompositionModule] = field(default_factory=list)
    connections: list[CompositionConnection] = field(default_factory=list)
    frame_width_mm: float = 200.0
    frame_height_mm: float = 120.0
    label: str = ""


def composition_from_dict(payload: dict[str, Any]) -> Composition:
    modules = [
        CompositionModule(
            module_id=m["module_id"],
            instance_id=m["instance_id"],
            x_mm=float(m.get("x_mm", 0.0)),
            y_mm=float(m.get("y_mm", 0.0)),
            parameters=dict(m.get("parameters", {})),
        )
        for m in payload.get("modules", [])
    ]
    connections = [
        CompositionConnection(
            from_instance=c["from_instance"],
            from_port=c["from_port"],
            to_instance=c["to_instance"],
            to_port=c["to_port"],
        )
        for c in payload.get("connections", [])
    ]
    return Composition(
        modules=modules,
        connections=connections,
        frame_width_mm=float(payload.get("frame_width_mm", 200.0)),
        frame_height_mm=float(payload.get("frame_height_mm", 120.0)),
        label=str(payload.get("label", "")),
    )


def composition_to_dict(comp: Composition) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "label": comp.label,
        "frame_width_mm": comp.frame_width_mm,
        "frame_height_mm": comp.frame_height_mm,
        "modules": [
            {
                "module_id": m.module_id,
                "instance_id": m.instance_id,
                "x_mm": m.x_mm,
                "y_mm": m.y_mm,
                "parameters": dict(m.parameters),
            }
            for m in comp.modules
        ],
        "connections": [
            {
                "from_instance": c.from_instance,
                "from_port": c.from_port,
                "to_instance": c.to_instance,
                "to_port": c.to_port,
            }
            for c in comp.connections
        ],
    }


def check_port_compatibility(
    from_module_id: str, from_port_name: str,
    to_module_id: str, to_port_name: str,
) -> tuple[bool, str]:
    """Return ``(ok, message)`` for a candidate connection."""
    if from_module_id not in MODULE_LIBRARY:
        return False, f"unknown module id: {from_module_id}"
    if to_module_id not in MODULE_LIBRARY:
        return False, f"unknown module id: {to_module_id}"
    from_module = MODULE_LIBRARY[from_module_id]
    to_module = MODULE_LIBRARY[to_module_id]
    from_port = next((p for p in from_module.ports if p.name == from_port_name), None)
    to_port = next((p for p in to_module.ports if p.name == to_port_name), None)
    if from_port is None:
        return False, f"port {from_port_name} not on module {from_module_id}"
    if to_port is None:
        return False, f"port {to_port_name} not on module {to_module_id}"
    if from_port.role != "output":
        return False, f"source port {from_port_name} must be role=output (got {from_port.role})"
    if to_port.role != "input":
        return False, f"target port {to_port_name} must be role=input (got {to_port.role})"
    if from_port.dof_axis != to_port.dof_axis:
        return False, (
            f"DOF axis mismatch: {from_port_name}.{from_port.dof_axis} -> "
            f"{to_port_name}.{to_port.dof_axis}"
        )
    return True, "ok"


# ---------------------------------------------------------------------------
# PRBM kinematics.
# ---------------------------------------------------------------------------


def _lever_module_kinematics(
    input_displacement_mm: float,
    parameters: dict[str, float],
) -> dict[str, float]:
    """Forward kinematics for the two-stage lever reducer.

    Small-stroke PRBM: output = input / target_ratio, with parasitic-x =
    second-order term proportional to stroke**2 / lever_arm. Sign is
    "same" per the lever_then_lever family witness chain (opposite *
    opposite * same = same). At target_ratio = 100, the canonical seed
    cand_0024 delivers refined ratio ~77.09; we scale linearly inside
    the production band.
    """
    target_ratio = parameters.get("target_ratio", 100.0)
    if target_ratio <= 0.0:
        target_ratio = 1.0
    output = input_displacement_mm / target_ratio
    # Parasitic-x ~ second-order rotation of the lever arms about their pivots.
    # The cand_0024 long arm is ~24 mm; for a 1 mm input that's a ~2.4% rotation
    # producing a fraction-of-microns parasitic_x. Closed-form approximation:
    parasitic_x = (input_displacement_mm ** 2) / (2.0 * 24.0)
    return {
        "output_displacement_mm": output,
        "parasitic_x_mm": parasitic_x,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "parasitic_tilt_rad": input_displacement_mm / 240.0,
    }


def _z_guide_module_kinematics(
    input_displacement_mm: float,
    parameters: dict[str, float],
) -> dict[str, float]:
    """Forward kinematics for the parallel-blade Z guide.

    1:1 collinear y-translation. Single-stage parallel guide parasitic-x
    is the classic ``stroke**2 / (2 * L)`` arc-shortening term where L is
    the blade length. Sign is "same".
    """
    blade_length = float(parameters.get("blade_length_mm", _Z_GUIDE_BLADE_LENGTH_MM))
    if blade_length <= 0.0:
        blade_length = _Z_GUIDE_BLADE_LENGTH_MM
    output = input_displacement_mm
    parasitic_x = (input_displacement_mm ** 2) / (2.0 * blade_length)
    return {
        "output_displacement_mm": output,
        "parasitic_x_mm": parasitic_x,
        "parasitic_y_mm": 0.0,
        "parasitic_tip_rad": 0.0,
        "parasitic_tilt_rad": 0.0,
    }


_MODULE_KINEMATICS = {
    "lever_then_lever_reducer": _lever_module_kinematics,
    "parallel_blade_z_guide": _z_guide_module_kinematics,
}


def module_forward_kinematics(
    module_id: str,
    input_displacement_mm: float,
    parameters: dict[str, float] | None = None,
) -> dict[str, float]:
    if module_id not in _MODULE_KINEMATICS:
        raise ValueError(f"unknown module id: {module_id}")
    return _MODULE_KINEMATICS[module_id](input_displacement_mm, parameters or {})


def composition_forward_kinematics(
    comp: Composition,
    driver_input_mm: float,
) -> dict[str, float]:
    """Walk the composition graph and chain PRBM module kinematics.

    Starts from the module whose input port is NOT the target of any
    connection (the driver-side module). Follows output→input edges. If
    multiple modules are unconnected the leftmost (smallest x) is chosen.
    Returns final output displacement + accumulated parasitic.
    """
    by_id = {m.instance_id: m for m in comp.modules}
    if not by_id:
        return {
            "output_displacement_mm": 0.0,
            "parasitic_x_mm": 0.0,
            "parasitic_y_mm": 0.0,
            "parasitic_tip_rad": 0.0,
            "parasitic_tilt_rad": 0.0,
        }
    incoming_targets = {(c.to_instance, c.to_port) for c in comp.connections}
    incoming_instances = {c.to_instance for c in comp.connections}
    candidates = [m for m in comp.modules if m.instance_id not in incoming_instances]
    if not candidates:
        candidates = list(comp.modules)
    candidates.sort(key=lambda m: m.x_mm)
    current = candidates[0]
    current_input = driver_input_mm
    parasitic_x = 0.0
    parasitic_y = 0.0
    tip = 0.0
    tilt = 0.0
    visited: set[str] = set()
    while True:
        if current.instance_id in visited:
            break
        visited.add(current.instance_id)
        result = module_forward_kinematics(
            current.module_id, current_input, current.parameters,
        )
        parasitic_x += result["parasitic_x_mm"]
        parasitic_y += result["parasitic_y_mm"]
        tip += result["parasitic_tip_rad"]
        tilt += result["parasitic_tilt_rad"]
        current_input = result["output_displacement_mm"]
        next_edge = next(
            (c for c in comp.connections if c.from_instance == current.instance_id),
            None,
        )
        if next_edge is None or next_edge.to_instance not in by_id:
            break
        current = by_id[next_edge.to_instance]
    return {
        "output_displacement_mm": current_input,
        "parasitic_x_mm": parasitic_x,
        "parasitic_y_mm": parasitic_y,
        "parasitic_tip_rad": tip,
        "parasitic_tilt_rad": tilt,
    }


# ---------------------------------------------------------------------------
# Geometry — emit a 2D outline of the composition as a list of closed
# polygons (one per cut feature). Plate outline + lever/blade/mount features.
# ---------------------------------------------------------------------------


def _rect(cx: float, cy: float, w: float, h: float) -> list[tuple[float, float]]:
    x0, x1 = cx - w / 2.0, cx + w / 2.0
    y0, y1 = cy - h / 2.0, cy + h / 2.0
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _module_world_origin(
    module: CompositionModule,
) -> tuple[float, float]:
    return module.x_mm, module.y_mm


def _lever_module_geometry(
    module: CompositionModule,
) -> dict[str, list[list[tuple[float, float]]]]:
    """Return ``{outline, holes}`` polygons for the lever_then_lever_reducer.

    Outline: the module footprint rectangle. Holes: two lever cutouts +
    pivot reliefs that approximate cand_0024's geometry. Wire EDM cuts
    follow the holes; the outline is also a cut.
    """
    ox, oy = _module_world_origin(module)
    w, h = _LEVER_MODULE.footprint_mm
    outline = [
        (ox, oy), (ox + w, oy), (ox + w, oy + h), (ox, oy + h), (ox, oy),
    ]
    holes: list[list[tuple[float, float]]] = []
    # Stage-A lever cutout: a thin rectangle approximating the lever arm
    # carved out of the plate. The pivot is the narrow neck at one end.
    holes.append(_rect(ox + 25, oy + 35, 30, 4))
    holes.append(_rect(ox + 60, oy + 45, 30, 4))
    # Stress-relief slots near pivots.
    holes.append(_rect(ox + 8, oy + 40, 2, 6))
    holes.append(_rect(ox + 45, oy + 50, 2, 6))
    holes.append(_rect(ox + 80, oy + 40, 2, 6))
    # Coupler slot to the output port.
    holes.append(_rect(ox + 100, oy + 40, 8, 1.5))
    return {"outline": [outline], "holes": holes}


def _rect_corners(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _circle_polyline(cx: float, cy: float, r: float, n: int = 24) -> list[tuple[float, float]]:
    pts = [(cx + r * math.cos(2 * math.pi * i / n),
            cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    pts.append(pts[0])
    return pts


def _z_guide_module_geometry(
    module: CompositionModule,
) -> dict[str, list[list[tuple[float, float]]]]:
    """4-blade compound-parallelogram Z-guide. Negative-space cut pattern.

    Material remaining (besides the outer frame ring):
      - Central stage island (28x24 mm by default)
      - Four blade strips, one per stage corner, each with ONE end on
        the frame and the OTHER on the stage:
          top-left:    x in [m, sx0], y in [sy1, sy1+t]
          top-right:   x in [sx1, W-m], y in [sy1, sy1+t]
          bottom-left: x in [m, sx0], y in [sy0-t, sy0]
          bottom-right:x in [sx1, W-m], y in [sy0-t, sy0]
      Each blade is a fixed-guided beam (frame end fixed; stage end
      moves with the rigid stage). For Y motion, all four bend; their
      mirrored chord-shortening cancels parasitic-X at first order.

    Cuts emitted:
      - Top slot:      above the blade band, separating stage from upper frame
      - Bottom slot:   below the blade band
      - Left gap:      left of stage, between top-left and bottom-left blades
      - Right gap:     right of stage
      - Top-middle cut: x in [sx0, sx1], y in [sy1, sy1+t]   *critical*
      - Bot-middle cut: x in [sx0, sx1], y in [sy0-t, sy0]   *critical*
      The two middle cuts break what would otherwise be a continuous
      cross-strip from left frame to right frame, with the stage hung
      from its middle. Without them, "bending" the blade requires
      stretching the strip in tension (or bowing the side walls) -
      not a real flexure mode.
      Plus 8 stress-relief reliefs and 4 corner mount holes.
    """
    ox, oy = _module_world_origin(module)
    w = _Z_GUIDE_PLATE_WIDTH_MM
    h = _Z_GUIDE_PLATE_HEIGHT_MM
    blade_thickness = float(module.parameters.get(
        "blade_thickness_mm", _Z_GUIDE_BLADE_THICKNESS_MM))
    frame_margin = 5.0
    stage_w = 28.0
    stage_h = 24.0
    relief_dia = 1.2
    mount_hole = 4.0
    mount_offset = 2.5

    cx = w / 2.0
    cy = h / 2.0
    sx0 = cx - stage_w / 2.0
    sx1 = cx + stage_w / 2.0
    sy0 = cy - stage_h / 2.0
    sy1 = cy + stage_h / 2.0
    top_blade_y_lo = sy1 - blade_thickness  # blade sits at the TOP of the stage's left/right side
    bot_blade_y_hi = sy0 + blade_thickness  # blade sits at the BOTTOM of the stage's left/right side

    outline = _rect_corners(ox, oy, ox + w, oy + h)
    holes: list[list[tuple[float, float]]] = []

    # Top slot: everything above the stage from frame to frame.
    holes.append(_rect_corners(
        ox + frame_margin, oy + sy1,
        ox + w - frame_margin, oy + h - frame_margin))
    # Bottom slot: everything below the stage.
    holes.append(_rect_corners(
        ox + frame_margin, oy + frame_margin,
        ox + w - frame_margin, oy + sy0))
    # Left-side middle gap: between top-left blade (at top of stage's
    # left side) and bottom-left blade (at bottom of stage's left side).
    holes.append(_rect_corners(
        ox + frame_margin, oy + bot_blade_y_hi,
        ox + sx0, oy + top_blade_y_lo))
    # Right-side middle gap: same on the right.
    holes.append(_rect_corners(
        ox + sx1, oy + bot_blade_y_hi,
        ox + w - frame_margin, oy + top_blade_y_lo))

    # NOTE: Stress-relief reliefs at blade endpoints are deferred. A
    # naive circle centered on the blade-frame interface (radius >
    # blade_thickness/2) severs the blade; correct placement is a
    # quarter-disk tangent to both blade edge AND cut edge at each
    # corner. Wire-EDM operators usually add this in CAM. For V0 we
    # ship without reliefs and let the operator add them.
    _ = relief_dia  # kept for backward-compat with module params; unused

    for (cxh, cyh) in [
        (mount_offset, mount_offset),
        (w - mount_offset - mount_hole, mount_offset),
        (mount_offset, h - mount_offset - mount_hole),
        (w - mount_offset - mount_hole, h - mount_offset - mount_hole),
    ]:
        holes.append(_rect_corners(
            ox + cxh, oy + cyh, ox + cxh + mount_hole, oy + cyh + mount_hole))

    return {"outline": [outline], "holes": holes}


_MODULE_GEOMETRY = {
    "lever_then_lever_reducer": _lever_module_geometry,
    "parallel_blade_z_guide": _z_guide_module_geometry,
}


def composition_polylines(
    comp: Composition,
) -> dict[str, list[list[tuple[float, float]]]]:
    """Aggregate all polylines (outline + holes) from each placed module.

    Returns ``{"frame": [poly], "outlines": [poly...], "holes": [poly...]}``.
    """
    out_outlines: list[list[tuple[float, float]]] = []
    out_holes: list[list[tuple[float, float]]] = []
    for m in comp.modules:
        geom_fn = _MODULE_GEOMETRY.get(m.module_id)
        if geom_fn is None:
            continue
        geom = geom_fn(m)
        out_outlines.extend(geom["outline"])
        out_holes.extend(geom["holes"])
    frame_poly = [
        (0.0, 0.0),
        (comp.frame_width_mm, 0.0),
        (comp.frame_width_mm, comp.frame_height_mm),
        (0.0, comp.frame_height_mm),
        (0.0, 0.0),
    ]
    return {
        "frame": [frame_poly],
        "outlines": out_outlines,
        "holes": out_holes,
    }


# ---------------------------------------------------------------------------
# DXF + STL serializers. Hand-rolled fallback if libraries unavailable.
# ---------------------------------------------------------------------------


def _hand_rolled_dxf(polylines: list[list[tuple[float, float]]]) -> str:
    """Emit a minimal R12 DXF containing LWPOLYLINE entities.

    Sufficient for FreeCAD / LibreCAD to display the closed contours.
    """
    out: list[str] = []
    out.append("0\nSECTION\n2\nHEADER\n0\nENDSEC\n")
    out.append("0\nSECTION\n2\nTABLES\n0\nENDSEC\n")
    out.append("0\nSECTION\n2\nENTITIES\n")
    for poly in polylines:
        if len(poly) < 2:
            continue
        out.append("0\nLWPOLYLINE\n")
        out.append("8\n0\n")
        out.append(f"90\n{len(poly)}\n")
        out.append("70\n1\n")
        for (x, y) in poly:
            out.append(f"10\n{x:.4f}\n20\n{y:.4f}\n")
    out.append("0\nENDSEC\n0\nEOF\n")
    return "".join(out)


def composition_to_dxf_bytes(comp: Composition) -> bytes:
    """Render the composition as a DXF byte stream.

    Layer convention (so wire-EDM CAM tools can distinguish reference
    geometry from cut tool paths):
      - REFERENCE layer: the outer plate outline. NOT a cut path.
      - CUTS layer: every hole emitted by the module geometries. These
        are the wire-EDM tool paths. Module-outline rectangles are
        intentionally NOT emitted — they were a geometric-extent
        annotation, not a real cut.
    """
    polylines = composition_polylines(comp)
    frame_polys = polylines["frame"]
    cut_polys = polylines["holes"]
    try:
        import ezdxf  # type: ignore
    except Exception:
        all_polys: list[list[tuple[float, float]]] = []
        all_polys.extend(frame_polys)
        all_polys.extend(cut_polys)
        return _hand_rolled_dxf(all_polys).encode("ascii")
    doc = ezdxf.new(dxfversion="R2010")
    if "REFERENCE" not in doc.layers:
        doc.layers.add("REFERENCE", color=7)
    if "CUTS" not in doc.layers:
        doc.layers.add("CUTS", color=1)
    msp = doc.modelspace()
    for poly in frame_polys:
        if len(poly) < 2:
            continue
        msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "REFERENCE"})
    for poly in cut_polys:
        if len(poly) < 2:
            continue
        msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "CUTS"})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def _polygon_area(poly: list[tuple[float, float]]) -> float:
    a = 0.0
    n = len(poly)
    for i in range(n - 1):
        x1, y1 = poly[i]
        x2, y2 = poly[i + 1]
        a += x1 * y2 - x2 * y1
    return 0.5 * a


def _ensure_ccw(poly: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return poly if _polygon_area(poly) >= 0 else list(reversed(poly))


def _triangulate_rectangle(poly: list[tuple[float, float]]) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Triangulate the rectangular polygon (5 points, last == first).

    All composer-emitted polygons are rectangles by construction, so a
    simple fan triangulation is sufficient.
    """
    pts = poly[:-1] if poly[0] == poly[-1] else poly
    tris = []
    for i in range(1, len(pts) - 1):
        tris.append((pts[0], pts[i], pts[i + 1]))
    return tris


def _ascii_stl_block(
    triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
    name: str,
) -> str:
    out: list[str] = [f"solid {name}\n"]
    for (a, b, c) in triangles:
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        out.append(f"  facet normal {nx/nl:.6f} {ny/nl:.6f} {nz/nl:.6f}\n")
        out.append("    outer loop\n")
        for v in (a, b, c):
            out.append(f"      vertex {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n")
        out.append("    endloop\n  endfacet\n")
    out.append(f"endsolid {name}\n")
    return "".join(out)


def composition_to_stl_bytes(comp: Composition) -> bytes:
    """Extrude the 2D composition profile (frame minus holes) by plate thickness.

    Uses shapely to compute the true material region as a polygon-with-holes,
    then triangulates with mapbox_earcut. This produces a watertight manifold
    (every edge shared by exactly two triangles), unlike the additive/subtractive
    triangle trick which leaves slivers and confuses some slicers/viewers.
    """
    import numpy as np
    import mapbox_earcut as earcut
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    plate_t = 3.0
    for m in comp.modules:
        if "plate_thickness_mm" in m.parameters:
            plate_t = float(m.parameters["plate_thickness_mm"])
            break

    polylines = composition_polylines(comp)
    frame_poly = Polygon(polylines["frame"][0])
    cut_polys = [Polygon(p) for p in polylines["holes"] if len(p) >= 4]
    cut_union = unary_union(cut_polys) if cut_polys else None
    material = frame_poly.difference(cut_union) if cut_union is not None else frame_poly

    if material.geom_type == "Polygon":
        regions = [material]
    elif material.geom_type == "MultiPolygon":
        regions = list(material.geoms)
    else:
        regions = []

    triangles: list[tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]] = []
    z_top = plate_t
    z_bot = 0.0

    def _coords(ring) -> list[tuple[float, float]]:
        pts = list(ring.coords)
        if pts and pts[0] == pts[-1]:
            pts = pts[:-1]
        return [(float(p[0]), float(p[1])) for p in pts]

    for region in regions:
        exterior = _coords(region.exterior)
        interiors = [_coords(r) for r in region.interiors]
        verts: list[tuple[float, float]] = list(exterior)
        rings = [len(exterior)]
        for ring in interiors:
            verts.extend(ring)
            rings.append(rings[-1] + len(ring))
        arr = np.array(verts, dtype=np.float64).reshape(-1, 2)
        idx = earcut.triangulate_float64(arr, np.array(rings, dtype=np.uint32))
        for k in range(0, len(idx), 3):
            a = tuple(arr[idx[k]])
            b = tuple(arr[idx[k + 1]])
            c = tuple(arr[idx[k + 2]])
            triangles.append(((a[0], a[1], z_top), (b[0], b[1], z_top), (c[0], c[1], z_top)))
            triangles.append(((c[0], c[1], z_bot), (b[0], b[1], z_bot), (a[0], a[1], z_bot)))
        for ring in [exterior] + interiors:
            n = len(ring)
            for i in range(n):
                x1, y1 = ring[i]
                x2, y2 = ring[(i + 1) % n]
                triangles.append(((x1, y1, z_bot), (x2, y2, z_bot), (x2, y2, z_top)))
                triangles.append(((x1, y1, z_bot), (x2, y2, z_top), (x1, y1, z_top)))

    text = _ascii_stl_block(triangles, "flexure_composition")
    return text.encode("ascii")


# ---------------------------------------------------------------------------
# Persistence.
# ---------------------------------------------------------------------------


def composition_id(comp: Composition) -> str:
    payload = json.dumps(composition_to_dict(comp), allow_nan=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def save_composition(comp: Composition, root_dir: Path) -> str:
    root_dir.mkdir(parents=True, exist_ok=True)
    cid = composition_id(comp)
    (root_dir / f"{cid}.json").write_text(
        json.dumps(composition_to_dict(comp), allow_nan=False, indent=2),
        encoding="utf-8",
    )
    return cid


def load_composition(cid: str, root_dir: Path) -> Composition:
    path = root_dir / f"{cid}.json"
    if not path.is_file():
        raise FileNotFoundError(f"composition {cid} not found at {path}")
    return composition_from_dict(json.loads(path.read_text(encoding="utf-8")))


def export_filename(comp: Composition, extension: str) -> str:
    cid = composition_id(comp)
    return f"wli_z_stage_v0_{cid}.{extension}"


# Module-level metadata used by tests + server introspection.
LEVER_CAND_0024_REFINED_RATIO = _LEVER_CAND_0024_REFINED_RATIO
LEVER_CAND_0024_BENDING_MPA = _LEVER_CAND_0024_BENDING_MPA
Z_GUIDE_BLADE_LENGTH_MM = _Z_GUIDE_BLADE_LENGTH_MM
