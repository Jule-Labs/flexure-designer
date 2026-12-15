"""Actuator / sensor co-design — the drive-train compatibility check (#5).

A flexure stage is useless without a drive train: an **actuator** to move it and a **sensor**
to measure where it went. This module characterizes a composed flexure at its input/output
ports and answers the two questions an engineer asks before specifying that drive train:

1. *Will a given actuator + sensor drive this flexure to spec?* — a pass/warn/fail scorecard
   (force headroom, stroke coverage, positioning resolution, sensor range + resolution,
   optional control bandwidth).
2. *If I haven't chosen yet, what do I need?* — the INVERTED requirement envelope (minimum
   actuator force / stroke / resolution and sensor range / resolution the flexure demands),
   matched against a small catalog of representative actuator + sensor archetypes.

The flexure's port characteristics come from machinery the tool already has:

- ``reduction_ratio`` (``precision_report``): output motion per unit input is ``1/ratio``;
  an actuator step ``a`` lands ``a/ratio`` at the output. This is the WLI use case (a 1 um
  screw step → 10 nm at 100:1).
- ``peak_input_force`` (``compute_drive_path``): the real nonlinear arc-length drive force the
  actuator must beat — including a bistable's over-center limit force, not just a linear
  spring estimate. Linear input-stiffness fallback for multi-input / non-converging designs.
- ``resonance_hz`` (``modal.first_mode_hz``): the structural first mode; achievable
  closed-loop bandwidth is a fraction of it (servo rule-of-thumb).

FIDELITY (honest): port force is BEAM / co-rotational arc-length (linear fallback labelled);
ratio + input stiffness are linear-regime (valid — at the nm positioning scale the mechanics
ARE linear, the premise of ``precision.py``); bandwidth is a servo RULE-OF-THUMB
(``f_bw ~ f_res/5``), not a control-loop design. The actuator/sensor CATALOG holds
REPRESENTATIVE archetype specs (textbook class ranges) — NOT datasheet values for a specific
part; the report says so and the user must verify the chosen part. A soft actuator in series
lowers system resonance — NOT modelled in v1 (documented limitation; we report the
flexure-alone resonance). Decisions: D6 in
docs/experiments/2026-06-19-tool-maturation-overnight-plan.md.

Fail-closed: no input/output / failed solve → ``ok=False`` with a note; never raises.
"""
from __future__ import annotations

import math
from typing import Any

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.drive_path import compute_drive_path
from flexure_designer_gen3.builder.dynamics_fatigue import resonance_hz
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# Default force margin the actuator must clear over the peak drive force (engineering headroom).
_DEFAULT_FORCE_SAFETY_FACTOR = 1.5
# Servo rule-of-thumb: usable closed-loop bandwidth is ~this fraction of the first resonance
# (keep the loop well below the structural mode so it isn't excited). Configurable.
_DEFAULT_BANDWIDTH_FACTOR = 0.2

