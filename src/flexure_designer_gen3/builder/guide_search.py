"""Fixed-interface guide comparison on one sheet and one linear beam model."""

from dataclasses import replace
from math import cos, radians, sin
from random import Random
from typing import Literal

from pydantic import Field
from shapely.errors import GEOSException

from .beam_brief import BeamBrief
from .composition import composition_from_dict, composition_to_dict
from .fabrication import _PROCESS_FLOOR_MM
from .manufacturability_gate import gate_manufacturability
from .render_members import render_members
from .studio import Record, Selection, _path

FAMILIES = {"compound": "Folded parallelogram", "direct": "Direct two-blade guide"}


class GuideSearch(Record):
    selection: Selection
    composition: dict
    brief: BeamBrief
    family: Literal["compound", "direct"] = "compound"
    objective: Literal["force", "stress", "drift", "travel"] = "force"
    locked: list[str] = Field(default_factory=list, max_length=4)
    seed: int = Field(default=17, ge=0, le=2147483647)
    budget: int = Field(default=8, ge=2, le=24)
    paired: bool = False
    min_web: float = Field(ge=0.05, le=2)
    process: Literal["wire_edm", "laser", "fdm"]


def build(selection, family):
    layout = selection.spec.resolve()
    if layout is None or layout.kind != "guide":
        raise ValueError("Both guide families require four fixed points and 1:1 motion.")
    comp = selection.build()
    if family == "compound":
        return comp
    # Keep the platform unchanged. Join its input edge to a 4 mm crossbar
    # and run two blades from the mounts to the ends of that bar.
    theta = radians(layout.rotation_deg)
    dx, dy = cos(theta), sin(theta)
    drive = layout.points.input
    x, y = drive.x - 2 * dx, drive.y - 2 * dy
    length = (layout.points.a.x - x) * dx + (layout.points.a.y - y) * dy
    if abs(length) < 8:
        raise ValueError("Direct blades need at least 8 mm from mounts to crossbar centre.")
    modules = {m.instance_id: m for m in comp.modules}
    bar = replace(modules["stage1"], x_mm=x, y_mm=y, extra_snap_points=())
    platform = replace(modules["in_stage2"], extra_snap_points=())
    blades = tuple(
        replace(
            modules[key],
            rotation_deg=layout.rotation_deg + (180 if length > 0 else 0),
            parameters={**modules[key].parameters, "length_mm": abs(length)},
        )
        for key in ("bA", "bB")
    )
    return replace(comp, modules=(*blades, bar, platform), groups=(), label=FAMILIES["direct"])


def widths(comp):
    return {
        m.instance_id: m.parameters["thickness_mm"]
        for m in comp.modules
        if m.module_id == "fixed_guided_blade"
    }


def resized(comp, sizes):
    return replace(
        comp,
        modules=tuple(
            replace(m, parameters={**m.parameters, "thickness_mm": sizes[m.instance_id]})
            if m.instance_id in sizes
            else m
            for m in comp.modules
        ),
    )


def _samples(req, family, original, current, floor):
    # A lock binds to the same named blade. A missing blade excludes a family.
    missing = set(req.locked) - original.keys()
    if missing:
        raise ValueError("Missing locked blades: " + ", ".join(sorted(missing)))
    locked = {key: current[key] for key in req.locked}
    if any(v < floor or v > 2 for v in locked.values()):
        raise ValueError(f"A locked blade is outside the {floor:g}–2 mm range.")
    pairs = [("bA", "bB"), ("in_cA", "in_cB")]
    if req.paired:
        for a, b in pairs:
            if a in locked and b in locked and locked[a] != locked[b]:
                raise ValueError(f"{a} and {b} have different locked widths.")
            if a in locked or b in locked:
                locked[a] = locked[b] = locked.get(a, locked.get(b))
    rng = Random(f"{req.seed}:{family}")
    seen = set()
    for i in range(req.budget):
        if i == 0:
            sizes = {k: current.get(k, v) for k, v in original.items()}
        else:
            outer, inner = (
                (floor, floor)
                if i == 1
                else (round(rng.uniform(floor, 2), 4), round(rng.uniform(floor, 2), 4))
            )
            sizes = {k: inner if k.startswith("in_") else outer for k in original}
        if req.paired:
            for a, b in pairs:
                if a in sizes:
                    sizes[b] = sizes[a]
        sizes.update(locked)
        key = tuple(sizes.values())
        if key not in seen and all(floor <= v <= 2 for v in key):
            seen.add(key)
            yield sizes


