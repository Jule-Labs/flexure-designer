"""Compare Freeform designs against one saved brief (#70).

Every design is evaluated with the same reference brief and the same linear
beam model. Differences in stock, mounts, load case or axes are reported
before any ranking, and a ranking is withheld while any remain. Each result
keeps the design's own saved brief, revision and verification status, and
lists the results that need rechecking where that brief differs from the
reference.
"""

from typing import Any, Literal

from pydantic import Field
from shapely.errors import GEOSException  # type: ignore[import-untyped]

from .beam_brief import BeamBrief
from .composition import Anchor, Composition, composition_from_dict
from .render_members import render_members
from .studio import Record

MODEL = "Linear beam estimate"
VERIFICATION = "Unverified · plate, process and clearance checks required"
OBJECTIVES = {"force": "force", "stress": "stress", "drift": "drift", "footprint": "footprint_mm2"}

# Which results a change to one brief field invalidates. A changed stroke or
# port assignment changes the load case, so every reading must be redone.
_EVERYTHING = ("stroke", "signed output", "force", "stress", "drift", "verdicts")
AFFECTS = {
    "stroke": _EVERYTHING,
    "input_id": _EVERYTHING,
    "output_id": _EVERYTHING,
    "mounts": _EVERYTHING,
    "input_axis": _EVERYTHING,
    "output_axis": _EVERYTHING,
    "ratio": ("ratio verdict",),
    "tolerance": ("ratio verdict",),
    "direction": ("direction verdict",),
    "max_force": ("force verdict",),
    "max_stress": ("stress verdict",),
    "max_drift": ("drift verdict",),
    "max_rotation_deg": ("tilt verdict",),
    "min_cross": ("cross stiffness verdict",),
    "min_z": ("Z stiffness verdict",),
    "min_cross_n_mm": ("cross stiffness verdict",),
    "min_z_n_mm": ("Z stiffness verdict",),
    "max_travel_n_mm": ("travel stiffness verdict",),
}


class Design(Record):
    label: str = Field(min_length=1, max_length=200)
    revision: str = Field(default="", max_length=400)
    composition: dict[str, Any]
    brief: BeamBrief | None = None
    process: Literal["wire_edm", "laser", "fdm"] | None = None


class BriefComparison(Record):
    brief: BeamBrief
    designs: list[Design] = Field(min_length=2, max_length=8)
    objective: Literal["force", "stress", "drift", "footprint"] = "force"


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def signature(design: Design, comp: Composition) -> dict[str, Any]:
    """Stock, mounts, load case and axes of one design, in mm."""
    modules = [m.parameters for m in comp.modules]
    anchors = {a.role: a for a in comp.anchors if a.role != "mount"}

    def port(a: Anchor | None) -> dict[str, Any] | None:
        return None if a is None else {"id": a.id, "x_mm": _round(a.x_mm), "y_mm": _round(a.y_mm)}

    depth = "out_of_plane_thickness_mm"
    return {
        "stock": {
            "materials": sorted({str(p["material"]) for p in modules if "material" in p}),
            "depth_mm": sorted({_round(p[depth]) for p in modules if depth in p}),
            "process": design.process,
        },
        # Ground type and bolt geometry (#83) are part of the mount: two designs that differ
        # only in how a mount is held are flagged, not ranked.
        "mounts": sorted(
            (
                {
                    "id": a.id,
                    "x_mm": _round(a.x_mm),
                    "y_mm": _round(a.y_mm),
                    "pinned": sorted(a.pin_dofs),
                    "ground": a.ground,
                    "bolt_holes": sorted(
                        (
                            {
                                "id": h.id,
                                "x_mm": _round(h.x_mm),
                                "y_mm": _round(h.y_mm),
                                "diameter_mm": _round(h.diameter_mm),
                            }
                            for h in a.bolt_holes
                        ),
                        key=lambda h: str(h["id"]),
                    ),
                    "bolt_head_diameter_mm": _round(a.bolt_head_diameter_mm),
                    "bolt_edge_mm": _round(a.bolt_edge_mm),
                }
                for a in comp.anchors
                if a.role == "mount"
            ),
            key=lambda m: str(m["id"]),
        ),
        "load": {"input": port(anchors.get("input")), "output": port(anchors.get("output"))},
        "axes": {
            "input": getattr(anchors.get("input"), "force_axis", None),
            "output": getattr(anchors.get("output"), "motion_axis", None),
        },
    }


