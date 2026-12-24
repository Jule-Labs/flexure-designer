"""Cross-check a generated plate in a fresh process so Gmsh has its own main thread."""

import json
import sys
from dataclasses import asdict, replace
from pathlib import Path
from subprocess import TimeoutExpired, run
from tempfile import TemporaryDirectory

from flexure_designer_gen3.builder.stage_layout import STEEL, Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import _evaluate, contraction, failures
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted


def _stack_scale(data, s):
    if data.get("stacks"):
        # The coupled solve already includes both springs.
        data["travel_mm"] = data.pop("travel")
        data.update(stress=None, z=None)
        return
    # The plate solve imposed the free extension. Put the stack spring in
    # series with compliance between the two loaded patches.
    scale = 1.0
    if s.drive == "piezo":
        elastic = data["compliance"] * s.stack_k
        scale = elastic / (1 + elastic)
    data["input_mm"] = scale * s.stroke
    data["travel_mm"] = scale * data.pop("travel")
    for key in ("force", "tilt", "bow"):
        data[key] *= scale
    if "neck_stress" in data:
        data["neck_stress"] *= scale
    if "seat_skew" in data:
        data["seat_skew"] *= scale
    for sample in data["samples"]:
        sample["dx"] *= scale
        sample["dy"] *= scale
    data.update(stress=None, z=None)


def check(s: StageSpec, p: Pattern, *, stock=False, profile=None, screen_only=False):
    from flexure_designer_gen3.builder.stage_assessment import assess, clearance_callback
    from flexure_designer_gen3.builder.stage_fea import MAX_NECK_STRESS_CHANGE, analyze

    layout = build(s, p)
    if stock:
        layout = slotted(s, layout, profile)
    elif profile is not None or screen_only:
        raise ValueError("Profiles and screening require a slotted plate.")
    _, _, w, h = layout.polygon.bounds
    plate = analyze(
        layout.polygon,
        width=w,
        height=h,
        depth=s.depth,
        drive=layout.position(layout.drive),
        reaction=layout.position(layout.reaction) if layout.reaction else None,
        stroke=s.stroke,
        input_limit_um=10 * s.stroke * s.max_input_drift if s.drive == "external" else None,
        young=STEEL.E_mpa,
        min_web=layout.web,
        drive_axis=layout.drive_axis,
        pocket=layout.stack,
        actuators=tuple(
            replace(t, drive=layout.position(t.drive), reaction=layout.position(t.reaction))
            for t in layout.actuators
        ),
        stack_k=s.stack_k if layout.actuators else None,
        single_stack_k=s.stack_k if layout.stack else None,
        mismatch_pct=s.mismatch_pct,
        refine_on_disagreement=p.family == "crank",
        web_profiles=layout.web_profiles,
        screen_only=screen_only,
        payload_n=s.payload_n if stock else 0.0,
        require_combined=stock and s.drive == "piezo" and s.max_seat_rotation > 0,
        motion_callback=clearance_callback(s, layout) if stock and not screen_only else None,
    )
    _stack_scale(plate, s)
    if not screen_only:
        _stack_scale(plate["convergence"]["coarse"], s)
    plate["spread"] = max(z["spread_um"] for z in plate["loads"])
    failed = failures(s, plate)
    notes = [
        "Linear plane stress on the generated outline. Only the fixed edge is clamped.",
        "Linear motion samples omit nonlinear travel, contact and out-of-plane stiffness."
        if stock
        else "The plate check excludes out-of-plane stiffness, stress, finite travel and contact.",
        "The three 1 N cases are separate. Only the spread limit uses these loads.",
        "Rotational stiffness uses an opposing force pair across 75% of the rail span."
        + (" Piezo commands are fixed with finite axial stiffness." if s.drive == "piezo" else ""),
    ]
    if "initial_comparison" in plate.get("convergence", {}):
        initial = plate["convergence"]["initial_comparison"]["coarse"]
        _stack_scale(initial, s)
        if stock:
            initial["stress_xy"] = list(s.world(*initial["stress_xy"]))
        notes.append(
            "The first meshes disagreed. The comparison uses the two finest of three meshes."
        )
    if not screen_only and not plate["converged"]:
        notes.append("The two meshes did not agree within the refinement tolerances.")
    reverse = None
    if layout.stack or layout.actuators:
        # Reversing the free stroke reverses the incremental plate force
        # exactly in this linear model. Contact is unilateral in reality.
        forces = [t["force"] for t in plate.get("stacks", [plate])]
        plate["reverse_compression"] = s.preload - max(forces)
        if s.preload + min(forces) <= 0:
            failed.append("stack contact on extension (linear plate)")
        if plate["reverse_compression"] <= 0:
            failed.append("stack contact on contraction (linear plate)")
    if stock:
        # Stress is local to the flexing sections under the incremental
        # actuation load. Do not equate this with a global stress envelope.
        readings = [plate]
        if not screen_only:
            coarse = plate["convergence"]["coarse"]
            readings.append(coarse)
            delta = abs(plate["neck_stress"] - coarse["neck_stress"])
            change = delta / max(plate["neck_stress"], 1e-6)
            plate["convergence"]["neck_stress_change"] = change
            if change > MAX_NECK_STRESS_CHANGE:
                failed.append("neck stress mesh agreement")
        for reading in readings:
            reading["stress_xy"] = list(s.world(*reading["stress_xy"]))
        if max(r["neck_stress"] for r in readings) > s.max_stress:
            failed.append("neck stress")
        notes.append(
            "Neck stress samples incremental von Mises stress around the flexing ends. "
            "It excludes preload and fatigue. Both mesh estimates must meet the stress limit "
            "and agree within 10% of the finer estimate."
        )
        # The seed beam omits the retained frame and profiled links.
        notes.append(
            "This solve uses the slotted plate. "
            "Beam sensitivity and contraction estimates apply only to the original."
        )
        unresolved, usage = assess(s, plate, failed, screen_only=screen_only)
        if not screen_only:
            notes.append(
                "The clearance check samples both command directions on the final mesh. "
                "A pass does not exclude collisions between samples."
            )
        if s.payload_n:
            notes.append(
                "The centre load acts toward the fixed face at both commands. "
                "Ratio and drive-only travel use the unloaded command. "
                "Compression assumes a balanced preload and continuous contact."
            )
        return {
            "plate": plate,
            "converged": plate["converged"],
            "failed": failed,
            "unresolved": unresolved,
            "usage": usage,
            "notes": notes,
        }
    sensitivity = None
    try:
        extra = build(s, p, mismatch=0.01)
        sensitivity = _evaluate(s, extra, nonlinear=True)
        sensitivity.pop("displacement")
        changed = {
            "guide": "one guide blade",
            "single": "the lever coupler",
            "inclined": "one seat guide" if p.coupler else "one guide blade",
            "transverse": "one output link",
            "crank": "one seat guide",
        }.get(p.family, "one drive link")
        notes.append(f"Sensitivity thickens {changed} by 0.01 mm. It is not a tolerance bound.")
    except (TimeoutError, ValueError, RuntimeError, ArithmeticError):
        notes.append("The perturbed beam could not be evaluated.")
    comparison = None
    if layout.actuators:
        # Keep the entire pattern fixed. A new search with a different mismatch
        # can otherwise change the seats, guides and the winning stack angle.
        other = s.model_copy(update={"mismatch_pct": 0.0 if s.mismatch_pct else 5.0})
        try:
            comparison = _evaluate(other, layout, nonlinear=True)
            comparison.pop("displacement")
            comparison["mismatch_pct"] = other.mismatch_pct
            comparison["failed"] = failures(other, comparison)
            compression = s.preload + min(t["force"] for t in comparison["stacks"])
            if compression <= 0:
                comparison["failed"].append("stack contact on extension")
        except (TimeoutError, ValueError, RuntimeError, ArithmeticError):
            notes.append("The alternate stroke balance could not be evaluated.")
    if layout.stack or layout.actuators:
        reverse, issues = contraction(s, layout)
        failed.extend(issues)
        if reverse:
            notes.append(
                f"Reverse beam estimate at −{s.stroke:g} mm free stroke gives "
                f"{reverse['travel_mm'] * 1000:.3f} µm travel and "
                f"{reverse['compression']:.3f} N residual "
                "compression. This assumes balanced preload and continuous contact."
            )
    return {
        "plate": plate,
        "converged": plate["converged"],
        "failed": failed,
        "sensitivity": sensitivity,
        "stroke_comparison": comparison,
        "contraction": reverse,
        "notes": notes,
    }


