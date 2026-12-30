"""Experimental isotropic plywood approximation (issue #45, stage 2).

Plywood is a user material with ``plies`` set (builder/user_materials.py). This module has the
built-in stock and checks a design against the stock that the values belong to.

One modulus, along the face grain, stands for the whole sheet. That is a first estimate for
in-plane bending of flexures that all run along the face grain. If the design breaks an
assumption that can be checked here (sheet thickness, ply count, one flexure direction), the
stress limit does not apply and is withheld. The values are never scaled to another stock.

Orthotropic behaviour is not modelled.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from flexure_designer_gen3.builder.user_materials import (
    UserMaterial,
    used_materials,
    user_material,
)

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

_BOOK = "Handbook of Finnish Plywood, Finnish Forest Industries Federation, 2002"
_CLIMATE = "conditioned at 20 °C and 65 % relative humidity (p. 17)"

# Directions closer than this count as one. It absorbs rounding in module placement and is
# not a limit on how far a flexure may run off the grain.
_SAME_DIRECTION_DEG = 1.0


def birch_4mm_3ply() -> UserMaterial:
    """Finnish birch plywood, 4 mm nominal, three plies. The only stock with built-in values."""
    return user_material(
        name="Birch plywood 4 mm, 3-ply",
        stock="Finnish birch plywood, sanded, 4 mm nominal (mean 3.6 mm), 3 cross-banded plies",
        # Table 2-3, p. 16: Finnish plywood thickness tolerance for 4 mm nominal.
        thickness_mm=[3.5, 4.1], plies=3, sheet_plies=3,
        E_mpa={"value": 10694.0, "status": "published", "source": f"{_BOOK}, Table 3-2, p. 19",
               "conditions": "Mean modulus in tension and compression along the face grain, full "
                             f"cross section, EN 789, {_CLIMATE}"},
        yield_mpa={"value": 31.8, "status": "published", "source": f"{_BOOK}, Table 3-2, p. 19",
                   "conditions": "Characteristic (5th percentile) compression strength along the "
                                 "face grain, the lower of compression and tension (45.8 MPa). "
                                 f"5 minute load, {_CLIMATE}. Not a yield stress or a design "
                                 "value"},
        density_kg_m3={"value": 680.0, "status": "published",
                       "source": f"{_BOOK}, Table 3-1, p. 18",
                       "conditions": "Mean, birch with 1.4 mm plies, 65 % relative humidity"},
        panel_shear_mpa={"value": 620.0, "status": "published",
                         "source": f"{_BOOK}, Table 3-7, p. 20",
                         "conditions": "Mean modulus of rigidity in panel shear, 4 mm nominal"},
        note="Set the sheet thickness to the measured value. The handbook gives no fatigue value "
             "for this stock and no row for 3 mm sheet. Strength and stiffness fall as moisture "
             "rises (pp. 22-23).",
    )


def stocks() -> list[UserMaterial]:
    """The built-in plywood stocks."""
    return [birch_4mm_3ply()]


def plywood_materials(comp: Composition) -> list[UserMaterial]:
    return [m for m in used_materials(comp) if m.is_plywood]


def _blade_angles(comp: Composition, material_id: str) -> list[tuple[str, float]]:
    """Owner and direction of each flexing element in this material, in degrees from +X.

    Read from the lowered model, so a crossed pivot gives two directions. Raises if the
    composition cannot be lowered.
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model

    members = {m.instance_id for m in comp.modules
               if str((m.parameters or {}).get("material")) == material_id}
    model = lower_composition_to_model(comp, allow_output_fallback=True).model
    at = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    found: list[tuple[str, float]] = []
    # Resolve the longest namespace across all materials before filtering.
    # Otherwise a steel module called a::b can appear to belong to plywood module a.
    owners = sorted((m.instance_id for m in comp.modules), key=len, reverse=True)
    for e in model.elements:
        if e.family != "blade":
            continue
        owner = next((key for key in owners if e.name.startswith(f"{key}::")), None)
        if owner is None or owner not in members:
            continue
        (x0, y0), (x1, y1) = at[e.node_a], at[e.node_b]
        angle = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0
        found.append((owner, angle))
    return found


def _offset(a: float, b: float) -> float:
    """Smallest angle between undirected axes, in degrees."""
    return abs((a - b + 90.0) % 180.0 - 90.0)


def _within_tolerance(offset: float) -> bool:
    return offset <= _SAME_DIRECTION_DEG + 1e-9  # coordinate roundoff


def _directions(angles: list[float]) -> list[float]:
    if not angles:
        return []
    # Start just after the largest gap on the 180° circle, so a group can
    # straddle zero. Compare to its first axis to prevent transitive chaining.
    axes = sorted(a % 180.0 for a in angles)
    gaps = [b - a for a, b in zip(axes, axes[1:] + [axes[0] + 180.0], strict=True)]
    start = (gaps.index(max(gaps)) + 1) % len(axes)
    ordered = axes[start:] + [a + 180.0 for a in axes[:start]]
    low = high = ordered[0]
    centers = []
    for axis in ordered[1:]:
        if not _within_tolerance(_offset(axis, low)):
            centers.append((low + high) / 2)
            low = axis
        high = axis
    centers.append((low + high) / 2)
    return sorted(round(a, 1) % 180.0 for a in centers)