def _differences(reference: dict[str, Any], other: dict[str, Any]) -> list[dict[str, Any]]:
    """Categories and parts in which ``other`` differs from ``reference``."""
    found = []
    for category in ("stock", "mounts", "load", "axes"):
        a, b = reference[category], other[category]
        if category == "mounts":
            if a != b:
                found.append({"category": "mounts", "field": "mounts", "reference": a, "value": b})
            continue
        for key in a:
            if a[key] != b[key]:
                found.append(
                    {"category": category, "field": key, "reference": a[key], "value": b[key]}
                )
    return found


def recheck(reference: BeamBrief, saved: BeamBrief | None) -> list[dict[str, Any]]:
    """Fields of a design's saved brief that differ from the reference, and what they affect."""
    if saved is None:
        return [{"field": "brief", "saved": None, "reference": None, "affects": list(_EVERYTHING)}]
    a, b = reference.model_dump(), saved.model_dump()
    return [
        {"field": key, "saved": b[key], "reference": a[key], "affects": list(AFFECTS[key])}
        for key in AFFECTS
        if a[key] != b[key]
    ]


def footprint(comp: Composition) -> dict[str, float]:
    assembly = render_members(comp)
    if assembly.skipped_ids or assembly.errored_ids:
        raise ValueError(
            "Could not render " + ", ".join(assembly.skipped_ids + assembly.errored_ids)
        )
    x0, y0, x1, y1 = assembly.union.bounds
    return {
        "footprint_w_mm": x1 - x0,
        "footprint_h_mm": y1 - y0,
        "footprint_mm2": (x1 - x0) * (y1 - y0),
    }


def _evaluate(brief: BeamBrief, comp: Composition) -> dict[str, Any]:
    metrics: dict[str, Any] = brief.compare(comp)
    metrics["stroke_mm"] = brief.stroke
    metrics["output_mm"] = metrics["travel_mm"] * metrics["output_sign"]
    metrics.update(footprint(comp))
    return metrics


def _name(index: int, row: dict[str, Any]) -> str:
    """A row's label with its revision, or its position if it has none."""
    return f"{row['label']} ({row['revision'] or f'row {index + 1}'})"


def compare(req: BriefComparison) -> dict[str, Any]:
    brief = req.brief
    rows = []
    for design in req.designs:
        try:
            comp = composition_from_dict(design.composition)
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{design.label}: invalid composition. {exc}") from exc
        row: dict[str, Any] = {
            "label": design.label,
            "revision": design.revision,
            "brief": None if design.brief is None else design.brief.model_dump(),
            "signature": signature(design, comp),
            "recheck": recheck(brief, design.brief),
            "evidence": {"model": MODEL, "verification": VERIFICATION},
            "load_direction": {
                "input": f"{brief.input_id} +{brief.input_axis}",
                "output": f"{brief.output_id} {brief.output_axis}",
                "required": brief.direction,
            },
        }
        try:
            metrics = _evaluate(brief, comp)
        except (ValueError, ArithmeticError, RuntimeError, KeyError, GEOSException) as exc:
            row.update(metrics=None, unresolved=str(exc))
        else:
            row["metrics"] = metrics
            row["evidence"].update(direction=metrics["direction"], failed=metrics["failed"])
        rows.append(row)

    # Labels are editable display names and may repeat, so rows are identified by their
    # position in the request ("row", from 0) and named with their revision.
    first = rows[0]["signature"]
    flags = []
    for index, row in enumerate(rows[1:], start=1):
        for difference in _differences(first, row["signature"]):
            flags.append({"design": row["label"], "row": index, **difference})
    unresolved = [_name(i, row) for i, row in enumerate(rows) if row["metrics"] is None]
    key = OBJECTIVES[req.objective]
    order = None
    if flags:
        ranking, reason = (
            None,
            "Not ranked: the designs differ in "
            + ", ".join(sorted({f["category"] for f in flags}))
            + ".",
        )
    elif unresolved:
        ranking, reason = None, "Not ranked: unresolved " + ", ".join(unresolved) + "."
    else:
        order = sorted(
            range(len(rows)),
            key=lambda i: (len(rows[i]["metrics"]["failed"]), rows[i]["metrics"][key]),
        )
        ranking, reason = (
            [rows[i]["label"] for i in order],
            (f"Fewest missed limits, then lowest {req.objective}. {MODEL}s only."),
        )
    return {
        "brief": brief.model_dump(),
        "objective": req.objective,
        "designs": rows,
        "flags": flags,
        "ranking": ranking,
        "ranking_rows": order,
        "ranking_note": reason,
        "notes": [
            f"{MODEL}s at the brief's {brief.stroke:g} mm input stroke. "
            "Footprint is the bounding box of the rendered members.",
        ],
    }