def isolated_check(
    spec: StageSpec,
    pattern: Pattern,
    *,
    timeout=120,
    stock=False,
    profile: StockProfile | None = None,
    screen_only=False,
):
    with TemporaryDirectory(prefix="stage-check-") as directory:
        out = Path(directory) / "result.json"
        try:
            process = run(
                [sys.executable, "-m", __spec__.name, str(out)],
                input=json.dumps(
                    [
                        spec.model_dump(),
                        asdict(pattern),
                        stock,
                        profile.model_dump() if profile else None,
                        screen_only,
                    ],
                    allow_nan=False,
                ),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except TimeoutExpired as exc:
            raise TimeoutError("Plate calculation timed out. Try a smaller plate.") from exc
        if process.returncode or not out.is_file():
            raise RuntimeError("The plate solver stopped before producing a result.")
        data = json.loads(out.read_text())
        if "error" in data:
            raise ValueError(data["error"])
        return data


if __name__ == "__main__":
    settings, pattern, stock, profile, screen_only = json.load(sys.stdin)
    try:
        result = check(
            StageSpec.model_validate(settings),
            Pattern(**pattern),
            stock=stock,
            profile=StockProfile.model_validate(profile) if profile is not None else None,
            screen_only=screen_only,
        )
    except (ValueError, RuntimeError, ArithmeticError, TimeoutError) as exc:
        result = {"error": str(exc)}
    Path(sys.argv[1]).write_text(json.dumps(result, allow_nan=False))
