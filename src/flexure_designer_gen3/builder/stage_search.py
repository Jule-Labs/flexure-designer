"""Small deterministic evolutionary search for full-face stages.

The population is screened with the linear beam graph. Only nonlinear
stroke-matched designs reach the shortlist. Plate checks are separate.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from math import isfinite
from random import Random

import numpy as np
from shapely import affinity

from flexure_designer_gen3.builder import stage_evolution as evolution
from flexure_designer_gen3.builder import stage_interfaces as interfaces
from flexure_designer_gen3.builder.stage_beam import evaluate
from flexure_designer_gen3.builder.stage_layout import Layout, Pattern, StageSpec, build

_LABELS = {
    "guide": "Parallel guide",
    "inclined": "Paired piezo drive",
    "crank": "Paired piezo cranks",
    "cascade": "Folded cascade",
    "transverse": "Transverse bell cranks",
    "mirror": "Mirrored folded reducer",
    "single": "Single folded reducer",
}


def _evaluate(s, layout, *, nonlinear, reverse=False):
    result = evaluate(
        layout.model,
        rail=layout.rail,
        drive=layout.drive,
        reaction=layout.reaction,
        stroke=-s.stroke if reverse else s.stroke,
        stack_k=s.stack_k if layout.stack or layout.actuators else None,
        actuators=layout.actuators,
        mismatch_pct=s.mismatch_pct,
        nonlinear=nonlinear,
        drive_axis=layout.drive_axis,
    )
    if s.drive == "external":
        transverse = 1 if layout.drive_axis == "x" else 0
        result["input_side_um"] = abs(result["displacement"][layout.drive][transverse]) * 1000
    if layout.stack:
        result["seat_skew"] = 1e3 * abs(result["drive_angle"]) * s.stack_width
    result["spread"] = max(z["spread_um"] for z in result["loads"])
    return result


def limits(s: StageSpec, r):
    """Fraction of each limit consumed. A value above one is a miss."""
    relative = r["ratio"] / s.ratio
    if s.ratio < 1:
        relative = 1 / relative if relative else float("inf")
    metrics = {
        "ratio": abs(relative - 1) * 100 / s.tolerance,
        "force": abs(r["force"]) / s.max_force,
        "cross": s.min_cross / r["cross"],
        "drift": r["drift"] / s.max_drift,
        "tilt": abs(r["tilt"]) / s.max_tilt,
        "bow": r["bow"] / s.max_bow,
    }
    if s.drive == "external" and s.max_input_drift and "input_side_um" in r:
        # Drift is relative to the imposed stroke, not the reduced rail travel.
        metrics["input_side_um"] = r["input_side_um"] / (10 * s.stroke * s.max_input_drift)
    if s.min_rotation:
        stiffness = r.get("rotation")
        metrics["rotation"] = (
            s.min_rotation / stiffness
            if stiffness and isfinite(stiffness) and stiffness > 0
            else float("inf")
        )
    if s.max_spread:
        metrics["spread"] = r["spread"] / s.max_spread
    if s.drive == "piezo" and s.max_seat_skew:
        metrics["seat_skew"] = r["seat_skew"] / s.max_seat_skew
    if s.max_stack_side and r.get("stacks"):
        metrics["stack_side"] = max(abs(t["face_side_um"]) for t in r["stacks"]) / s.max_stack_side
    if r.get("stress") is not None:
        metrics["stress"] = r["stress"] / s.max_stress
    if r.get("z") is not None:
        metrics["z"] = s.min_z / r["z"]
    return metrics


def failures(s, r):
    return [k for k, v in limits(s, r).items() if not isfinite(v) or v > 1]


def _fitness(s, r):
    usage = limits(s, r)
    # Reserve some lateral margin: the frame is more compliant in the
    # continuum model. Do not trade a failed check for a better ranking.
    risk = max(*usage.values(), usage["cross"] * 1.5)
    return (
        any(v > 1 for v in usage.values()),
        risk + 0.25 * usage["ratio"] + 0.08 * sum(usage.values()),
    )


def _seeds(s, family, rng):
    if family == "crank":
        from flexure_designer_gen3.builder.stage_crank import seeds

        yield from evolution.crank_variants(s, seeds(s))
        return
    if family == "inclined":
        from flexure_designer_gen3.builder.stage_inclined import seeds

        yield from seeds(s)
        return
    if family in ("transverse", "cascade"):
        if family == "transverse":
            from flexure_designer_gen3.builder.stage_transverse import seeds
        else:
            from flexure_designer_gen3.builder.stage_cascade import seeds

        for p in seeds(s, rng):
            if s.family != "double" or p.banks == 2:
                yield p
            if family == "transverse" and p.rows == 2:
                yield replace(p, coupler=max(s.min_web, 0.36))
        return
    if s.ratio < 1:
        yield from evolution.amplification_seeds(s, family)
        return
    w, _ = s.size
    span = w / 2 - 12
    if family == "guide":
        for rows in (2, 1):
            for frac in (0.32, 0.48, 0.65, 0.82):
                for web in (0.28, 0.4, 0.55):
                    yield Pattern(family, round(span * frac, 3), max(web, s.min_web), rows)
        return
    end = w / 2 - 8.2
    q = max(4, s.stack_width / 2 + 2) if s.drive == "piezo" else 4
    target = interfaces.external_target(s)
    if family == "single" and target:
        q = abs(target[0] - w / 2)
    for i in range(20):
        reach = round((end - 3.5) * (0.46, 0.3, 0.38, 0.53, 0.24)[i % 5], 2)
        guide_length = round(max(reach, span * (0.59, 0.48, 0.67, 0.40)[i % 4]), 2)
        remaining = end - 3.5 - reach
        # Nominal serial lever product (before compliance and load).
        ideal = (end - q) * remaining / (remaining + s.ratio * reach)
        factor = (1.08 if family == "mirror" else 1.49) + (i // 5) * 0.09
        split = round(min(end - q - 5, max(2.2, ideal * factor)), 3)

        def web(*choices, first=i < 2):
            return max(s.min_web, choices[0] if first else rng.choice(choices))

        pattern = Pattern(
            family,
            guide_length,
            web(0.45, 0.32, 0.38, 0.5),
            1 if i % 5 == 4 else 2,
            split,
            reach,
            web(0.22, 0.25, 0.3, 0.35),
            web(0.2, 0.22, 0.25),
            web(0.26, 0.22, 0.3, 0.36),
        )
        if family == "single":
            pattern = replace(pattern, link=0.0)
        yield pattern
        if pattern.rows == 2 and guide_length <= span - 13:
            # Add rail end supports where room permits. Longer guide arms
            # tend to require larger splits once the extra load is present.
            for t in (0.32, 0.48, 0.62):
                yield replace(
                    pattern,
                    end_web=max(s.min_web, t),
                    split=round(split * (1 + (t / 0.6) ** 3 * 0.4), 3),
                )


def _offspring(s, parents, rng):
    for i in range(12):
        _, p, result = parents[i % len(parents)]
        donor = rng.choice(parents)[1]
        if p.family in ("guide", "inclined"):
            angle = p.stack_angle
            if p.family == "inclined" and s.orientation == "explore":
                angle = round(min(75, max(0, angle + rng.uniform(-4, 4))), 2)
            yield replace(
                p,
                stack_angle=angle,
                guide_length=round(p.guide_length * rng.uniform(0.8, 1.18), 3),
                guide_web=max(s.min_web, round(donor.guide_web * rng.uniform(0.85, 1.2), 3)),
            )
            continue
        # Calibrate the lever split against the measured transfer. Let
        # offspring inherit other dimensions from a second selected parent.
        jitter = rng.uniform(0.93, 1.04) if i >= len(parents) else 1
        child = evolution.change_split(s, p, result["ratio"], jitter)
        if i >= len(parents):
            genes = ["guide_web", "guide_length", "hinge", "link", "coupler"]
            if p.family == "single":
                genes.remove("link")
            if p.family == "transverse":
                genes[-1] = "reach"
            if p.family == "crank":
                genes.extend(["output_web", "seat_span"])
            key = rng.choice(genes)
            value = getattr(donor, key) * rng.uniform(0.87, 1.1)
            child = replace(child, **{key: max(s.min_web, round(value, 3))})
        if p.end_web and i >= len(parents):
            child = replace(
                child, end_web=max(s.min_web, round(p.end_web * rng.uniform(0.85, 1.1), 3))
            )
        yield child


def _pair_paths(s):
    if s.pair_path == "crank":
        if s.pair_seats != "guided":
            raise ValueError("Select guided seats for paired pivoted levers.")
        if s.orientation != "explore" and s.stack_angle < 45:
            raise ValueError("Set the stack angle to 45° or more, or explore angles.")
        return ("crank",)
    if s.pair_path == "auto" and s.pair_seats != "direct":
        return ("inclined", "crank")
    return ("inclined",)


def families(s):
    if s.family == "inclined":
        if s.drive != "piezo" or s.guidance == "nested":
            raise ValueError(
                "Choose internal piezos and straight or automatic guides for the pair."
            )
        return _pair_paths(s)
    pair = (
        s.family == "auto"
        and s.orientation == "explore"
        and s.drive == "piezo"
        and s.guidance != "nested"
    )
    if s.orientation == "fixed" and s.family in ("guide", "transverse"):
        raise ValueError("Choose a folded stage to set the lever angles.")

    if s.family in ("cascade", "double", "transverse"):
        if s.guidance == "nested":
            raise ValueError("Nested guides currently fit direct and single-bank folded stages.")
        if s.family == "transverse" and s.drive != "piezo":
            raise ValueError("Choose an internal piezo for a transverse drive.")
        return ("cascade" if s.family == "double" else s.family,)
    if s.ratio == 1:
        if s.family not in ("guide", "auto"):
            raise ValueError("Select automatic or a parallel guide for 1:1 motion.")
        return ("guide", *_pair_paths(s)) if pair else ("guide",)
    if s.family == "guide":
        raise ValueError("A direct guide needs a 1:1 travel ratio.")
    if s.drive == "piezo" and s.family == "single":
        raise ValueError("Choose mirrored arms to support both sides of the piezo seat.")
    w, h = s.size
    groups = []
    if w >= 72 and h >= 50:
        if s.family != "auto":
            return (s.family,)
        groups.append("mirror")
        if s.drive == "external":
            groups.append("single")
    if s.family == "auto" and s.guidance != "nested":
        if (
            s.orientation != "fixed"
            and s.drive == "piezo"
            and (s.ratio < 1 or s.stack_length > 15 or not groups)
        ):
            groups.append("transverse")
        if h >= 65 or (s.drive == "piezo" and s.stack_length > 15):
            groups.append("cascade")
    if pair:
        groups.extend(_pair_paths(s))
    if not groups:
        raise ValueError(
            "Folded stages need at least 72 mm along the face and 50 mm between faces."
        )
    return tuple(groups)


_SOLVE_ERRORS = (ArithmeticError, ValueError, RuntimeError, TimeoutError, np.linalg.LinAlgError)


def _initial(s, family, rng):
    for p in _seeds(s, family, rng):
        if s.guidance == "nested":
            if p.end_web or p.rows != 2:
                continue
            p = replace(p, nested=True)
        if s.orientation == "fixed" and family in ("mirror", "single", "cascade"):
            p = replace(p, input_angle=s.input_angle, return_angle=s.return_angle)
        target = interfaces.positioned_seed(s, p)
        yield target
        yield from interfaces.external_variants(s, p)
        if p != target and s.interfaces.mode == "bounded":
            yield p


def placement_options(s: StageSpec):
    """Show physical seats from initial assemblies without running a solve."""
    s = s.model_copy(update={"interfaces": None})
    groups = families(s)
    rng = Random(87)
    seen = set()
    options = []
    for family in groups:
        by_direction = {}
        for p in _initial(s, family, rng):
            try:
                layout = build(s, p)
            except _SOLVE_ERRORS:
                continue
            points = interfaces.contacts(s, layout)
            if points in seen:
                continue
            seen.add(points)
            label = _LABELS[family]
            if family == "crank":
                label = "Outward cranks" if p.outward else "Inward cranks"
            if len(points) == 2:
                label += f" · {p.stack_angle:g}°"
            label += f" · {points[0].x:.2f}, {points[0].y:.2f} mm"
            by_direction.setdefault(p.outward, []).append(
                {
                    "label": label,
                    "contacts": [c.model_dump() for c in points],
                    "path": _outline(s, layout.polygon),
                }
            )
        # Spread the list over the whole sweep, including steep stack angles.
        for choices in by_direction.values():
            if len(choices) > 12:
                choices = [choices[round(i * (len(choices) - 1) / 11)] for i in range(12)]
            options.extend(choices)
    return {"options": options}


def _screen(s, groups):
    """Evolve dimensions within each family, then compete structural variants.

    Keeping the first two rounds independent prevents a populous family from
    displacing a smaller one before its lever ratios have been calibrated.
    """
    rng = Random(87)
    trials = {key: [] for key in groups}
    origins = {}
    seen = set()
    errors = []
    structures = set()
    structural_trials = 0
    structural_rounds = 0

    def assess(p, origin):
        if p in seen:
            return False
        seen.add(p)
        try:
            layout = build(s, p)
            r = _evaluate(s, layout, nonlinear=False)
            trials[p.family].append((_fitness(s, r), p, r))
            origins[p] = origin
            structures.add(evolution.topology(p))
            return True
        except _SOLVE_ERRORS as exc:
            errors.append(str(exc))
            return False

    for family in groups:
        pool = trials[family]
        for p in _initial(s, family, rng):
            assess(p, "Initial layout")
        for _ in range(2):
            if not pool:
                break
            pool.sort(key=lambda t: t[0])
            for p in _offspring(s, pool[:5], rng):
                assess(p, "Resized from selected parents")

    # Preserve a representative of each new graph in the mating pool.
    # Retune its moment arms after the topology change alters compliance.
    for _ in range(2):
        parents = []
        for pool in trials.values():
            pool.sort(key=lambda t: t[0])
            representatives = {}
            for trial in pool:
                representatives.setdefault(evolution.topology(trial[1]), trial)
            parents.extend(list(representatives.values())[:4])
        before = structural_trials
        for _, parent, _ in parents:
            for child, origin in evolution.edits(s, parent, groups):
                if not assess(child, origin):
                    continue
                structural_trials += 1
                _, _, r = trials[child.family][-1]
                if child.family not in ("guide", "inclined") and r["ratio"] > 0:
                    tuned = evolution.change_split(s, child, r["ratio"])
                    assess(tuned, origin + " and retuned leverage")
        if before == structural_trials:
            break
        structural_rounds += 1
    if s.orientation == "explore":
        # Hold the pivot locations and topology fixed during each comparison.
        # Search each angle independently, then try them together.
        for family, pool in trials.items():
            if not pool or family not in ("mirror", "single", "cascade"):
                continue
            for _, parent, _ in sorted(pool, key=lambda t: t[0])[:2]:
                for first, last in (
                    (-4, 0),
                    (4, 0),
                    (0, -4),
                    (0, 4),
                    (-2, -2),
                    (2, 2),
                    (-2, 2),
                    (2, -2),
                ):
                    assess(
                        replace(parent, input_angle=first, return_angle=last), "Rotated folded arms"
                    )
            best = min(pool, key=lambda t: t[0])[1]
            for first, last in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                assess(
                    replace(
                        best,
                        input_angle=best.input_angle + first,
                        return_angle=best.return_angle + last,
                    ),
                    "Refined arm angles",
                )
    # Shift the pivots and actuator pockets together. The guide geometry,
    # input radius and lever length stay fixed as the rail link spacing changes.
    if "crank" in trials and (s.min_rotation or s.crank_direction != "inward"):
        pool = trials["crank"]
        for outward in (False, True):
            parents = sorted((t for t in pool if t[1].outward == outward), key=lambda t: t[0])
            for _, parent, _ in parents[:3]:
                for shift in (-2.0, -0.5, 0.5, 1.5):
                    assess(replace(parent, inset=shift), "Adjusted rail link spacing")
    for pool in trials.values():
        pool.sort(key=lambda t: t[0])
    stats = {
        "architectures": len(structures),
        "structural_trials": structural_trials,
        "generations": 2 + structural_rounds,
    }
    return trials, origins, stats, len(seen), errors


def _outline(s, polygon):
    path = []
    for ring in [polygon.exterior, *polygon.interiors]:
        points = (s.world(x, y) for x, y in ring.coords)
        path.append("M" + "L".join(f"{x:.6f},{y:.6f}" for x, y in points) + "Z")
    return "".join(path)


def _lines(s, g, u):
    points = {}
    for n in g.model.nodes:
        x, y = s.world(n.x_mm, n.y_mm)
        dx, dy = u[n.name]
        x2, y2 = s.world(n.x_mm + dx, n.y_mm + dy)
        points[n.name] = (x, y, x2 - x, y2 - y)
    for e in g.model.elements:
        a, b = points[e.node_a], points[e.node_b]
        yield (*a[:2], *b[:2], *a[2:], *b[2:])


def body_transforms(g: Layout, u):
    """Fit the same small rigid motions for the interference screen and preview."""
    from shapely import contains_xy

    nodes = g.model.nodes
    xy = np.array([(n.x_mm, n.y_mm) for n in nodes])
    du = np.array([u[n.name] for n in nodes])
    transforms = []
    for body in g.bodies.values():
        hits = contains_xy(body.buffer(0.0001), xy[:, 0], xy[:, 1])
        if not hits.any():
            raise ValueError("Missing beam attachment to a stage body.")
        center = xy[hits].mean(axis=0)
        dx, dy = du[hits].mean(axis=0)
        x, y = (xy[hits] - center).T
        total = x @ x + y @ y
        angle = 0 if total < 1e-10 else (x @ du[hits, 1] - y @ du[hits, 0]) / total
        transforms.append((body, center, dx, dy, angle))
    return transforms


def _motion_gap(g: Layout, u):
    """Approximate each thick body's motion by a best-fit rigid transform.

    Include motion of the supports. This screens gross interference only;
    web contact, local body strain and tooling are not certified.
    """
    transforms = body_transforms(g, u)
    minimum = float("inf")
    for step in (0.0, 0.5, 1.0):
        moved = []
        for body, center, dx, dy, angle in transforms:
            rotated = affinity.rotate(body, step * angle, origin=tuple(center), use_radians=True)
            positioned = affinity.translate(rotated, step * dx, step * dy)
            for other in moved:
                minimum = min(minimum, positioned.distance(other))
            moved.append(positioned)
    return minimum


def contraction(s, layout):
    """Check the opposite endpoint of incremental stack motion."""
    try:
        reverse = _evaluate(s, layout, nonlinear=True, reverse=True)
        gap = _motion_gap(layout, reverse.pop("displacement"))
    except (TimeoutError, ValueError, RuntimeError, ArithmeticError, np.linalg.LinAlgError):
        return None, ["contraction check unavailable"]
    reverse["compression"] = s.preload + min(t["force"] for t in reverse.get("stacks", [reverse]))
    reverse["failed"] = failures(s, reverse)
    failed = []
    if reverse["compression"] <= 0:
        failed.append("stack contact on contraction")
    if gap <= 1e-5:
        failed.append("body clearance on contraction")
    if reverse["failed"]:
        failed.append("contraction beam limits")
    return reverse, failed


def identifier(s, p):
    settings, pattern = s.model_dump(), asdict(p)
    for key in (
        "orientation",
        "input_angle",
        "return_angle",
        "stack_angle",
        "mismatch_pct",
        "max_stack_side",
        "pair_seats",
        "pair_path",
        "crank_direction",
        "min_rotation",
        "max_input_drift",
        "payload_n",
        "max_seat_rotation",
        "interfaces",
    ):
        if settings[key] == StageSpec.model_fields[key].default:
            settings.pop(key)
    for key in (
        "input_angle",
        "return_angle",
        "stack_angle",
        "seat_span",
        "output_web",
        "output_arm",
        "outward",
        "inset",
        "web_offsets",
        "drive_position",
    ):
        if not pattern[key]:
            pattern.pop(key)
    # Keep identifiers for unchanged first-generation projects.
    if not s.max_seat_skew:
        settings.pop("max_seat_skew")
    if s.guidance == "auto" and not p.nested and p.banks == 1:
        settings.pop("guidance")
        pattern.pop("nested")
        pattern.pop("banks")
    payload = json.dumps([settings, pattern], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:20]


def _candidate(s, p, g, r, origin):
    dims = {"Guide length": p.guide_length, "Guide web": p.guide_web}
    rail_links = []
    if p.family == "transverse":
        dims.update(
            {"Stack arm": p.split, "Rail arm": p.reach, "Pivot web": p.hinge, "Output link": p.link}
        )
    elif p.family == "crank":
        from flexure_designer_gen3.builder.stage_crank import output_spacing

        w, h = s.size
        span = output_spacing(s, p)
        rail_links = [s.world((w + side * span) / 2, h - 6) for side in (-1, 1)]
        dims.update(
            {
                "Rail link spacing": span,
                "Input radius": p.split,
                "Output arm": p.output_arm,
                "Pivot web": p.hinge,
                "Output link web": p.output_web,
            }
        )
    elif p.family not in ("guide", "inclined"):
        dims.update(
            {
                "First output arm": p.split,
                "Return arm": p.reach,
                "Pivot web": p.hinge,
                **({"Input link": p.link} if p.link else {}),
                "Coupler": p.coupler,
            }
        )
    if p.family in ("inclined", "crank") and p.coupler:
        from flexure_designer_gen3.builder.stage_seat import GUIDE_SPAN, SEAT_LENGTH

        dims.update(
            {
                "Seat length": SEAT_LENGTH,
                "Seat guide length": p.seat_span or GUIDE_SPAN,
                "Seat guide web": p.link,
                "Axial link length": p.reach,
                "Axial link web": p.coupler,
            }
        )
    if p.family == "transverse" and p.coupler:
        dims["Seat link"] = p.coupler
    if p.end_web:
        dims["End guide web"] = p.end_web
    u = r.pop("displacement")
    gap = _motion_gap(g, u)
    if gap <= 1e-5:
        raise ValueError("Stage bodies collide at the requested stroke.")
    notes = []
    if p.family == "single":
        notes.append("The external drive acts directly on the input lever tip.")
    failed = failures(s, r)
    reverse = None
    pocket = None
    reaction = None
    if g.stack or g.actuators:
        reverse, issues = contraction(s, g)
        failed.extend(issues)
        if reverse:
            notes.append(f"Residual compression on contraction is {reverse['compression']:.3g} N.")
        compression = s.preload + min(t["force"] for t in r.get("stacks", [r]))
        if compression <= 0:
            failed.append("stack contact on extension")
        notes.append(f"Minimum compression at extension is {compression:.3g} N including preload.")
    if g.stack:
        x, y, X, Y = g.stack
        xs, ys = zip(s.world(x, y), s.world(X, Y), strict=True)
        pocket = [min(xs), min(ys), max(xs), max(ys)]
        reaction = s.world(*g.position(g.reaction))
    angles = {}
    if g.actuators:
        angles["Stack angle"] = p.stack_angle
        notes.append("The pair uses mean axial extension and assumes axial forces only.")
    elif p.family in ("mirror", "single", "cascade"):
        angles = {"Input arm": p.input_angle, "Return arm": p.return_angle}
    label = _LABELS[p.family]
    if g.actuators:
        label += f" · {p.stack_angle:g}°"
        if p.family == "crank":
            direction = "outward" if p.outward else "inward"
            label = f"{direction.title()} cranks · {p.stack_angle:g}° · {span:.1f} mm apart"
    elif p.input_angle or p.return_angle or (angles and s.orientation != "standard"):
        label += f" · {p.input_angle:g}° / {p.return_angle:g}°"
    if s.ratio < 1:
        label = label.replace("reducer", "amplifier")
    if p.family in ("transverse", "inclined") and p.coupler:
        label += " · guided seats"
    elif p.family == "inclined":
        label += " · direct seats"
    if p.family == "cascade":
        label += " · " + ("four levers" if p.banks == 2 else "two levers")
    if p.family == "single":
        label += " · direct lever input"
    if p.nested:
        label += " · nested returns"
    elif p.end_web:
        label += " · end guides"
    else:
        label += " · two guide rows" if p.rows == 2 else " · one guide row"
    return {
        "id": identifier(s, p),
        "family": p.family,
        "architecture": evolution.describe(p, g.drive_axis, origin),
        "name": label,
        "dimensions": dims,
        "rail_links": rail_links,
        "angles": angles,
        "stacks": [{"corners": [s.world(*pt) for pt in t.corners]} for t in g.actuators],
        "crank_paths": [
            _outline(s, g.bodies[name])
            for name in ("left crank", "right crank")
            if p.family == "crank"
        ],
        "seat_paths": [
            _outline(s, g.bodies[name])
            for name in ("left seat", "right seat")
            if g.actuators and name in g.bodies
        ],
        "path": _outline(s, g.polygon),
        "lines": list(_lines(s, g, u)),
        "drive": s.world(*g.position(g.drive)),
        "contacts": [c.model_dump() for c in interfaces.contacts(s, g)],
        "reaction": reaction,
        "stack": pocket,
        "beam": r,
        "failed": failed,
        "contraction": reverse,
        "notes": notes,
        "body_gap_mm": gap,
    }


def search(s: StageSpec):
    candidates = []
    evaluated = 0
    notes = []
    groups = families(s)
    pools, origins, stats, tried, errors = _screen(s, groups)
    for index, family in enumerate(groups):
        trials = pools[family]
        # Include another graph when it passes the same linear screen.
        if trials:
            best = evolution.topology(trials[0][1])
            alternative = next(
                (
                    i
                    for i, (score, p, _) in enumerate(trials)
                    if not score[0] and evolution.topology(p) != best
                ),
                None,
            )
            if alternative is not None:
                trials.insert(1, trials.pop(alternative))
        # Keep the matched horizontal control available for a direct comparison.
        if trials and s.orientation == "explore" and family in ("mirror", "single", "cascade"):
            leader = trials[0][1]
            control = replace(leader, input_angle=0.0, return_angle=0.0)
            if control != leader:
                index_control = next(
                    (i for i, (_, p, _) in enumerate(trials) if p == control), None
                )
                if index_control is not None and not trials[index_control][0][0]:
                    trials.insert(1, trials.pop(index_control))
        chosen = []
        quota = 2 if len(groups) > 1 else 3
        for score, p, _ in trials:
            if len(chosen) >= quota and (score[0] or any(not c["failed"] for c, _ in chosen)):
                break
            if any(
                evolution.topology(q) == evolution.topology(p)
                and abs(q.guide_length - p.guide_length) < 1
                and abs(q.reach - p.reach) < 1
                and abs(q.guide_web - p.guide_web) < 0.05
                and abs(q.end_web - p.end_web) < 0.05
                and (q.input_angle, q.return_angle) == (p.input_angle, p.return_angle)
                and abs(q.stack_angle - p.stack_angle) < 1
                and (
                    p.family != "crank"
                    or (
                        abs(q.inset - p.inset) < 0.5
                        and abs(q.output_arm - p.output_arm) < 0.5
                        and abs(q.split - p.split) < 0.5
                        and abs(q.seat_span - p.seat_span) < 0.5
                    )
                )
                and q.rows == p.rows
                for _, q in chosen
            ):
                continue
            if evaluated >= max(7, 3 * len(groups)) - 3 * (len(groups) - index - 1):
                break
            evaluated += 1
            try:
                g = build(s, p)
                r = _evaluate(s, g, nonlinear=True)
                candidate = _candidate(s, p, g, r, origins[p])
            except _SOLVE_ERRORS as exc:
                errors.append(str(exc))
                continue
            chosen.append((candidate, p))
        chosen.sort(key=lambda t: (bool(t[0]["failed"]), _fitness(s, t[0]["beam"])))
        candidates.extend(chosen[:quota])
        if not chosen and len(groups) > 1:
            notes.append(f"No {_LABELS[family].lower()} reached the shortlist.")
    if s.family == "inclined" and s.pair_seats == "auto" and "inclined" in pools and candidates:
        # Keep a matched control even when it fails a side motion limit.
        # If direct seats dominate, start the comparison from the highest
        # ranked feasible guided layout and remove its seat guides.
        guided = next(((c, p) for c, p in candidates if p.family == "inclined" and p.coupler), None)
        if guided is None:
            for _, p, _ in (trial for trial in pools["inclined"] if trial[1].coupler):
                evaluated += 1
                try:
                    g = build(s, p)
                    r = _evaluate(s, g, nonlinear=True)
                    guided = (_candidate(s, p, g, r, origins[p]), p)
                    candidates.append(guided)
                except _SOLVE_ERRORS:
                    pass
                break
        if guided:
            design, leader = guided
            control = replace(leader, reach=0.0, link=0.0, coupler=0.0)
            direct = next((c for c, q in candidates if q == control), None)
            if direct is None:
                evaluated += 1
                if control not in origins:
                    tried += 1
                try:
                    g = build(s, control)
                    r = _evaluate(s, g, nonlinear=True)
                    direct = _candidate(
                        s, control, g, r, "Matched direct seats at the same angle and rail guides"
                    )
                    candidates.append((direct, control))
                except _SOLVE_ERRORS:
                    notes.append("A matched direct seat comparison was unavailable.")
            if direct:
                direct["compare_id"] = design["id"]
                design["compare_id"] = direct["id"]
        else:
            notes.append("No guided seat layout fit. Try more height or a steeper stack angle.")
    if s.crank_direction == "auto" and "crank" in pools:
        # Keep a geometrically matched reversal of the best crank, even if
        # it misses the rotational stiffness target or the shortlist cutoff.
        winner = next(((c, p) for c, p in candidates if p.family == "crank"), None)
        if winner:
            design, leader = winner
            control = replace(leader, outward=not leader.outward)
            other = next((c for c, q in candidates if q == control), None)
            if other is None:
                evaluated += 1
                if control not in origins:
                    tried += 1
                try:
                    g = build(s, control)
                    r = _evaluate(s, g, nonlinear=True)
                    other = _candidate(
                        s, control, g, r, "Reversed both drives at the same arm lengths"
                    )
                    candidates.append((other, control))
                except _SOLVE_ERRORS:
                    notes.append("The opposite crank direction could not be evaluated.")
            if other:
                design["compare_id"] = other["id"]
                other["compare_id"] = design["id"]
    if not candidates:
        reason = errors[-1] if errors else "Try a larger plate or smaller stroke."
        if tried == 0:
            reason = (
                "Allow more height for the lever banks or shorten the stack."
                if "cascade" in groups
                else "Check stack size and plate span."
            )
        if (
            s.family == "inclined"
            and s.pair_seats == "guided"
            and (not tried or s.stack_angle < 25 and s.orientation != "explore")
        ):
            reason = "Allow at least 25° and room behind each stack for the seat guides."
        if groups == ("crank",) and not tried:
            reason = "Allow more width for the two levers, or shorten the stacks."
        if s.interfaces and not any(pools.values()):
            reason = "Check the input position and keep-outs. Try a wider bound."
        raise ValueError("No compatible layout reached the requested stroke. " + reason)
    candidates.sort(key=lambda t: (bool(t[0]["failed"]), _fitness(s, t[0]["beam"])))
    if s.payload_n or (s.drive == "piezo" and s.max_seat_rotation):
        notes.append(
            "The beam shortlist excludes the combined load case. "
            "Check centre load and seat rotation on the slotted plate."
        )
    if s.drive == "piezo":
        notes.append(
            "Incremental stack model. Preload is an assumed equilibrium. "
            "Contact, side loads and preload stress are unverified."
        )
    notes.append(
        "Beam estimates use nine points along the rail. Body clearance is approximate. "
        "Run the plate check before comparing designs."
    )
    return {
        "tried": tried,
        "evolution": stats,
        "evaluated": evaluated,
        "notes": notes,
        "candidates": [c for c, _ in candidates],
    }, {c["id"]: p for c, p in candidates}
