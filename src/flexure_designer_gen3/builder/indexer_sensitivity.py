"""Reduced-model sensitivity to a uniform finished-leaf width error."""

from __future__ import annotations

from pydantic import ValidationError

from . import indexer
from .force_design import _FAILURES
from .indexer_outline import build

_METRICS = ("pitch_mm", "effort_n", "hold_n", "stress_mpa")


def sensitivity(request: indexer.Request, error_mm: float) -> dict:
    """Re-solve the two width-error cases for the same nominal design and stock.

    The error is the total finished width change applied equally to every leaf.
    """
    if not 0.001 <= error_mm <= 0.1:
        raise ValueError("Finished leaf width error must be between 0.001 and 0.100 mm.")

    rows = [
        {
            "delta_mm": delta,
            "blade_t_mm": None,
            **dict.fromkeys(_METRICS),
            "passed": False,
            "reason": "",
        }
        for delta in (-error_mm, error_mm)
    ]
    try:
        nominal = indexer.size(request)
    except _FAILURES as exc:
        for row in rows:
            row["reason"] = str(exc)
        return {"rows": rows, "passed": False}

    brief = request.brief
    for row in rows:
        width = round(nominal.blade_t_mm + row["delta_mm"], 12)
        row["blade_t_mm"] = width
        issues = []
        if width < brief.min_leaf_mm:
            issues.append(
                f"Finished leaf width {width:.4g} mm is below the requested minimum "
                f"of {brief.min_leaf_mm:.4g} mm."
            )
        try:
            geometry = indexer.Cell.model_validate({**nominal.model_dump(), "blade_t_mm": width})
        except ValidationError:
            issues.append("The finished leaf width is outside the reduced beam model's range.")
        else:
            try:
                sweep = indexer.solve(geometry, brief, 16)
                _, layout = build(geometry, sweep.rest)
                if layout["width_mm"] > brief.width_mm or layout["height_mm"] > brief.height_mm:
                    issues.append(
                        f"Needs {layout['width_mm']:.2f} × {layout['height_mm']:.2f} mm of sheet."
                    )
                metrics, motion_issues = indexer._check(geometry, brief, sweep)
                row.update({name: float(metrics[name]) for name in _METRICS})
                issues.extend(motion_issues)
            except _FAILURES as exc:
                issues.append(str(exc))
        row.update(passed=not issues, reason=" ".join(issues))
    return {"rows": rows, "passed": all(row["passed"] for row in rows)}
