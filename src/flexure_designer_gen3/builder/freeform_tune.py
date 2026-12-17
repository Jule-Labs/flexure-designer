"""Bounded flexure sizing around the user's current Freeform geometry."""

from __future__ import annotations

from dataclasses import replace
from math import isclose, isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely import box
from shapely.errors import GEOSException

from .beam_brief import BeamBrief
from .composition import composition_from_dict, composition_to_dict
from .interface_points import Keepout
from .stage_layout import Pattern, StageSpec, build
from .stage_optimize import StockVariant
from .stage_primitives import to_composition
from .stage_profile_beam import profiled_beam
from .stage_search import _evaluate, _motion_gap, contraction, limits
from .stage_stock import slotted

_PARAMETERS = {
    "fixed_guided_blade": ("thickness_mm", 0.5, 0.05, 5.0),
    "notch_hinge": ("notch_thickness_mm", 0.4, 0.1, 2.0),
}
_REJECTED = (ValueError, ArithmeticError, RuntimeError, TimeoutError, GEOSException)


class StageLink(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    spec: StageSpec
    id: str = Field(pattern=r"^[a-f0-9]{20}$")
    stock: bool = False
    variant: StockVariant | None = None
    kerf: float = Field(0.25, gt=0, le=5)


class TuneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    composition: dict
    source: StageLink | None = None
    brief: BeamBrief | None = None
    keepouts: list[Keepout] = Field(default_factory=list, max_length=32)
    locked: list[str] = Field(default_factory=list, max_length=500)
    objective: Literal["travel", "force", "stress", "drift", "rotation"] = "travel"
    range_pct: float = Field(25, ge=1, le=60)
    stroke: float = Field(ge=0.001, le=2)
    ratio: float = Field(ge=0.05, le=100)
    min_web: float = Field(ge=0.05, le=2)


def _edited(comp, values):
    return replace(
        comp,
        modules=tuple(
            replace(
                m, parameters={**m.parameters, _PARAMETERS[m.module_id][0]: values[m.instance_id]}
            )
            if m.instance_id in values
            else m
            for m in comp.modules
        ),
    )


def _gauges(comp):
    return {
        m.instance_id: float(m.parameters.get(key, default))
        for m in comp.modules
        if m.module_id in _PARAMETERS
        for key, default, _, _ in [_PARAMETERS[m.module_id]]
    }


def _validate_link(comp, reference):
    # Groups, display names and tree order are cosmetic. Everything else,
    # including attachment points, depth and material, belongs to the solver.
    def modules(c):
        return {m.instance_id: replace(m, label=None) for m in c.modules}

    baseline = _gauges(reference)
    if (
        comp.envelope != reference.envelope
        or comp.anchors != reference.anchors
        or comp.connections
        or comp.mounting_holes
        or comp.snap_tolerance_mm != reference.snap_tolerance_mm
        or any(
            m.module_id in _PARAMETERS and _PARAMETERS[m.module_id][0] not in m.parameters
            for m in comp.modules
        )
        or set(baseline) != set(_gauges(comp))
        or modules(_edited(comp, baseline)) != modules(reference)
    ):
        raise ValueError(
            "This stage has edits beyond blade thickness. Undo those edits or use the "
            "Freeform model with one input and one output. No edits were discarded."
        )


def _path_key(a, b):
    return tuple(sorted((round(x, 6), round(y, 6)) for x, y in (a, b)))


def web_groups(s, layout):
    """Return primitive IDs per physical web and per independent sizing variable."""
    ids_by_web = []
    grouped = {}
    for i, (a, b, _, _, neck) in enumerate(layout.web_profiles or layout.web_paths(s.depth), 1):
        ids = [f"stage_web_{i}_{end}" for end in "ab"] if neck else [f"stage_web_{i}"]
        ids_by_web.append(ids)
        key = _path_key(a, b)
        if layout.actuators:
            mirror = _path_key(*[(s.size[0] - x, y) for x, y in (a, b)])
            key = min(key, mirror)
        grouped.setdefault(key, []).extend(ids)
    return ids_by_web, list(grouped.values())


class LinkedStage:
    """Map editable blade IDs back to physical webs in the generated stage."""

    def __init__(self, source: StageLink, pattern: Pattern, comp):
        self.spec = s = source.spec
        self.pattern = pattern
        self.profile = (source.variant or StockVariant()).profile if source.stock else None
        raw = build(s, pattern)
        self.paths = list(raw.web_paths(s.depth))
        original = slotted(s, raw, self.profile) if self.profile else raw
        _validate_link(comp, to_composition(s, pattern, original))
        self.profiles = original.web_profiles
        self.web_ids, self.groups = web_groups(s, original)
        values = _gauges(comp)
        for group in self.groups:
            if any(not isclose(values[k], values[group[0]], abs_tol=1e-8) for k in group):
                raise ValueError(
                    "Linked necks and mirrored piezo blades need equal thickness. "
                    "Match these parts before tuning: " + ", ".join(group)
                )

    def sized(self, values):
        offsets = []
        for ids, (_, _, raw, _, _) in zip(self.web_ids, self.paths, strict=True):
            thickness = values[ids[0]]
            if not self.spec.min_web - 1e-9 <= thickness <= 1.4 + 1e-9:
                raise ValueError(f"{ids[0]} must be between {self.spec.min_web:g} and 1.4 mm.")
            if self.profile and thickness < self.profile.waist_floor - 1e-9:
                raise ValueError(
                    f"{ids[0]} is below the plate's {self.profile.waist_floor:g} mm waist floor."
                )
            # Leave unchanged plate-only widening to slotted(). Its clearance
            # tests apply to the stock outline, not the underlying open frame.
            if (
                self.profile
                and raw < self.profile.waist_floor
                and isclose(thickness, self.profile.waist_floor, abs_tol=1e-10)
            ):
                thickness = raw
            offsets.append(thickness - raw)
        pattern = replace(self.pattern, web_offsets=tuple(offsets))
        layout = build(self.spec, pattern)
        if self.profile:
            layout = slotted(self.spec, layout, self.profile)
            for old, new in zip(self.profiles, layout.web_profiles, strict=True):
                if old[4] != new[4] or (old[4] and old[3] != new[3]):
                    raise ValueError(
                        "This thickness would change a fixed center link or neck length."
                    )
        return pattern, layout

    def evaluate(self, values, final):
        s = self.spec
        _, layout = self.sized(values)
        if self.profile:
            layout = profiled_beam(layout, s.depth)
        r = _evaluate(s, layout, nonlinear=final and not self.profile)
        if r["travel_mm"] <= 0 or _motion_gap(layout, r["displacement"]) <= 1e-5:
            raise ValueError("The stage reverses direction or its bodies collide at this stroke.")
        usage = limits(s, r)
        if s.drive == "piezo":
            forces = [t["force"] for t in r.get("stacks", [r])]
            if s.preload + min(forces) <= 0:
                usage["stack contact"] = 2
            if final and not self.profile:
                _, issues = contraction(s, layout)
                usage.update(dict.fromkeys(issues, 2))
            elif s.preload - max(forces) <= 0:
                usage["stack contact"] = 2
        return _reading(r, usage)


def _reading(r, usage):
    fields = (
        "travel_mm",
        "ratio",
        "force",
        "stress",
        "input_side_um",
        "drift",
        "tilt",
        "rotation",
        "bow",
        "cross",
        "z",
        "spread",
        "seat_skew",
        "output_sign",
    )
    values = {k: float(r[k]) for k in fields if r.get(k) is not None}
    if r.get("stacks"):
        values["stack_side"] = max(abs(t["face_side_um"]) for t in r["stacks"])
    if not all(map(isfinite, (*values.values(), *usage.values()))):
        raise ValueError("The solver could not measure this mechanism reliably.")
    values["failed"] = [k for k, v in usage.items() if v > 1]
    return values, max((v - 1 for v in usage.values() if v > 1), default=0)


class NativeSeed:
    def __init__(self, comp, req):
        from .freeform_seed import overlap_guard

        if req.objective == "rotation":
            raise ValueError("Rail rotational stiffness requires the linked stage model.")
        zones = tuple(box(k.x, k.y, k.x + k.width, k.y + k.height) for k in req.keepouts)
        self.guard = overlap_guard(comp, zones)
        self.comp = comp
        self.req = req
        self.groups = [[key] for key in _gauges(comp)]

    def evaluate(self, values, final):
        from .freeform_seed import evaluate

        candidate = _edited(self.comp, values)
        self.guard(candidate)
        r = evaluate(candidate, self.req.stroke)
        inp = next(a for a in candidate.anchors if a.role == "input")
        out = next(a for a in candidate.anchors if a.role == "output")
        usage = {}
        if self.req.brief:
            usage = self.req.brief.usage(candidate, r)
        elif inp.force_n > 0:
            usage["force"] = abs(r["force"]) / inp.force_n
        if not self.req.brief and out.parasitic_budget_mm > 0:
            usage["drift"] = r["drift"] * r["travel_mm"] / (100 * out.parasitic_budget_mm)
        return _reading(r, usage)


def prepare(req, pattern):
    if req.brief and (req.source or (req.stroke, req.ratio) != (req.brief.stroke, req.brief.ratio)):
        raise ValueError("Use the attached Freeform stroke and ratio or revise the brief first.")
    if req.source and req.keepouts:
        raise ValueError("Set the keep-outs for a linked stage in Moving stage.")
    data = req.composition
    if not 1 <= len(data.get("modules", ())) <= 500:
        raise ValueError("Choose a design with 1 to 500 parts.")
    comp = composition_from_dict(data)
    ids = {m.instance_id for m in comp.modules}
    if len(ids) != len(comp.modules) or not set(req.locked) <= ids:
        raise ValueError("Check part IDs and refresh the lock selection.")
    values = _gauges(comp)
    if not values:
        raise ValueError("Add a blade or notch hinge to tune.")
    for m in comp.modules:
        if m.module_id in _PARAMETERS:
            _, _, low, high = _PARAMETERS[m.module_id]
            if not max(low, req.min_web) - 1e-9 <= values[m.instance_id] <= high:
                raise ValueError(
                    f"Check {m.instance_id} against the minimum thickness and part limits."
                )
    if req.source:
        s = req.source.spec
        if (req.stroke, req.ratio, req.min_web) != (s.stroke, s.ratio, s.min_web):
            raise ValueError("Use the original stroke, ratio and minimum web for linked tuning.")
        model = LinkedStage(req.source, pattern, comp)
    else:
        model = NativeSeed(comp, req)
    return comp, model, values


def _cost(req, r):
    if req.objective == "travel":
        return abs(r["travel_mm"] * req.ratio / req.stroke - 1)
    if req.objective == "rotation":
        return -r["rotation"]
    return abs(r[req.objective])


def _guided_rank(req, plate, linear, r, miss):
    """Estimate *changes* from the measured baseline. Never report these as results."""
    predicted = r.copy()
    for k in ("travel_mm", "force", "drift", "stress", "rotation", "cross", "ratio"):
        if k in plate and abs(linear[k]) > 1e-10:
            predicted[k] *= plate[k] / linear[k]
    # Preserve the measured cross-axis margin, often smaller in the plate.
    cross = predicted["cross"]
    margin = max(0, req.source.spec.min_cross / cross - 1) if cross > 0 else 1
    return (margin > 0, margin, _cost(req, predicted), miss)


def tune(req: TuneRequest, pattern=None, *, plate_solve=None):
    comp, model, base = prepare(req, pattern)
    linked = isinstance(model, LinkedStage)
    nonlinear = linked and not model.profile
    groups = [g for g in model.groups if set(g).isdisjoint(req.locked)]
    lo = {}
    hi = {}
    for m in comp.modules:
        k = m.instance_id
        if k not in base:
            continue
        _, _, lower, upper = _PARAMETERS[m.module_id]
        if linked:
            upper = 1.4
            if model.profile:
                lower = max(lower, model.profile.waist_floor)
        lo[k] = max(req.min_web, lower, base[k] * (1 - req.range_pct / 100))
        hi[k] = min(upper, base[k] * (1 + req.range_pct / 100))
    before, initial_miss = model.evaluate(base, True)
    verification = None
    if plate_solve:
        if not linked or (req.objective == "stress" and not model.profile):
            raise ValueError("Choose a supported plate objective for this linked stage.")
        verification = plate_solve(req, pattern)
        if not verification["converged"]:
            raise ValueError(
                "The baseline meshes disagree. Plate-guided tuning requires a converged baseline."
            )
        measured = verification["plate"]
        linear = model.evaluate(base, False)[0] if nonlinear else before
    first_cost = _cost(req, before)
    start_direction = before.get("output_sign")
    notes = []
    if linked:
        label = (
            "Moving stage · nonlinear beam"
            if nonlinear
            else "Slotted stage · linear profiled beams"
        )
        notes.append(
            "Uses the original rail and actuators. Check the plate before accepting a beam result."
        )
        if model.profile:
            notes.append(
                "Necks tune together. Beams approximate tapers and omit retained stock and fillets."
            )
        if any(len(g) > 1 and not set(g).isdisjoint(req.locked) for g in model.groups):
            notes.append("The locks also protect matching necks and mirrored piezo blades.")
    else:
        label = "Freeform · linear beam"
        notes.append(
            "One imposed stroke and one output point. Verify finite travel and contact separately."
        )
        if req.brief:
            notes.append("Uses the project brief. Review process and clearance separately.")
        if not req.brief and req.objective != "travel":
            notes.append("Allowed travel error is 10% or the starting error, whichever is larger.")
    # Search within the original box. Prefer satisfying limits to improving a
    # secondary objective, and keep a few distinct candidates for nonlinear replay.
    pool = []
    seen = set()

    def attempt(values):
        key = tuple(values.values())
        if key in seen or len(seen) >= 64:
            return
        seen.add(key)
        try:
            r, miss = model.evaluate(values, False)
            if r.get("output_sign") != start_direction:
                return
            cost = _cost(req, r)
            if not linked and not req.brief and req.objective != "travel":
                error = abs(r["travel_mm"] * req.ratio / req.stroke - 1)
                tolerance = max(0.1, abs(before["travel_mm"] * req.ratio / req.stroke - 1))
                if error > tolerance + 1e-8:
                    return
            if plate_solve:
                rank = _guided_rank(req, measured, linear, r, miss)
            else:
                rank = (bool(r["failed"]), miss, cost, sum(abs(values[k] - base[k]) for k in base))
            pool.append((rank, values, r))
        except _REJECTED:
            return

    def change(seed, selected, step):
        values = seed.copy()
        for group in selected:
            for k in group:
                value = seed[k] + step * base[k] * req.range_pct / 100
                # Stay within both user bounds even for sub-micron ranges.
                values[k] = min(hi[k], max(lo[k], round(value, 5)))
        attempt(values)

    if groups:
        for step in (-1, 1, -0.5, 0.5):
            change(base, groups, step)
        for group in groups:
            for step in (-1, 1):
                change(base, [group], step)
        for size in (0.5, 0.25, 0.125):
            if not pool or len(seen) >= 64:
                break
            seed = min(pool, key=lambda t: t[0])[1]
            for group in groups:
                for step in (-size, size):
                    change(seed, [group], step)

    best = None
    tested = 0
    plate_trials = 0
    for rank, values, r in sorted(pool, key=lambda t: t[0]):
        if values == base:
            continue
        if nonlinear:
            if tested >= 5:
                break
            tested += 1
            try:
                r, miss = model.evaluate(values, True)
            except _REJECTED:
                continue
        else:
            miss = rank[1]
        if plate_solve:
            # A plane-stress plate cannot verify out-of-plane stiffness.
            if "z" in r["failed"]:
                continue
            if nonlinear and r["failed"]:
                continue
            if plate_trials >= 2:
                break
            plate_trials += 1
            adjusted = req.model_copy(
                update={"composition": composition_to_dict(_edited(comp, values))}
            )
            try:
                trial = plate_solve(adjusted, pattern)
            except _REJECTED:
                continue
            plate = trial["plate"]
            if (
                trial["converged"]
                and not plate["failed"]
                and plate["drawing"]["eligible"]
                and _cost(req, plate)
                < _cost(req, measured) - max(1e-9, abs(_cost(req, measured)) * 1e-5)
            ):
                verification = dict(trial, baseline=measured, improved=True)
                best = rank, values, r
                break
            continue
        cost = _cost(req, r)
        if not set(r["failed"]).issubset(before["failed"]) or miss > initial_miss + 1e-8:
            continue
        if cost >= first_cost - max(1e-9, abs(first_cost) * 1e-5):
            continue
        score = (len(r["failed"]), miss, cost, rank[-1])
        if best is None or score < best[0]:
            best = score, values, r
    changes = []
    after = None
    if plate_solve:
        notes.insert(
            0,
            f"Plate-guided search checked {plate_trials + 1} plate geometries. "
            "Plate results include the frame. Beam estimates are shown separately.",
        )
    if best:
        _, values, after = best
        changes = [
            {"id": k, "before": v, "after": values[k]}
            for k, v in base.items()
            if not isclose(v, values[k], abs_tol=1e-10)
        ]
    elif plate_solve and groups:
        notes.append("No verified plate improved the objective. The baseline is unchanged.")
    elif not groups:
        notes.append("All available flexures are locked. Unlock a flexure to try changes.")
    else:
        notes.append("No gain found without new failures or a larger worst limit violation.")
    return {
        "model": label,
        **({"verification": verification} if verification else {}),
        "notes": notes,
        "tried": len(seen),
        "evaluated": len(pool),
        "before": before,
        "after": after,
        "changes": changes,
    }
