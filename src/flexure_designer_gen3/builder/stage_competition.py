"""Compare distinct stage mechanisms on slotted plate meshes."""

from dataclasses import replace

from flexure_designer_gen3.builder.stage_crank import geometry
from flexure_designer_gen3.builder.stage_evolution import edits, topology
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec
from flexure_designer_gen3.builder.stage_optimize import (
    _REJECTED,
    Objective,
    StockVariant,
    _geometry,
    _objective,
    _passing,
    _rank,
    _solve,
    optimize,
)
from flexure_designer_gen3.builder.stage_search import families, identifier
from flexure_designer_gen3.builder.stage_stock import StockProfile

_MAX_RIVALS = 5
_MAX_REFINED = 3


def layout_label(p: Pattern):
    name = {
        "guide": "Parallel guide",
        "mirror": "Mirrored levers",
        "single": "Direct lever input",
        "cascade": "Four levers" if p.banks == 2 else "Two levers",
        "crank": "Outward cranks" if p.outward else "Inward cranks",
        "inclined": "Paired piezos",
        "transverse": "Transverse drive",
    }[p.family]
    if p.family in ("transverse", "inclined"):
        name += " · guided seats" if p.coupler else " · direct seats"
    if p.nested:
        return name + " · folded guides"
    if p.end_web:
        return name + " · end guides"
    return name + (" · two guide rows" if p.rows == 2 else " · one guide row")


def _proposals(s, source):
    if source.family == "crank":
        if s.guidance == "auto":
            # A return doubles the number of blades. Use the extra span up to
            # the output arm and size each web for its new free length.
            *_, qx, _ = geometry(s, source.stack_angle, source.reach, source.split, source.inset)
            length = min(qx + source.output_arm - 12, max(source.guide_length, 45.0))
            yield replace(
                source,
                nested=True,
                rows=2,
                guide_length=length,
                guide_web=max(source.guide_web, min(0.86, length * 0.02)),
            )
        if source.rows == 2:
            # Put more material into the remaining row and output links.
            yield replace(
                source,
                rows=1,
                guide_web=max(s.min_web, 0.88),
                hinge=max(s.min_web, 0.38),
                coupler=max(s.min_web, 0.39),
                output_web=0.9,
            )
        if s.crank_direction == "auto":
            yield replace(source, outward=not source.outward)


def rivals(s: StageSpec, source: Pattern, shortlist):
    """Server-owned recipes, keyed by their exact geometry and settings."""
    seen = {topology(source)}
    result = {}
    # Reserve spots for guide edits, but prefer dimensions already known
    # to assemble if that topology also reached the beam shortlist.
    candidates = {}
    for p in shortlist:
        candidates.setdefault(topology(p), p)
    structural = (p for p, _ in edits(s, source, families(s)))
    for group in (_proposals(s, source), candidates.values(), structural):
        for p in group:
            key = topology(p)
            if key in seen:
                continue
            seen.add(key)
            representative = candidates.get(key, p)
            result[identifier(s, representative)] = representative
            if len(result) == _MAX_RIVALS:
                return result
    return result


def _verdict(option):
    if option["error"]:
        return "Unavailable", option["error"]
    if not option["eligible"]:
        return "Drawing flagged", "Check kerf access or corner radii."
    if not option["check"]["converged"]:
        return "Inconclusive", "The plate meshes did not agree."
    if option["check"].get("unresolved"):
        return "Inconclusive", ", ".join(option["check"]["unresolved"])
    if option["check"]["failed"]:
        return "Outside limits", ", ".join(option["check"]["failed"])
    return "Passed", ""


