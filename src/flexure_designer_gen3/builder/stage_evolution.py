"""Structural edits on connected stages; the geometric compiler rejects conflicts."""

from dataclasses import replace

from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec


def topology(p: Pattern):
    # Dimensions never create a new topology. Count the drive train and
    # guidance arrangement, including branches and floating return links.
    return (
        p.family,
        p.banks,
        p.rows,
        p.nested,
        p.outward,
        bool(p.end_web),
        p.family in ("transverse", "inclined", "crank") and bool(p.coupler),
    )


def describe(p, axis, origin):
    return {
        "branches": {"guide": 0, "single": 1}.get(p.family, 2),
        "banks": 0 if p.family in ("guide", "inclined") else p.banks,
        "guide": "Nested return"
        if p.nested
        else ("Parallel with end guides" if p.end_web else "Parallel"),
        "axis": axis,
        "guided_seats": p.family in ("transverse", "inclined", "crank") and bool(p.coupler),
        "origin": origin,
        **({"direction": "outward" if p.outward else "inward"} if p.family == "crank" else {}),
    }


def change_split(s, p, measured, adjustment=1.0):
    """Update a moment arm from the measured input/output ratio."""
    if p.family == "crank":
        from flexure_designer_gen3.builder.stage_crank import resize

        return resize(s, p, measured, adjustment)
    factor = min(1.7, max(0.55, measured / s.ratio)) * adjustment
    if p.family == "transverse":
        # The two seats move apart. Increasing the input arm reduces gain.
        split = p.split / factor
    elif p.family == "cascade" or s.ratio < 1:
        q = max(4, s.stack_width / 2 + 2) if s.drive == "piezo" else 4
        span = s.size[0] / 2 - 8.2 - q
        split = span / (1 + (span / p.split - 1) / factor ** (1 / p.banks))
    else:
        split = max(2.1, p.split * factor)
    return replace(p, split=round(split, 3))


def crank_variants(s, seeds):
    """Keep both drive directions available even when only one meets a limit."""
    for p in seeds:
        if s.crank_direction != "outward":
            yield p
        if s.crank_direction != "inward":
            yield replace(p, outward=True)


def edits(s: StageSpec, p: Pattern, groups):
    """Yield only edits that respect the requested architecture constraints."""
    if p.family == "crank" and s.crank_direction == "auto":
        yield replace(p, outward=not p.outward), "Reversed both drive branches"
    if p.family in ("crank", "inclined") and p.coupler and {"inclined", "crank"}.issubset(groups):
        # Swap the transmission while retaining the parent stack angle,
        # seat guide and coupling web widths. Adapt spans to the new pockets.
        if p.family == "crank":
            from flexure_designer_gen3.builder.stage_inclined import seeds as paired_seeds

            origin = "Linked the guided seats directly to the rail"
        else:
            from flexure_designer_gen3.builder.stage_crank import seeds as paired_seeds

            origin = "Inserted pivoted levers behind the guided seats"
        locked = s.model_copy(
            update={"orientation": "standard", "stack_angle": p.stack_angle, "pair_seats": "guided"}
        )
        variants = paired_seeds(locked)
        if p.family == "inclined":
            variants = crank_variants(s, variants)
        for child in variants:
            yield replace(child, link=p.link, coupler=p.coupler, rows=p.rows), origin
    if p.family in ("single", "mirror") and {"single", "mirror"}.issubset(groups):
        if p.family == "single":
            yield replace(p, family="mirror", link=max(s.min_web, 0.2)), "Mirrored a drive branch"
        else:
            yield replace(p, family="single", link=0.0), "Drove one lever directly"
    if p.family == "transverse":
        if p.coupler:
            yield replace(p, coupler=0.0), "Removed the seat guides"
        else:
            for web in (0.30, 0.48):
                yield replace(p, coupler=max(s.min_web, web)), "Added two guided stack seats"
    if p.family == "cascade" and s.family != "double":
        from flexure_designer_gen3.builder.stage_cascade import change_banks

        yield (
            change_banks(s, p, 3 - p.banks),
            ("Added a lever pair" if p.banks == 1 else "Removed a lever pair"),
        )
    if p.family in ("guide", "single", "mirror") and s.guidance == "auto":
        yield (
            replace(p, nested=not p.nested, rows=2, end_web=0.0),
            ("Unfolded the guides" if p.nested else "Folded the guides around floating links"),
        )
    if not p.nested:
        yield (
            replace(p, rows=3 - p.rows, end_web=0.0),
            ("Added a guide row" if p.rows == 1 else "Removed a guide row"),
        )
        if p.family in ("single", "mirror"):
            if p.end_web:
                yield replace(p, end_web=0.0), "Removed end guides"
            elif p.guide_length <= s.size[0] / 2 - 25:
                yield replace(p, rows=2, end_web=max(s.min_web, 0.36)), "Added end guides"


def amplification_seeds(s, family):
    """Start from the product of two rigid-lever gains, allowing for compliance."""
    w, _ = s.size
    span = w / 2 - 11.7
    arm = w / 2 - 8.2 - (max(4, s.stack_width / 2 + 2) if s.drive == "piezo" else 4)
    for i in range(18):
        reach = round(span * (0.65, 0.53, 0.73, 0.42, 0.58, 0.34)[i % 6], 2)
        remaining = span - reach
        # The high gain corner requires more leverage to offset compliance.
        compensation = (0.82, 0.65, 0.95)[i // 6]
        split = arm * remaining / (remaining + s.ratio * reach * compensation)
        yield Pattern(
            family,
            round(max(reach, span * (0.72, 0.81)[i % 2]), 2),
            max(s.min_web, (0.4, 0.32, 0.5)[i % 3]),
            2,
            round(min(arm - 5, split), 3),
            reach,
            max(s.min_web, (0.28, 0.34)[i % 2]),
            0.0 if family == "single" else max(s.min_web, 0.42),
            max(s.min_web, 0.48),
        )