# --- Representative archetype catalogs. These are textbook CLASS ranges, picked at one
#     representative operating point each and clearly labelled — NOT datasheet values for a
#     specific part. The user must verify the actual chosen component. ---
ACTUATOR_CATALOG: tuple[dict[str, Any], ...] = (
    {"key": "stepper_leadscrew", "label": "Stepper + fine lead screw", "kind": "actuator",
     "max_force_n": 150.0, "max_stroke_mm": 25.0, "resolution_mm": 1.56e-4,
     "stiffness_n_per_mm": 2.0e4,
     "note": "open-loop microstep resolution is nominal; long stroke, high force"},
    {"key": "dc_servo_leadscrew", "label": "DC servo + lead screw (encoder)", "kind": "actuator",
     "max_force_n": 120.0, "max_stroke_mm": 50.0, "resolution_mm": 1.0e-4,
     "stiffness_n_per_mm": 1.5e4,
     "note": "closed-loop; resolution set by the encoder + screw pitch"},
    {"key": "piezo_stack", "label": "Piezo stack (direct)", "kind": "actuator",
     "max_force_n": 800.0, "max_stroke_mm": 0.02, "resolution_mm": 2.0e-7,
     "stiffness_n_per_mm": 4.0e4,
     "note": "sub-nm resolution + high force but ~20 um stroke; needs preload"},
    {"key": "amplified_piezo", "label": "Amplified piezo (APA)", "kind": "actuator",
     "max_force_n": 40.0, "max_stroke_mm": 0.2, "resolution_mm": 2.0e-6,
     "stiffness_n_per_mm": 2.0e3,
     "note": "internal lever trades force for ~200 um stroke; lower stiffness"},
    {"key": "voice_coil", "label": "Voice coil (closed-loop)", "kind": "actuator",
     "max_force_n": 15.0, "max_stroke_mm": 10.0, "resolution_mm": 5.0e-6,
     "stiffness_n_per_mm": 0.0,
     "note": "near-zero stiffness; resolution set by the position sensor, not the coil"},
)
SENSOR_CATALOG: tuple[dict[str, Any], ...] = (
    {"key": "capacitive_probe", "label": "Capacitive probe", "kind": "sensor",
     "range_mm": 0.5, "resolution_mm": 5.0e-8,
     "note": "best short-range precision (sub-nm); small range"},
    {"key": "lvdt", "label": "LVDT", "kind": "sensor",
     "range_mm": 5.0, "resolution_mm": 2.0e-5, "note": "robust mid-range contact gauge"},
    {"key": "optical_encoder", "label": "Optical linear encoder", "kind": "sensor",
     "range_mm": 100.0, "resolution_mm": 1.0e-5, "note": "long range; ~10 nm with interpolation"},
    {"key": "interferometer", "label": "Laser interferometer", "kind": "sensor",
     "range_mm": 100.0, "resolution_mm": 1.0e-6, "note": "lab-grade; long range + ~nm"},
    {"key": "strain_gauge", "label": "Bonded strain gauge (indirect)", "kind": "sensor",
     "range_mm": 1.0, "resolution_mm": 1.0e-4, "note": "indirect; needs calibration to motion"},
)


# Required scoring fields per supplied component. When a custom component is supplied (the UI's
# "Custom…" path) but a required field is absent / zero / non-finite, that dimension is NOT
# assessable — it must NOT silently pass (a passing subset can't read as a clean verdict; same
# fail-closed contract as the object-level check). reviewer High, 2026-06-20.
_ACTUATOR_REQUIRED = ("max_force_n", "max_stroke_mm", "resolution_mm")
_SENSOR_REQUIRED = ("range_mm", "resolution_mm")


def _is_pos(x: Any) -> bool:
    """True iff x is a finite, strictly-positive real number (not bool)."""
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x) and x > 0.0)


def _component_gaps(component: dict | None, required: tuple[str, ...], name: str) -> list[str]:
    """Required fields of a supplied component that are absent / zero / non-finite. Empty if the
    component is absent (the object-level 'missing' check handles that) or fully specified."""
    if not component:
        return []
    return [f"{name} {fld} (positive value required)"
            for fld in required if not _is_pos(component.get(fld))]


def _linear_input_stiffness(comp: Composition) -> float | None:
    """Linear input stiffness k_in (N/mm): force per unit input displacement under the unit
    input load. None if there is no input or the solve fails."""
    try:
        lo = lower_composition_to_model(comp)
        if not lo.input_dof or not lo.input_dof[0]:
            return None
        in_node, in_dof = lo.input_dof
        load = lo.base_loads.get(in_node)
        if not load:
            return None
        mag = math.hypot(load[0], load[1])           # magnitude of the unit input force
        if mag < 1e-18:
            return None
        res = solve_linear_frame(
            lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
            moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
        )
        d = abs(float(res.displacements_mm[res.dof_map[in_node][in_dof]]))
        if d < 1e-18:
            return None
        return mag / d
    except Exception:  # noqa: BLE001 — fail-closed
        return None


