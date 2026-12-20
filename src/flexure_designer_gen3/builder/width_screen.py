"""Conservative screening for a single width-study case."""

from __future__ import annotations

import math

from .studio import Brief


def screen(case: dict, spec: Brief) -> dict:
    reasons: list[str] = []
    unresolved = False

    def number(key: str) -> float | None:
        nonlocal unresolved
        try:
            raw = case[key]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError
            value = float(raw)
            if math.isfinite(value):
                return value
        except (KeyError, TypeError, ValueError):
            pass
        unresolved = True
        reasons.append(f"Missing or nonfinite {key} evidence.")
        return None

    if case.get("solve_error") or case.get("gate_error") or any(
        failure.get("severity") == "error" for failure in case.get("failures", [])
    ):
        unresolved = True
        reasons.append("Solve or manufacturability gate reported an error.")
    force = number("force_n")
    ratio = number("signed_input_output_ratio")
    stress = number("peak_stress_mpa")
    if force is not None and abs(force) > spec.max_force:
        reasons.append("Force exceeds the brief limit.")
    if ratio is not None and abs(ratio - spec.ratio) > spec.ratio * spec.tolerance / 100:
        reasons.append("Signed input/output ratio is outside the brief tolerance.")
    if stress is not None and stress > spec.max_stress:
        reasons.append("Peak stress exceeds the brief limit.")
    for key in ("motion_clearance", "slot_clearance", "geometry_passed", "process_limits_passed"):
        value = case.get(key)
        if not isinstance(value, bool):
            unresolved = True
            reasons.append(f"Missing {key} evidence.")
        elif not value:
            reasons.append(f"{key} failed.")
    return {
        "status": "unresolved" if unresolved else ("fail" if reasons else "pass"),
        "reasons": reasons,
    }