def compete(spec, source, kerf, objective: Objective, alternatives, *, solve=_solve):
    """Run the full local control, then screen and refine distinct rivals."""
    extra = 3 * len(alternatives) + min(len(alternatives), _MAX_REFINED)
    for event in optimize(spec, source, kerf, objective, solve=solve):
        if "result" in event:
            local = event["result"]
        else:
            local_budget = event["total"]
            yield event | {"total": local_budget + extra}

    options = [local["options"][0]]
    control = local["recommended"]
    if control is None:
        # Keep the closest measured miss as a comparison, never a recommendation.
        measured = [
            (i, o["check"]) for i, o in enumerate(local["options"]) if o["eligible"] and o["check"]
        ]
        control, _ = min(
            measured,
            key=lambda pair: (not pair[1]["converged"], _rank(spec, pair[1], objective)),
            default=(0, None),
        )
    if control:
        options.append(local["options"][control])
        control = 1
    label = layout_label(source)
    if control:
        options[control]["label"] = label
    status, reason = _verdict(options[control])
    reports = [
        {
            "label": label,
            "tried": local["tried"],
            "screened": local["screened"],
            "status": status,
            "reason": reason,
        }
    ]
    profiles = [
        StockProfile(),
        StockProfile(radius=0.18, waist_floor=0.26, neck_fraction=0.12, center_width=3.8),
        StockProfile.model_validate(options[control]["variant"]["profile"]),
    ]
    if profiles[-1] in profiles[:-1]:
        profiles[-1] = StockProfile(neck_fraction=0.26, center_width=2.2, gap=0.9)

    done = local_budget
    leaders = []
    seen = set()
    for key, pattern in alternatives.items():
        name = layout_label(pattern)
        report = {"label": name, "tried": 0, "screened": 0, "status": "Unavailable", "reason": ""}
        reports.append(report)
        trials = []
        for profile in profiles:
            yield {"progress": f"Screening {name}", "done": done, "total": local_budget + extra}
            done += 1
            report["tried"] += 1
            try:
                trial, shape = _geometry(
                    spec, pattern, StockVariant(layout=key, profile=profile), kerf
                )
                if not trial.eligible:
                    report["reason"] = "; ".join(trial.kerf_errors + trial.kerf_warnings)
                    continue
                if shape in seen:
                    report["reason"] = "Duplicate plate."
                    continue
                seen.add(shape)
                trial.check = solve(spec, pattern, profile, True)
            except _REJECTED as exc:
                report["reason"] = str(exc)
                continue
            report["screened"] += 1
            trials.append(trial)
        if trials:
            best = min(trials, key=lambda t: _rank(spec, t.check, objective))
            report.update(
                status="Screened only",
                reason=", ".join(best.check["failed"]) or "Below the refinement cutoff.",
            )
            leaders.append((best, report))

    leaders.sort(key=lambda pair: _rank(spec, pair[0].check, objective))
    for trial, report in leaders[:_MAX_REFINED]:
        yield {
            "progress": "Refining " + report["label"],
            "done": done,
            "total": local_budget + extra,
        }
        done += 1
        try:
            trial.check = solve(spec, trial.pattern, trial.variant.profile, False)
        except _REJECTED as exc:
            report.update(status="Unavailable", reason=str(exc))
            continue
        option = trial.option(report["label"])
        report["status"], report["reason"] = _verdict(option)
        options.append(option)

    recommended = min(
        (i for i, option in enumerate(options) if _passing(option)),
        key=lambda i: _objective(options[i]["check"]["plate"], objective),
        default=None,
    )
    notes = [
        "The current layout gets a full profile search. Each rival gets three trials. "
        "Winners must converge on refined meshes and pass the plate and drawing checks."
    ]
    if not alternatives:
        notes.append("No distinct alternative was available within these settings.")
    elif recommended == control:
        notes.append("The current layout kept the lead for this objective.")
    yield {
        "result": {
            "scope": "layouts",
            "control": control,
            "architectures": reports,
            "objective": objective,
            "tried": sum(r["tried"] for r in reports),
            "screened": sum(r["screened"] for r in reports),
            "options": options,
            "recommended": recommended,
            "notes": notes,
        }
    }