def _flexure_port(comp: Composition) -> tuple[dict[str, Any] | None, str]:
    """Characterize the flexure at its input/output ports.

    Returns ``(port, note)`` where port is::

        {"reduction_ratio", "is_reducer", "peak_input_force_n", "input_stroke_mm",
         "output_stroke_mm", "input_stiffness_n_per_mm", "resonance_hz", "force_source"}

    Peak input force is the REAL nonlinear arc-length drive force (single input); falls back to
    a linear ``k_in * rated_stroke`` estimate for multi-input / non-converging designs. Returns
    ``(None, note)`` if the precision report is unavailable (no input/output anchor)."""
    pr = precision_report(comp)
    if not pr.ok or not pr.reduction_ratio:
        return None, (pr.note or "precision report unavailable")
    ratio = float(pr.reduction_ratio)

    in_anchor = next((a for a in comp.anchors if a.role == "input"), None)
    rated_in = float(getattr(in_anchor, "max_stroke_mm", 0.0) or 0.0)

    k_in = _linear_input_stiffness(comp)
    peak_force: float | None = None
    in_stroke: float | None = None
    source = "none"

    # primary: the arc-length drive path's peak force (real nonlinear, incl. bistable limit)
    try:
        dp = compute_drive_path(comp)
        samples = dp.get("samples") or []
        if samples:
            peak_force = max(abs(float(s["force_n"])) for s in samples)
            in_stroke = max(abs(float(s["u_mm"])) for s in samples)
            source = "arc-length"
    except Exception:  # noqa: BLE001 — fall through to the linear estimate
        pass

    # fallback: linear input stiffness * rated stroke (multi-input / non-converging designs)
    if peak_force is None and k_in is not None and rated_in > 0:
        in_stroke = rated_in
        peak_force = k_in * rated_in
        source = "linear"

    if in_stroke is None:
        in_stroke = rated_in or None
    if k_in is None and peak_force and in_stroke:
        k_in = peak_force / in_stroke

    out_stroke = (in_stroke / ratio) if in_stroke else None
    f0 = resonance_hz(comp)

    port = {
        "reduction_ratio": ratio,
        "is_reducer": ratio >= 1.0,
        "peak_input_force_n": peak_force,
        "input_stroke_mm": in_stroke,
        "output_stroke_mm": out_stroke,
        "input_stiffness_n_per_mm": k_in,
        "resonance_hz": f0,
        "force_source": source,
    }
    return port, "ok"


def _status_ge(value: float, target: float, *, warn_frac: float = 0.9) -> str:
    """pass if value >= target, warn within warn_frac of it, else fail."""
    if value >= target:
        return "pass"
    if value >= warn_frac * target:
        return "warn"
    return "fail"


def _status_le(value: float, target: float, *, warn_mult: float = 2.0) -> str:
    """pass if value <= target, warn within warn_mult of it, else fail."""
    if value <= target:
        return "pass"
    if value <= warn_mult * target:
        return "warn"
    return "fail"


def _rollup(checks: dict[str, dict]) -> str:
    """fail if any check fails, else warn if any warns, else pass; incomplete if none ran."""
    statuses = [c.get("status") for c in checks.values()]
    if not statuses:
        return "incomplete"
    if "fail" in statuses:
        return "fail"
    if "warn" in statuses:
        return "warn"
    return "pass"


def _required_envelope(port: dict, spec: dict, safety_factor: float) -> dict[str, Any]:
    """Invert the port + requirement into the minimum actuator/sensor capabilities the flexure
    demands: force (with margin), stroke, resolution, sensor range + resolution."""
    ratio = port["reduction_ratio"]
    peak_force = port.get("peak_input_force_n")
    in_stroke = port.get("input_stroke_mm")
    out_stroke = port.get("output_stroke_mm")
    req_out_res = spec.get("req_output_resolution_mm")

    env: dict[str, Any] = {
        "actuator_force_n": (peak_force * safety_factor) if peak_force is not None else None,
        "actuator_stroke_mm": in_stroke,
        # actuator step a must satisfy a/ratio <= req_out  →  a <= req_out * ratio
        "actuator_resolution_mm": (req_out_res * ratio) if req_out_res is not None else None,
        "sensor_range_mm": out_stroke,
        "sensor_resolution_mm": req_out_res,
        "force_safety_factor": safety_factor,
    }
    return env


def _score_actuator(port: dict, actuator: dict, env: dict, spec: dict,
                    safety_factor: float) -> dict[str, dict]:
    """Force / stroke / positioning-resolution checks for a chosen actuator vs the port."""
    checks: dict[str, dict] = {}
    ratio = port["reduction_ratio"]
    peak_force = port.get("peak_input_force_n")
    in_stroke = port.get("input_stroke_mm")
    req_out_res = spec.get("req_output_resolution_mm")

    # Each field must be finite-positive to be scored; an absent / zero / non-finite field is
    # surfaced as a gap by _component_gaps (caps the verdict) rather than scored as a pass.
    a_force = actuator.get("max_force_n")
    if _is_pos(a_force) and peak_force is not None:
        status = ("pass" if a_force >= safety_factor * peak_force
                  else "warn" if a_force >= peak_force else "fail")
        checks["force"] = {
            "status": status, "actuator_max_force_n": float(a_force),
            "peak_drive_force_n": float(peak_force),
            "required_with_margin_n": float(peak_force * safety_factor),
            "margin_x": (float(a_force / peak_force) if peak_force > 0 else None),
            "force_source": port.get("force_source"),
        }

    a_stroke = actuator.get("max_stroke_mm")
    if _is_pos(a_stroke) and in_stroke is not None:
        checks["stroke"] = {
            "status": _status_ge(float(a_stroke), float(in_stroke)),
            "actuator_max_stroke_mm": float(a_stroke),
            "required_input_stroke_mm": float(in_stroke),
        }

    a_res = actuator.get("resolution_mm")
    if _is_pos(a_res) and req_out_res is not None and ratio > 0:
        achieved_out = float(a_res) / ratio       # output step per actuator step
        checks["resolution"] = {
            "status": _status_le(achieved_out, float(req_out_res)),
            "actuator_resolution_mm": float(a_res),
            "achieved_output_resolution_mm": achieved_out,
            "required_output_resolution_mm": float(req_out_res),
        }
    return checks