def flexure_directions(comp: Composition, material_id: str) -> list[float]:
    """Centers of blade direction groups, rounded to tenths of a degree."""
    return _directions([axis for _, axis in _blade_angles(comp, material_id)])


def _check(
    comp: Composition, m: UserMaterial
) -> tuple[list[str], str, dict[str, float] | None]:
    """Where the design leaves the stock's range, blade directions and offsets."""
    problems = []
    assert m.thickness_mm is not None  # Required for plywood by UserMaterial.
    low, high = m.thickness_mm
    sheets = sorted({float(x.parameters.get("out_of_plane_thickness_mm", 3.0))
                     for x in comp.modules if str((x.parameters or {}).get("material")) == m.id})
    off = [t for t in sheets if not low - 1e-9 <= t <= high + 1e-9]
    if off:
        problems.append(f"the values are for {m.thickness_text} sheet, but the design uses "
                        f"{', '.join(f'{t:g}' for t in off)} mm")
    if m.sheet_plies != m.plies:
        problems.append(f"the values are for {m.plies}-ply sheet, but the sheet to be cut has "
                        f"{m.sheet_plies} plies")
    try:
        blades = _blade_angles(comp, m.id)
    except Exception:  # noqa: BLE001 -- an unfinished design cannot be lowered yet
        blades = []
    if not blades or any(not math.isfinite(axis) for _, axis in blades):
        problems.append("the face grain cannot be checked against the flexures")
        return problems, "The flexure direction could not be read from this design.", None
    angles = _directions([axis for _, axis in blades])
    text = " and ".join(f"{a:g}°" for a in angles)
    if m.face_grain_angle_deg is not None:
        grain = m.face_grain_angle_deg % 180.0
        direction = f"Face grain at {grain:.12g}° from +X. Flexures at {text} from +X."
        # Check each element before grouping. A crossed pivot has more than one axis.
        offsets: dict[str, float] = {}
        for owner, axis in blades:
            offsets[owner] = max(offsets.get(owner, 0.0), _offset(axis, grain))
        offsets = dict(sorted(offsets.items()))
        outside = {key: value for key, value in offsets.items() if not _within_tolerance(value)}
        if outside:
            problems.append("one or more flexures differ from the specified face grain "
                            f"by more than {_SAME_DIRECTION_DEG:g}°")
            details = ", ".join(f"{key} ({value:.12g}°)" for key, value in outside.items())
            direction += f" Outside tolerance (largest offset per module) — {details}."
        return problems, direction, offsets
    if len(angles) > 1:
        problems.append(f"the flexures span more than {_SAME_DIRECTION_DEG:g}° "
                        f"(directions near {text} from +X). Enter the sheet angle to check "
                        "each flexure against the face grain")
    return problems, (f"Cut the sheet with its face grain at {text} from +X." if len(angles) == 1
                      else ""), None


def stock_problems(comp: Composition) -> list[str]:
    """Why the plywood values do not apply to this design. Empty if no reason was found."""
    return [f"{m.name}: {p}." for m in plywood_materials(comp) for p in _check(comp, m)[0]]


def material_reports(comp: Composition) -> list[dict[str, Any]]:
    """``UserMaterial.report()`` for each user material, with the design checks for plywood."""
    out = []
    for m in used_materials(comp):
        report = m.report()
        if m.is_plywood:
            problems, direction, offsets = _check(comp, m)
            report["grain_offsets_deg"] = offsets
            report["grain_direction"] = direction
            report["stock_problems"] = [f"Outside the source stock: {p}." for p in problems]
            if problems:
                report["stress_limit_mpa"] = None
                report["stress_limit_basis"] = ("unavailable: the published limit does not apply "
                                                "to this design")
        out.append(report)
    return out


def warning_text(report: dict[str, Any]) -> str:
    """The audit warning for one entry of ``material_reports``."""
    if not report.get("experimental"):
        return (f"User-supplied material: {report['name']}. Its values were not checked. "
                + " ".join([report["model_note"], *report["unavailable"]]))
    parts = [f"EXPERIMENTAL plywood approximation: {report['name']}.", *report["stock_problems"]]
    if report["stock_problems"]:
        parts.append("The strength check is unavailable, and motion, force and frequency are "
                     "extrapolated.")
    parts += [report["model_note"], *report["limitations"], report["grain_direction"],
              *report["unavailable"]]
    return " ".join(filter(None, parts))


__all__ = [
    "birch_4mm_3ply", "flexure_directions", "material_reports", "plywood_materials",
    "stock_problems", "stocks", "warning_text",
]
