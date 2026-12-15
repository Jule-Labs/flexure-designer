"""Bounded local search over the final slotted contours of a selected stage."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely.errors import GEOSException

from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_drawing import drawing_info
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import identifier, limits
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted, world_polygon

Objective = Literal["rotation", "force", "spread"]
_STACKS = {"crank", "inclined"}
_ARMS = {"single", "mirror", "cascade"}
_REJECTED = (ValueError, ArithmeticError, RuntimeError, TimeoutError, GEOSException)


class StockVariant(BaseModel):
    """A reproducible contour recipe relative to a server-owned source pattern."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    profile: StockProfile = StockProfile()
    layout: str = Field("", pattern=r"^([a-f0-9]{20})?$")
    angle_delta: float = Field(0, ge=-4, le=4)

    def apply(self, spec: StageSpec, source: Pattern) -> Pattern:
        if self.layout and identifier(spec, source) != self.layout:
            raise ValueError("This layout does not match the generated stage.")
        if not self.angle_delta:
            return source
        if spec.orientation != "explore":
            raise ValueError("This stage has a fixed orientation.")
        if source.family in _STACKS:
            angle = source.stack_angle + self.angle_delta
            if 0 <= angle <= 75:
                return replace(source, stack_angle=angle)
        elif source.family in _ARMS:
            angle = source.input_angle + self.angle_delta
            if abs(angle) <= 12:
                return replace(source, input_angle=angle)
        raise ValueError("The stage cannot use this orientation.")


def angle_of(pattern):
    if pattern.family in _STACKS:
        return pattern.stack_angle
    if pattern.family in _ARMS:
        return pattern.input_angle
    return None


def _seeds(kerf):
    # Cover compliant, intermediate and stiff profiles before refining
    # the actual winner. The closing radius must accommodate the wire.
    for waist, neck, radius, gap, width in (
        (0.0, 0.26, 0.14, 0.90, 2.2),
        (0.0, 0.11, 0.18, 0.53, 3.9),
        (0.31, 0.17, 0.16, 0.70, 3.2),
        (0.40, 0.12, 0.18, 0.58, 3.7),
        (0.46, 0.10, 0.19, 0.56, 4.0),
    ):
        yield StockVariant(
            profile=StockProfile(
                waist_floor=waist,
                neck_fraction=neck,
                radius=max(radius, min(0.22, kerf * 0.55)),
                gap=gap,
                center_width=width,
            )
        )


def _neighbors(spec, source, parent, objective):
    profile = parent.profile

    # Perturb the best feasible contour. A thicker neck can cost preload
    # margin, so try a smaller change as well as a more aggressive one.
    def mutate(**changes):
        values = profile.model_dump() | {key: round(value, 4) for key, value in changes.items()}
        return StockVariant(profile=StockProfile(**values))

    if spec.orientation == "explore" and angle_of(source) is not None:
        for delta in (-2.0, 2.0):
            yield StockVariant(profile=profile, angle_delta=delta)
    else:
        yield mutate(gap=max(0.45, profile.gap - 0.1), radius=min(0.22, profile.radius + 0.02))
        yield mutate(
            gap=min(1.6, profile.gap + 0.14), center_width=max(1.5, profile.center_width - 0.6)
        )
    if objective == "force":
        yield mutate(neck_fraction=0.28, center_width=1.6, radius=0.14)
        yield mutate(neck_fraction=0.23, center_width=1.8, gap=1.15)
    else:
        floor = max(spec.min_web, profile.waist_floor)
        yield mutate(
            waist_floor=min(0.60, floor + 0.035),
            neck_fraction=max(0.09, profile.neck_fraction - 0.015),
        )
        yield mutate(
            waist_floor=max(0, floor - 0.035),
            neck_fraction=min(0.28, profile.neck_fraction + 0.025),
        )


def _objective(plate, objective):
    if objective == "rotation":
        return -plate["rotation"]
    return abs(plate[objective])


def _rank(spec, check, objective):
    plate = check["plate"]
    usage = limits(spec, plate)
    usage.update(check.get("usage", {}))
    usage["stress"] = plate["neck_stress"] / spec.max_stress
    if "reverse_compression" in plate:
        usage["preload"] = max(
            usage.get("preload", 0),
            max(abs(t["force"]) for t in plate.get("stacks", [plate])) / max(spec.preload, 1e-9),
        )
    # Infeasible designs only steer the search toward a smaller violation.
    return (
        bool(check["failed"] or check.get("unresolved")),
        max(1.0, *usage.values()),
        _objective(plate, objective),
        usage["ratio"],
    )


@dataclass
class _Trial:
    variant: StockVariant
    pattern: Pattern
    fraction: float | None
    min_web: float | None
    eligible: bool
    kerf_errors: list[str]
    kerf_warnings: list[str]
    check: dict | None = None

    def option(self, label, error=None):
        return {
            "label": label,
            "variant": self.variant.model_dump(),
            "fraction": self.fraction,
            "min_web": self.min_web,
            "eligible": self.eligible,
            "angle": angle_of(self.pattern),
            "check": self.check,
            "error": error,
            "kerf_errors": self.kerf_errors,
            "kerf_warnings": self.kerf_warnings,
        }