def _score_sensor(port: dict, sensor: dict, spec: dict) -> dict[str, dict]:
    """Range + resolution checks for a chosen sensor vs the output port + requirement."""
    checks: dict[str, dict] = {}
    out_stroke = port.get("output_stroke_mm")
    req_out_res = spec.get("req_output_resolution_mm")

    s_range = sensor.get("range_mm")
    if _is_pos(s_range) and out_stroke is not None:
        checks["sensor_range"] = {
            "status": _status_ge(float(s_range), float(out_stroke)),
            "sensor_range_mm": float(s_range), "output_stroke_mm": float(out_stroke),
        }
    s_res = sensor.get("resolution_mm")
    if _is_pos(s_res) and req_out_res is not None:
        checks["sensor_resolution"] = {
            "status": _status_le(float(s_res), float(req_out_res)),
            "sensor_resolution_mm": float(s_res),
            "required_output_resolution_mm": float(req_out_res),
        }
    return checks


def _score_bandwidth(port: dict, spec: dict, bw_factor: float) -> dict[str, dict]:
    """Optional control-bandwidth check: achievable bw ~ bw_factor * resonance (servo
    rule-of-thumb) vs a required ``min_bandwidth_hz``."""
    checks: dict[str, dict] = {}
    f0 = port.get("resonance_hz")
    min_bw = spec.get("min_bandwidth_hz")
    if f0 is not None and min_bw is not None:
        f_bw = bw_factor * float(f0)
        checks["bandwidth"] = {
            "status": _status_ge(f_bw, float(min_bw)),
            "resonance_hz": float(f0), "achievable_bandwidth_hz": f_bw,
            "required_bandwidth_hz": float(min_bw), "bandwidth_factor": bw_factor,
            "fidelity": "servo rule-of-thumb (f_bw ~ factor*f_res), not a control-loop design",
        }
    return checks


def _catalog_matches(env: dict) -> dict[str, list]:
    """Which catalog archetypes satisfy the required envelope (force/stroke/resolution for
    actuators; range/resolution for sensors). Each entry reports fits + the reasons it misses."""
    req_force = env.get("actuator_force_n")
    req_stroke = env.get("actuator_stroke_mm")
    req_a_res = env.get("actuator_resolution_mm")
    req_range = env.get("sensor_range_mm")
    req_s_res = env.get("sensor_resolution_mm")

    actuators = []
    for a in ACTUATOR_CATALOG:
        reasons = []
        if req_force is not None and a["max_force_n"] < req_force:
            reasons.append(f"force {a['max_force_n']:.0f} N < {req_force:.1f} N needed")
        if req_stroke is not None and a["max_stroke_mm"] < req_stroke:
            reasons.append(f"stroke {a['max_stroke_mm']:.3g} mm < {req_stroke:.3g} mm needed")
        if req_a_res is not None and a["resolution_mm"] > req_a_res:
            reasons.append(f"resolution {a['resolution_mm']:.2g} mm > {req_a_res:.2g} mm needed")
        actuators.append({"key": a["key"], "label": a["label"], "kind": "actuator",
                          "fits": not reasons, "reasons": reasons, "spec": a})

    sensors = []
    for s in SENSOR_CATALOG:
        reasons = []
        if req_range is not None and s["range_mm"] < req_range:
            reasons.append(f"range {s['range_mm']:.3g} mm < {req_range:.3g} mm needed")
        if req_s_res is not None and s["resolution_mm"] > req_s_res:
            reasons.append(f"resolution {s['resolution_mm']:.2g} mm > {req_s_res:.2g} mm needed")
        sensors.append({"key": s["key"], "label": s["label"], "kind": "sensor",
                        "fits": not reasons, "reasons": reasons, "spec": s})
    return {"actuators": actuators, "sensors": sensors}