def _check(req, comp):
    spec = req.selection.spec
    metrics = req.brief.compare(comp)
    metrics["error"] = abs(metrics["travel_mm"] * metrics["output_sign"] - req.brief.stroke)
    metrics["minimum"] = min(widths(comp).values())
    if metrics["minimum"] < max(_PROCESS_FLOOR_MM[req.process], req.min_web):
        metrics["failed"].append("blade width")
    gate = gate_manufacturability(
        comp, process=req.process, make_overlay=False, budget_wh=(spec.width, spec.height)
    )
    metrics["failed"].extend(sorted({f.check_id for f in gate.failures}))
    return metrics


def search(req):
    spec = req.selection.spec
    if spec.process != req.process:
        raise ValueError("Process changed. Start from a matching Point design.")
    if spec.holes:
        raise ValueError("Fixed frame holes are not yet supported in guide comparison.")
    if req.brief.ratio != 1 or req.brief.stroke != spec.stroke:
        raise ValueError("Use the original stroke and a 1:1 target.")
    reference = build(req.selection, req.family)
    comp = composition_from_dict(req.composition)
    current = widths(comp)
    if replace(comp, label=reference.label) != resized(reference, current):
        raise ValueError("Geometry no longer matches the guide recipe. Use Tune flexures instead.")
    if set(req.locked) - current.keys():
        raise ValueError("A locked blade is missing from this design.")
    floor = max(_PROCESS_FLOOR_MM[req.process], req.min_web)
    objective = "error" if req.objective == "travel" else req.objective
    results, exclusions = [], []
    for family, name in FAMILIES.items():
        trials = []
        unresolved = []
        try:
            base = build(req.selection, family)
            for sizes in _samples(req, family, widths(base), current, floor):
                candidate = resized(base, sizes)
                try:
                    metrics = _check(req, candidate)
                except (ValueError, RuntimeError, ArithmeticError, GEOSException) as exc:
                    unresolved.append(str(exc))
                    continue
                rank = (len(metrics["failed"]), metrics[objective], metrics["error"])
                trials.append((rank, candidate, metrics))
            if not trials:
                raise ValueError(
                    "Unresolved: " + (unresolved[0] if unresolved else "No admissible widths.")
                )
            _, best, metrics = min(trials, key=lambda t: t[0])
            results.append(
                {
                    "family": family,
                    "name": name,
                    "metrics": metrics,
                    "widths": widths(best),
                    "paths": [_path(m.polygon) for m in render_members(best).members],
                    "composition": composition_to_dict(best),
                    "evaluated": len(trials),
                    "unresolved": len(unresolved),
                }
            )
        except ValueError as exc:
            exclusions.append({"name": name, "reason": str(exc)})
    results.sort(key=lambda r: (len(r["metrics"]["failed"]), r["metrics"][objective]))
    return {
        "results": results,
        "excluded": exclusions,
        "baseline": _check(req, comp),
        "settings": {
            "paired": req.paired,
            "seed": req.seed,
            "budget": req.budget,
            "objective": req.objective,
            "min_web": floor,
            "locked": req.locked,
            "process": req.process,
            "depth": req.selection.depth,
        },
        "matched": sum(not r["metrics"]["failed"] for r in results),
    }
