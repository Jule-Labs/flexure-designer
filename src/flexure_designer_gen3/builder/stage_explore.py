"""Share a bounded plate search between layouts before refining their contours."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from itertools import zip_longest

from shapely import from_wkb

from flexure_designer_gen3.builder.stage_competition import _MAX_REFINED, layout_label, rivals
from flexure_designer_gen3.builder.stage_crank import geometry as crank_geometry
from flexure_designer_gen3.builder.stage_evolution import topology
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec
from flexure_designer_gen3.builder.stage_optimize import (
    _REJECTED,
    Objective,
    StockVariant,
    _geometry,
    _neighbors,
    _objective,
    _passing,
    _rank,
    _seeds,
    _solve,
    _Trial,
)
from flexure_designer_gen3.builder.stage_search import families, identifier
from flexure_designer_gen3.builder.stage_stock import StockProfile


def _dimensions(s, p):
    """Size guide span, lever geometry and their webs in coupled steps."""
    locked_seats = s.interfaces and s.interfaces.contacts and s.interfaces.mode == "fixed"
    turn = s.orientation == "explore" and not locked_seats
    for guide_step, arm_step in ((-1, 1), (1, -1), (-1, -1), (1, 1)):
        length = p.guide_length * (1 + 0.07 * guide_step)
        web = max(s.min_web, min(1.4, p.guide_web * (1 + 0.04 * guide_step)))
        changes = {"guide_length": length, "guide_web": web}
        if p.family == "crank":
            angle = max(45, min(75, p.stack_angle + 2 * arm_step)) if turn else p.stack_angle
            *_, qx, _ = crank_geometry(s, angle, p.reach, p.split, p.inset)
            arm = max(6, min(p.output_arm * (1 + 0.045 * arm_step), s.size[0] / 2 - qx - 1.9))
            changes.update(
                output_arm=arm,
                guide_length=min(length, qx + arm - 12.1),
                output_web=max(s.min_web, p.output_web * (1 + 0.06 * guide_step)),
            )
            if turn:
                changes["stack_angle"] = angle
        elif p.family in ("single", "mirror", "cascade", "transverse"):
            changes["reach"] = p.reach * (1 + 0.04 * arm_step)
            if turn and p.family != "transverse":
                changes["input_angle"] = max(-12, min(12, p.input_angle + 2 * arm_step))
        elif p.family == "inclined" and turn:
            changes["stack_angle"] = max(
                25 if p.coupler else 0, min(75, p.stack_angle + 2 * arm_step)
            )
        yield replace(p, **{key: round(value, 6) for key, value in changes.items()})


def explore_rivals(spec: StageSpec, source: Pattern, shortlist) -> dict[str, Pattern]:
    """Rebuild all search recipes from the source and its generated shortlist."""
    bases = rivals(spec, source, shortlist)
    result = bases.copy()
    for pattern in (source, *bases.values()):
        for variant in _dimensions(spec, pattern):
            result.setdefault(identifier(spec, variant), variant)
    return result


def _allowed(spec, p, permitted):
    if p.family not in permitted or (spec.family == "double" and p.banks != 2):
        return False
    if (spec.guidance == "straight" and p.nested) or (spec.guidance == "nested" and not p.nested):
        return False
    if p.family == "crank":
        return spec.crank_direction in ("auto", "outward" if p.outward else "inward")
    if p.family == "inclined":
        return spec.pair_seats in ("auto", "guided" if p.coupler else "direct")
    return True


@dataclass
class _LayoutSearch:
    pattern: Pattern
    patterns: list[tuple[str, Pattern]]
    tried: int = 0
    screened: list[_Trial] = field(default_factory=list)
    refined: list[dict] = field(default_factory=list)
    reason: str = ""
    status: str = "Unavailable"

    @property
    def label(self):
        return layout_label(self.pattern)


def _groups(spec, source, alternatives):
    groups = {topology(source): _LayoutSearch(source, [("", source)])}
    permitted = families(spec)
    for key, pattern in alternatives.items():
        tag = topology(pattern)
        group = groups.setdefault(tag, _LayoutSearch(pattern, []))
        if pattern != source:
            group.patterns.append((key, pattern))
        if not _allowed(spec, pattern, permitted):
            group.status = "Excluded by settings"
            group.reason = "This layout conflicts with the selected guide or drive settings."
    return groups


def _reasons(check):
    return ", ".join(str(reason) for reason in (*check["failed"], *check.get("unresolved", ())))


def _verdict(option):
    if _passing(option):
        return "Passed", ""
    if option["error"]:
        return "Unavailable", option["error"]
    if not option["eligible"]:
        return "Drawing flagged", "; ".join(option["kerf_errors"] + option["kerf_warnings"])
    check = option["check"]
    if not check or not check["converged"]:
        return "Inconclusive", "The plate meshes did not agree."
    status = "Outside limits" if check["failed"] else "Inconclusive"
    return status, _reasons(check) or "Some required checks are unavailable."


def _measures(spec, trial):
    plate = trial.check["plate"]
    return (
        abs(plate["force"]),
        -plate["rotation"],
        plate["spread"],
        abs(plate["ratio"] / spec.ratio - 1),
    )


def _tradeoff(spec, lead, others):
    """Select a materially different feasible result on the screened tradeoff front."""
    targets = [(trial, _measures(spec, trial)) for trial in others if not _reasons(trial.check)]
    if _reasons(lead.check):
        return targets[0][0] if targets else None
    before = _measures(spec, lead)
    front = [before, *(point for _, point in targets)]
    choices = []
    for trial, values in targets:
        improvement = max(
            (a - b) / max(abs(a), floor)
            for a, b, floor in zip(before, values, (0.1, 1, 0.1, 0.06), strict=True)
        )
        if improvement >= 0.05 and not any(
            all(a <= b for a, b in zip(other, values, strict=True)) and other != values
            for other in front
        ):
            choices.append((improvement, trial))
    return max(choices, key=lambda pair: pair[0], default=(0, None))[1]


def _sizing(group, spec, parent, seeds, objective):
    preferred = parent.variant.profile
    adjustments = [
        v.profile
        for v in _neighbors(spec, parent.pattern, parent.variant, objective)
        if not v.angle_delta
    ]
    patterns = group.patterns[1:]
    if parent.pattern.family == "crank":
        # A ratio above the target calls for a longer output arm. Try the
        # associated guide and web sizes before the opposite correction.
        sign = 1 if parent.check["plate"]["ratio"] > spec.ratio else -1
        patterns = sorted(patterns, key=lambda pair: -sign * pair[1].output_arm)
    for i, (key, p) in enumerate(patterns):
        yield p, StockVariant(layout=key, profile=adjustments[i % len(adjustments)])
        # Compare the geometry change using the starting contour and keep
        # sampling contour stiffness on the original dimensions as well.
        if i < 2:
            base_key, base = group.patterns[0]
            yield base, StockVariant(layout=base_key, profile=seeds[3 + i])
        else:
            yield p, StockVariant(layout=key, profile=preferred)
    key, p = group.patterns[0]
    for profile in (*seeds, *adjustments):
        yield p, StockVariant(layout=key, profile=profile)


def explore(
    spec: StageSpec,
    source: Pattern,
    kerf: float,
    objective: Objective,
    alternatives: Mapping[str, Pattern],
    *,
    solve=_solve,
):
    """Stream a deterministic multi-layout search at the comparison's solve budget."""
    groups = _groups(spec, source, alternatives)
    original = groups[topology(source)]
    seeds = [variant.profile for variant in _seeds(kerf)]
    n_rivals = len(groups) - 1
    # Local optimization checks one standard, five seeds, four neighbors
    # and two finalists. Layout comparison adds three screens per rival.
    budget = {
        "screening": len(seeds) + 4 + 3 * n_rivals,
        "refined": 3 + min(n_rivals, _MAX_REFINED),
    }
    solves = dict.fromkeys(budget, 0)
    attempt_limit = 2 * budget["screening"]
    total = attempt_limit + budget["refined"]
    options = []
    attempts = []
    seen = set()
    recipes = set()

    def rank(trial):
        return _rank(spec, trial.check, objective)

    def progress(message):
        return {"progress": message, "done": len(attempts), "total": total}

    def record(group, variant, phase, status, reason):
        group.status, group.reason = status, reason
        attempts.append(
            {
                "layout": group.label,
                "variant": variant.model_dump(),
                "phase": phase,
                "status": status,
                "reason": reason,
            }
        )

    def evaluate(group, p, variant, phase):
        screening = phase == "screening"
        try:
            trial, shape = _geometry(spec, p, variant, kerf)
        except _REJECTED as exc:
            record(group, variant, phase, "Unavailable", str(exc))
            return _Trial(variant, p, None, None, False, [], []), str(exc)
        shape = from_wkb(shape).normalize().wkb
        if screening and shape in seen:
            record(group, variant, phase, "Duplicate plate", "This contour was already tried.")
            return trial, None
        seen.add(shape)
        if screening and not trial.eligible:
            reason = "; ".join(trial.kerf_errors + trial.kerf_warnings)
            record(group, variant, phase, "Drawing flagged", reason)
            return trial, None
        solves[phase] += 1
        try:
            trial.check = solve(spec, trial.pattern, variant.profile, screening)
        except _REJECTED as exc:
            record(group, variant, phase, "Unavailable", str(exc))
            return trial, str(exc)
        if screening:
            reason = _reasons(trial.check)
            record(group, variant, phase, "Outside limits" if reason else "Screened", reason)
            group.screened.append(trial)
        return trial, None

    yield progress("Checking the standard slotted plate")
    original.tried += 1
    standard, error = evaluate(original, source, StockVariant(), "refined")
    option = standard.option("Standard", error)
    options.append(option)
    original.refined.append(option)
    if standard.check:
        record(original, standard.variant, "refined", *_verdict(option))

    active = [g for g in groups.values() if g.status != "Excluded by settings"]

    def screen(group, p, variant):
        if variant in recipes or solves["screening"] >= budget["screening"]:
            return
        if len(attempts) >= attempt_limit + 1:
            return
        yield progress("Screening " + group.label)
        recipes.add(variant)
        group.tried += 1
        evaluate(group, p, variant, "screening")

    def rank_groups(group):
        return rank(min(group.screened, key=rank))

    # A short, thick centre can make a good low-force topology look expensive.
    # Compare one common compliant profile across the unmodified layouts before
    # changing spans. Keep the intermediate contour for the stiffness objectives.
    common = seeds[2]
    if objective == "force":
        common = seeds[0].model_copy(update={"neck_fraction": 0.28, "center_width": 1.6})
    for profiles in ((seeds[0], StockProfile()), (common, common)):
        for group in active:
            key, p = group.patterns[0]
            profile = profiles[0] if group is original else profiles[1]
            yield from screen(group, p, StockVariant(layout=key, profile=profile))

    for group in active:
        if not group.screened and len(group.patterns) > 1:
            key, p = group.patterns[1]
            yield from screen(group, p, StockVariant(layout=key, profile=StockProfile()))

    ranked_groups = sorted((g for g in active if g.screened), key=rank_groups)
    if ranked_groups:
        leaders = [min(group.screened, key=rank) for group in ranked_groups]
        alternative = _tradeoff(spec, leaders[0], leaders[1:])
        tags = dict.fromkeys(
            (
                topology(leaders[0].pattern),
                topology(alternative.pattern) if alternative else topology(leaders[0].pattern),
                topology(source),
                *(topology(t.pattern) for t in leaders),
            )
        )
        promising = [groups[tag] for tag in tags if groups[tag].screened][:3]
    else:
        promising = []

    # A rejected contour can leave a layout with no measured baseline. Give
    # those layouts alternate profiles after the measured leaders have sized.
    queues = [_sizing(g, spec, min(g.screened, key=rank), seeds, objective) for g in promising]
    for row in zip_longest(*queues):
        for group, recipe in zip(promising, row, strict=True):
            if recipe:
                yield from screen(group, *recipe)
    for profile in seeds:
        for group in active:
            key, p = group.patterns[0]
            yield from screen(group, p, StockVariant(layout=key, profile=profile))

    ranked = sorted((trial for group in active for trial in group.screened), key=rank)
    final = []
    if ranked:
        # One source profile is reserved as a control. Spend the other slots
        # on the primary objective, a distinct tradeoff and new topologies.
        local = min(original.screened, key=rank, default=None)
        alternative = _tradeoff(spec, ranked[0], ranked[1:])
        final = [t for t in (local, ranked[0], alternative) if t is not None]
        final = list({t.variant: t for t in final}.values())
        present = {topology(t.pattern) for t in final}
        for trial in ranked:
            tag = topology(trial.pattern)
            if tag not in present:
                final.append(trial)
                present.add(tag)
        final.extend(t for t in ranked if t not in final)

    for trial in final[: budget["refined"] - 1]:
        group = groups[topology(trial.pattern)]
        yield progress("Refining " + group.label)
        solves["refined"] += 1
        try:
            trial.check = solve(spec, trial.pattern, trial.variant.profile, False)
        except _REJECTED as exc:
            trial.check = None
            option = trial.option(group.label, str(exc))
        else:
            option = trial.option(group.label)
        record(group, trial.variant, "refined", *_verdict(option))
        group.refined.append(option)
        options.append(option)

    def best(indices):
        return min(
            (i for i in indices if _passing(options[i])),
            key=lambda i: _objective(options[i]["check"]["plate"], objective),
            default=None,
        )

    control = best(i for i, option in enumerate(options) if option in original.refined)
    if control is None and len(original.refined) > 1:
        control = options.index(original.refined[1])
    recommended = best(range(len(options)))
    reports = []
    for group in groups.values():
        status, reason = group.status, group.reason
        if group.refined:
            checked = next(
                (option for option in group.refined if _passing(option)), group.refined[-1]
            )
            status, reason = _verdict(checked)
        elif group.screened:
            status = "Screened only"
            reason = _reasons(min(group.screened, key=rank).check) or "Below the refinement cutoff."
        reports.append(
            {
                "label": group.label,
                "tried": group.tried,
                "screened": len(group.screened),
                "status": status,
                "reason": reason,
            }
        )

    notes = [
        "Screening starts across layouts. Guide and lever dimensions are sized with the contour "
        "on leading layouts. Recommendations require a clean drawing and passing refined checks."
    ]
    if recommended is None:
        notes.append("No checked option in the supported layouts met every active requirement.")
    yield {
        "result": {
            "scope": "explore",
            "control": control if control is not None else 0,
            "architectures": reports,
            "objective": objective,
            "tried": sum(r["tried"] for r in reports),
            "screened": sum(r["screened"] for r in reports),
            "budget": budget,
            "solves": solves,
            "trials": attempts,
            "options": options,
            "recommended": recommended,
            "notes": notes,
        }
    }