def _geometry(spec, source, variant, kerf):
    pattern = variant.apply(spec, source)
    layout = slotted(spec, build(spec, pattern), variant.profile)
    polygon = world_polygon(spec, layout.polygon)
    info = drawing_info(polygon, kerf)
    return _Trial(
        variant,
        pattern,
        polygon.area / (spec.width * spec.height),
        layout.web,
        info["eligible"] and not info["warnings"],
        info["errors"],
        info["warnings"],
    ), polygon.wkb


def _passing(option):
    check = option["check"]
    return (
        option["eligible"]
        and check
        and check["converged"]
        and not check["failed"]
        and not check.get("unresolved")
    )


def _finalists(ranked, objective):
    """Offer a real tradeoff instead of two near-identical plate geometries."""
    if len(ranked) < 3 or ranked[0].check["failed"]:
        return ranked[:2]
    lead = ranked[0]
    best = lead.check["plate"]
    for other in ranked[1:]:
        if other.check["failed"]:
            break
        plate = other.check["plate"]
        if objective == "force":
            different = plate["rotation"] >= 1.05 * best["rotation"]
        else:
            different = abs(plate["force"]) <= 0.8 * abs(best["force"])
        if different:
            return [lead, other]
    return ranked[:2]


def _solve(spec, pattern, profile, screen_only):
    return isolated_check(
        spec,
        pattern,
        stock=True,
        profile=profile,
        screen_only=screen_only,
        timeout=90 if screen_only else 240,
    )


def optimize(spec: StageSpec, source: Pattern, kerf: float, objective: Objective, *, solve=_solve):
    """Stream progress between individual process-isolated plate solves.

    Only fully re-meshed options can be recommended. The standard slotted
    plate competes on equal terms and remains available even if it fails.
    """
    tried = 0
    screened = []
    skipped = Counter()
    seen = set()
    options = []
    seeds = list(_seeds(kerf))
    total = 1 + len(seeds) + 4 + 2

    def progress(text, done):
        return {"progress": text, "done": done, "total": total}

    def evaluate(trial, quick=False):
        return solve(spec, trial.pattern, trial.variant.profile, quick)

    yield progress("Checking the standard slotted plate", 0)
    tried += 1
    try:
        standard, key = _geometry(spec, source, StockVariant(), kerf)
    except _REJECTED as exc:
        # A particular gap or root radius can make a connected mechanism
        # impossible to slot. Continue with the other profiles and layouts.
        standard = _Trial(StockVariant(), source, None, None, False, [], [])
        options.append(standard.option("Standard", str(exc)))
    else:
        seen.add(key)
        try:
            standard.check = evaluate(standard)
            options.append(standard.option("Standard"))
        except _REJECTED as exc:
            options.append(standard.option("Standard", str(exc)))

    for generation in range(2):
        if generation:
            parents = screened + ([standard] if standard.check and standard.eligible else [])
            parent = (
                min(parents, key=lambda t: _rank(spec, t.check, objective)) if parents else standard
            )
            seeds = _neighbors(spec, source, parent.variant, objective)
        for variant in seeds:
            yield progress(
                "Refining the leading profile" if generation else "Screening slotted contours",
                tried,
            )
            tried += 1
            try:
                trial, key = _geometry(spec, source, variant, kerf)
            except _REJECTED:
                skipped["geometry"] += 1
                continue
            if key in seen:
                skipped["duplicate shape"] += 1
                continue
            seen.add(key)
            if not trial.eligible:
                skipped["kerf or corner radius"] += 1
                continue
            try:
                trial.check = evaluate(trial, quick=True)
            except _REJECTED:
                skipped["screening solve"] += 1
                continue
            screened.append(trial)

    ranked = sorted(screened, key=lambda t: _rank(spec, t.check, objective))
    finalists = _finalists(ranked, objective)
    # When the screening leader fails refinement, spend the alternative
    # slot on the runner-up. Never return an unchecked single-mesh result.
    for index, trial in enumerate(finalists):
        if index and not any(_passing(o) for o in options[1:]):
            trial = ranked[1]
        yield progress(f"Checking finalist {index + 1} on refined meshes", tried + index)
        try:
            trial.check = evaluate(trial)
        except _REJECTED:
            skipped["refined solve"] += 1
            continue
        options.append(trial.option(f"Profile {len(options)}"))

    passed = [i for i, option in enumerate(options) if _passing(option)]
    recommended = min(
        passed, key=lambda i: _objective(options[i]["check"]["plate"], objective), default=None
    )
    notes = [
        "Local search on the selected architecture. Only converged plates that meet "
        "the checked limits without kerf warnings can be recommended."
    ]
    if len(options) == 3:
        notes.append(
            "The second finalist favors higher stiffness where available."
            if objective == "force"
            else "The second finalist favors a lower actuator force where available."
        )
    if skipped:
        notes.append("Skipped " + ", ".join(f"{n} ({why})" for why, n in skipped.items()) + ".")
    if recommended is None:
        notes.append("No checked plate met every active requirement.")
    elif recommended == 0:
        notes.append("No checked profile improved on the standard plate for this objective.")
    yield {
        "result": {
            "tried": tried,
            "screened": len(screened),
            "objective": objective,
            "recommended": recommended,
            "options": options,
            "notes": notes,
        }
    }