def drivetrain_report(
    comp: Composition,
    *,
    actuator: dict | None = None,
    sensor: dict | None = None,
    spec: dict | None = None,
) -> dict[str, Any]:
    """Actuator/sensor co-design report for a composed flexure.

    ``actuator`` (optional): ``{"max_force_n", "max_stroke_mm", "resolution_mm",
    "stiffness_n_per_mm"?, "label"?}`` — or ``{"catalog": <key>}`` to pull a catalog archetype.
    ``sensor`` (optional): ``{"range_mm", "resolution_mm", "label"?}`` or ``{"catalog": <key>}``.
    ``spec`` (optional): ``{"req_output_resolution_mm"?, "min_bandwidth_hz"?,
    "force_safety_factor"?, "bandwidth_factor"?}``.

    Always returns the flexure port + the inverted required-capability envelope + which catalog
    archetypes fit it. If an actuator/sensor is supplied, also returns the per-check scorecard +
    a rolled-up verdict (``pass``/``warn``/``fail``/``incomplete``). Fail-closed: no
    input/output → ``ok=False`` + note (never raises). See module docstring for fidelity tiers.
    """
    spec = dict(spec or {})
    safety_factor = float(spec.get("force_safety_factor", _DEFAULT_FORCE_SAFETY_FACTOR))
    bw_factor = float(spec.get("bandwidth_factor", _DEFAULT_BANDWIDTH_FACTOR))

    actuator = _resolve_catalog(actuator, ACTUATOR_CATALOG)
    sensor = _resolve_catalog(sensor, SENSOR_CATALOG)

    try:
        port, note = _flexure_port(comp)
    except Exception as e:  # noqa: BLE001 — fail-closed
        return {"ok": False, "note": f"port characterization failed: {e}", "checks": {},
                "verdict": "incomplete"}
    if port is None:
        return {"ok": False, "note": note, "checks": {}, "verdict": "incomplete"}

    env = _required_envelope(port, spec, safety_factor)

    checks: dict[str, dict] = {}
    if actuator:
        checks.update(_score_actuator(port, actuator, env, spec, safety_factor))
    if sensor:
        checks.update(_score_sensor(port, sensor, spec))
    checks.update(_score_bandwidth(port, spec, bw_factor))

    missing = []
    if not actuator:
        missing.append("actuator (provide one to check force/stroke/resolution)")
    else:
        missing.extend(_component_gaps(actuator, _ACTUATOR_REQUIRED, "actuator"))
    if not sensor:
        missing.append("sensor (provide one to check range/resolution)")
    else:
        missing.extend(_component_gaps(sensor, _SENSOR_REQUIRED, "sensor"))
    if spec.get("req_output_resolution_mm") is None:
        missing.append("req_output_resolution_mm (set it to check positioning resolution)")

    # Verdict roll-up: a known FAILURE always surfaces; otherwise, if a CORE input is absent
    # (no actuator / no sensor / no resolution target) the drive train is NOT fully assessed —
    # cap at "incomplete" so a passing SUBSET of checks can never read as a clean pass (reviewer
    # High, 2026-06-20; same fail-closed contract as the requirements card). An optional check
    # (bandwidth) is not in `missing`, so its absence never blocks a genuine pass.
    base = _rollup(checks)
    verdict = "fail" if base == "fail" else ("incomplete" if missing else base)

    return {
        "ok": True,
        "note": note,
        "port": port,
        "required_envelope": env,
        "actuator": actuator,
        "sensor": sensor,
        "checks": checks,
        "verdict": verdict,
        "missing_inputs": missing,
        "catalog_matches": _catalog_matches(env),
        "fidelity": ("port force = beam/arc-length (or linear fallback); ratio + stiffness = "
                     "linear-regime; bandwidth = servo rule-of-thumb; catalog specs are "
                     "REPRESENTATIVE archetypes, NOT datasheet values — verify the chosen part"),
    }


def _resolve_catalog(item: dict | None, catalog: tuple[dict, ...]) -> dict | None:
    """If ``item`` is ``{"catalog": <key>}``, return the catalog archetype's spec; otherwise
    return ``item`` unchanged. Unknown keys → None (treated as 'not supplied')."""
    if not item:
        return item
    key = item.get("catalog")
    if key:
        match = next((c for c in catalog if c["key"] == key), None)
        return dict(match) if match else None
    return item
