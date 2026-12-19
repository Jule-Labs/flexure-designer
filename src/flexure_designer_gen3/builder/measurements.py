"""Sim-to-real measurement capture — the scaffold for the calibration loop (#2).

The deepest trust fix is comparing what the tool PREDICTS to what a fabricated part actually
MEASURES, then calibrating the models. That loop needs (a) a place to record predicted-vs-
measured pairs and (b) a delta computation. This module is that scaffold — pure schema + I/O +
delta, with **no fabricated data**. It is inert until a real measured part is logged (which
requires the user to print/EDM and measure — parked for them).

Workflow:
1. `capture_prediction(comp, process)` snapshots the tool's predicted metrics for a design
   (ratio, parasitic, peak stress, resonance, fatigue life) — the "predicted" half.
2. The user fabricates + measures the real part and fills in the `measured` half
   (`record_measurement(...)` or by editing the saved JSON).
3. `calibration_summary(records)` reports predicted-vs-measured deltas per metric — the input
   the future calibration step needs (e.g. "linear stress under-predicts by 18% at wire-EDM").

Records live as JSON under a `measurements/` dir (one file per measurement). NOTHING here
invents a measured value; `measured` is empty until a human supplies it.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

from flexure_designer_gen3.builder.composition import Composition

# Metrics we predict AND can later measure on a real part. Each entry: (key, unit).
# v2 (schema_version 2) adds the three trailing entries — input stiffness (in-plane, N/mm) and
# two out-of-plane dynamics fields from the 3D-lift verifier (Task 1). Older v1 records simply
# lack these keys in their predicted/measured dicts; calibration_summary's generic .get()-based
# iteration treats a missing key the same as an unmeasured one, so v1 records stay valid input.
PREDICTED_METRICS = (
    ("reduction_ratio", ""),
    ("parasitic_frac", ""),
    ("peak_stress_mpa", "MPa"),
    ("resonance_hz", "Hz"),
    ("fatigue_life_cycles", "cycles"),
    ("input_stiffness_n_per_mm", "N/mm"),
    ("oop_stiffness_n_per_mm", "N/mm"),
    ("oop_min_mode_hz", "Hz"),
    # v3 (Codex M4): the "pluck test with a small added mass" prediction gets its own schema
    # slot instead of living only in scripts/make_first_part_kit.py's ad-hoc facts dict, so the
    # builder UI's Sim-to-real panel and any future kit generator can both read/measure it.
    ("resonance_added_mass_hz", "Hz"),
)


def capture_prediction(comp: Composition, process: str = "wire_edm",
                       *, payload_kg: float = 0.5, label: str | None = None,
                       added_mass_probe_kg: float = 0.05) -> dict[str, Any]:
    """Snapshot the tool's PREDICTED metrics for a design (the predicted half of a measurement
    record). `measured` is left empty for a human to fill after fabricating + measuring the part.
    Fail-soft: any metric that can't be computed is recorded as None (never raises).

    `added_mass_probe_kg` (default 50 g) is the extra mass a pluck-test video would tape onto
    the shuttle to bring an otherwise-too-fast-to-see mode down to a trackable frequency;
    `resonance_added_mass_hz` predicts what that plucked mode reads at `payload_kg +
    added_mass_probe_kg`, and the probe mass itself is stamped at the top level so the record is
    self-describing."""
    from flexure_designer_gen3.builder.dynamics_fatigue import (
        fatigue_life_cycles, resonance_hz,
    )
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.builder.materials import dominant_material, modal_density
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane
    from flexure_designer_gen3.builder.precision import precision_report
    from flexure_designer_gen3.builder.user_materials import used_materials
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    in_anchor = next((a for a in comp.anchors if a.role == "input"), None)
    rated = float(getattr(in_anchor, "max_stroke_mm", 0.0) or 1.0)

    material = dominant_material(comp)
    density = modal_density(comp, default=None)
    user = used_materials(comp)  # issue #45: keep the sources with the prediction

    predicted: dict[str, Any] = {k: None for k, _ in PREDICTED_METRICS}
    try:
        pr = precision_report(comp)
        if pr.ok:
            predicted["reduction_ratio"] = float(pr.reduction_ratio)
            predicted["parasitic_frac"] = float(pr.parasitic_frac)
    except Exception:  # noqa: BLE001 — fail-soft snapshot
        pass
    try:
        fat = fatigue_life_cycles(comp, rated_stroke_mm=rated)
        predicted["peak_stress_mpa"] = fat.get("peak_stress_mpa")
        predicted["fatigue_life_cycles"] = (
            float("inf") if fat.get("infinite") else fat.get("cycles"))
    except Exception:  # noqa: BLE001
        pass
    try:
        predicted["resonance_hz"] = resonance_hz(comp, payload_kg=payload_kg,
                                                 density_kg_m3=density)
    except Exception:  # noqa: BLE001
        pass
    try:
        predicted["resonance_added_mass_hz"] = resonance_hz(
            comp, payload_kg=payload_kg + added_mass_probe_kg, density_kg_m3=density)
    except Exception:  # noqa: BLE001
        pass
    try:
        # Linear input stiffness (N/mm): unit-force solve at the input DOF, k = 1/|u_in|.
        # Mirrors dynamics_fatigue.peak_bending_stress_mpa's lower+solve pattern.
        lo = lower_composition_to_model(comp)
        if lo.input_dof and lo.input_dof[0]:
            res = solve_linear_frame(
                lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
            )
            in_node, in_dof = lo.input_dof
            in_u = float(res.displacements_mm[res.dof_map[in_node][in_dof]])
            if abs(in_u) > 1e-12:
                predicted["input_stiffness_n_per_mm"] = 1.0 / abs(in_u)
    except Exception:  # noqa: BLE001
        pass
    try:
        oop = verify_out_of_plane(comp, payload_kg=payload_kg, density_kg_m3=density)
        if oop.get("ok"):
            predicted["oop_stiffness_n_per_mm"] = oop.get("oop_stiffness_n_per_mm")
            predicted["oop_min_mode_hz"] = oop.get("oop_min_mode_hz")
    except Exception:  # noqa: BLE001
        pass

    return {
        "schema_version": 2,
        "kind": "flexure_measurement_record",
        "label": label or (comp.label or "flexure"),
        "process": process,
        "payload_kg": payload_kg,
        "added_mass_probe_kg": added_mass_probe_kg,
        "rated_stroke_mm": rated,
        "material": material,
        "density_kg_m3": density,
        **({"user_materials": [m.report() for m in user]} if user else {}),
        "fidelity_note": "predicted = beam/linear + standard-steel S-N estimate; measured = "
                         "real fabricated part (to be filled by a human, units per PREDICTED_METRICS)",
        "predicted": predicted,
        "measured": {k: None for k, _ in PREDICTED_METRICS},   # empty until measured — NO fabrication
        "captured_at": None,   # stamped by the caller (Date is unavailable in some contexts)
        "notes": "",
    }


def _records_dir(base: str | Path = "measurements") -> Path:
    return Path(base)


def record_path(label: str, process: str, base: str | Path = "measurements") -> Path:
    """Compute the path ``save_record`` would write a ``<label>-<process>`` record to,
    WITHOUT touching the filesystem. Factored out so callers that need to guard against
    silently overwriting an already-captured prediction (the server capture route, the first-
    part-kit generator) can check ``.exists()`` themselves before doing any other work, instead
    of duplicating this slug logic (Codex H2)."""
    d = _records_dir(base)
    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{label}-{process}")
    return d / f"{slug}.json"


def sanitize_record_for_json(record: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe DEEP COPY of `record` — the input is never mutated. Every non-finite
    float (NaN / +-Infinity) is replaced with None so the record serializes through strict JSON
    (``allow_nan=False``) instead of emitting the non-standard ``Infinity``/``NaN`` tokens
    Python's ``json`` module accepts by default (Codex M3).

    `predicted.fatigue_life_cycles` gets a dedicated explanatory note appended to
    `record["notes"]` when IT is the field that got nulled — a design whose stress never
    crosses the S-N endurance limit predicts infinite life, which is a normal, expected result,
    not a "couldn't compute this" gap, so the null shouldn't read as missing data."""
    out = copy.deepcopy(record)
    pred = out.get("predicted")
    if isinstance(pred, dict):
        fatigue = pred.get("fatigue_life_cycles")
        if isinstance(fatigue, float) and not math.isfinite(fatigue):
            pred["fatigue_life_cycles"] = None
            note = ("fatigue_life_cycles predicted infinite (stress below the S-N endurance "
                     "anchor); stored as null for strict JSON")
            existing = (out.get("notes") or "").strip()
            out["notes"] = f"{existing} {note}".strip() if existing else note

    def _finite(o: Any) -> Any:
        if isinstance(o, float) and not math.isfinite(o):
            return None
        if isinstance(o, dict):
            return {k: _finite(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_finite(v) for v in o]
        return o

    return _finite(out)


def save_record(record: dict, *, base: str | Path = "measurements", force: bool = False) -> Path:
    """Write a measurement record to measurements/<label>-<process>.json (slugged). Returns the
    path. **Refuses to overwrite an existing record that already holds real measured values**
    unless ``force=True`` — re-capturing a prediction must never silently erase the real
    fabricated-part data the scaffold exists to preserve (reviewer High).

    The overwrite guard checks the top-level ``measured`` block AND every schema-v3 ``coupon``
    measurement slot (stops, gaps, tap test) via `record_has_measured_data` (Codex H1) — a
    kit regenerated without ``force`` used to silently replace completed coupon measurements
    because the old check only looked at top-level ``measured``.

    The on-disk copy is sanitized to strict JSON via `sanitize_record_for_json` (Codex M3) —
    the `record` argument passed in is never mutated, so callers that keep rendering from their
    own in-memory copy (e.g. a human-readable protocol doc that wants to print "∞" instead of a
    bare null) are unaffected."""
    d = _records_dir(base)
    d.mkdir(parents=True, exist_ok=True)
    path = record_path(record.get("label", "flexure"), record.get("process", "proc"), base)
    if path.exists() and not force:
        has_measured = False
        try:
            existing = json.loads(path.read_text())
            has_measured = record_has_measured_data(existing)
        except (json.JSONDecodeError, OSError):
            has_measured = False   # unreadable existing file → fine to overwrite
        # raise OUTSIDE the try: FileExistsError is itself an OSError subclass and would be
        # swallowed by the except above.
        if has_measured:
            raise FileExistsError(
                f"{path} already holds measured data; pass force=True to overwrite")
    path.write_text(json.dumps(sanitize_record_for_json(record), indent=2, allow_nan=False))
    return path


def load_records(base: str | Path = "measurements") -> list[dict]:
    """Load all measurement records from the dir (empty list if none)."""
    d = _records_dir(base)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        try:
            out.append(json.loads(f.read_text()))
        except Exception:  # noqa: BLE001 — skip a malformed file
            continue
    return out


def _is_real(v: Any) -> bool:
    # FINITE numbers only — NaN/inf must not count as measured calibration data (reviewer
    # Medium); capture_prediction can set fatigue_life_cycles=inf, which must be excluded.
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def record_has_measured_data(record: dict) -> bool:
    """True if `record` holds ANY real (finite, non-bool) measured value, anywhere the
    protocol can write one (Codex H1). `save_record`'s overwrite guard used to check only the
    top-level ``measured`` dict, but the schema-v3 coupon protocol records real data in THREE
    other places: `coupon.stops[*].measured_*` (push/pull forces + return readings),
    `coupon.measured_gap_push_mm` / `measured_gap_pull_mm`, and
    `coupon.tap_test.measured_hz[*]`. A kit regenerated without ``force`` after only ONE of
    those fields had been filled in must still be refused — this function is the single
    source of truth for "does this record already hold real measured data" that
    `save_record` (and any future caller with the same concern) can call."""
    if any(_is_real(v) for v in (record.get("measured") or {}).values()):
        return True
    coupon = record.get("coupon")
    if not isinstance(coupon, dict):
        return False
    for stop in coupon.get("stops") or []:
        if not isinstance(stop, dict):
            continue
        if any(_is_real(v) for k, v in stop.items() if k.startswith("measured_")):
            return True
    if _is_real(coupon.get("measured_gap_push_mm")) or _is_real(coupon.get("measured_gap_pull_mm")):
        return True
    tap = coupon.get("tap_test")
    if isinstance(tap, dict) and any(_is_real(v) for v in (tap.get("measured_hz") or {}).values()):
        return True
    return False


def attach_coupon_block(record: dict, *, gauge: dict, rated_deflection_mm: float,
                        k_travel_n_per_mm: float, shims_mm: tuple[float, ...],
                        stiffness_map: dict, predicted_ratio: float | None = None) -> dict:
    """Attach the schema-v3 ``coupon`` block (gauge-sized calibration coupon record) to
    `record` IN PLACE, bump `record["schema_version"]` to 3, and return `record`.

    `stops` walks the hard-stop shim ladder from no shim (full rated deflection) up
    through each declared shim thickness (thicker shim -> the stop hits sooner -> less
    deflection): `deflection_mm = rated_deflection_mm - shim_mm`, `predicted_force_n =
    k_travel_n_per_mm * deflection_mm`. Every ``measured_*`` field starts `None` — this
    function invents no measured data, exactly like `capture_prediction`'s `measured` half.

    `predicted_ratio` (a reduction/amplification ratio, e.g. from
    `precision.precision_report(...).reduction_ratio`) is optional — when given (and
    non-zero), each stop also gets `predicted_output_mm = deflection_mm / predicted_ratio`
    (the output-stage motion this coupon's kinematics predict for that input deflection) and
    an empty `measured_output_mm` slot for a human to fill from an indicator/LVDT reading on
    the output stage (see `output_ratio_fit`). `predicted_ratio` itself is stamped on the
    coupon block so a downstream consumer (`calibration_summary`) can pair it with the
    fitted measured ratio without re-deriving it. `None` (the default, and the fallback when
    `predicted_ratio` is zero) leaves both fields `None` — fail-soft, never invented.

    `tap_test.predicted_hz` starts empty (`{}`); callers with a modal/out-of-plane
    prediction available (e.g. `write_kit`, which already has `capture_prediction`'s
    `predicted` dict in hand) fill it in afterward — this function has no access to
    that prediction itself, only to the coupon geometry inputs."""
    d = float(rated_deflection_mm)
    k = float(k_travel_n_per_mm)
    ratio = float(predicted_ratio) if _is_real(predicted_ratio) and predicted_ratio else None

    def _predicted_output(deflection_mm: float) -> float | None:
        return deflection_mm / ratio if ratio else None

    stops = [
        {
            "shim_mm": float(s),
            "deflection_mm": d - float(s),
            "predicted_force_n": k * (d - float(s)),
            "predicted_output_mm": _predicted_output(d - float(s)),
            "measured_push_n": None,
            "measured_pull_n": None,
            # v3.1 (Codex H2): push and pull each get their OWN return-reading field —
            # a single shared `measured_return_n` cannot record both directions' returns for
            # the same stop, since a real protocol run measures both.
            "measured_push_return_n": None,
            "measured_pull_return_n": None,
            # v3.2: the output-stage reading, independent of the push/pull force readings —
            # see `predicted_ratio` above.
            "measured_output_mm": None,
        }
        for s in (0.0, *shims_mm)
    ]
    record["coupon"] = {
        "gauge": {
            "name": gauge.get("name"),
            "full_scale_n": gauge.get("full_scale_n"),
            "resolution_n": gauge.get("resolution_n"),
            "thread": gauge.get("thread"),
        },
        "rated_deflection_mm": d,
        "k_travel_predicted_n_per_mm": k,
        "predicted_ratio": ratio,
        "stops": stops,
        "measured_gap_push_mm": None,
        "measured_gap_pull_mm": None,
        # M3: the unloaded indicator reading, recorded once per series so `output_ratio_fit`
        # can subtract it as a baseline before fitting — never invented (starts null like
        # every other measured_* field).
        "indicator_zero_mm": None,
        "tap_test": {
            "predicted_hz": {},
            "measured_hz": {"x": None, "y": None, "z": None},
        },
        "stiffness_map_predicted": dict(stiffness_map),
        "fidelity": "beam-linear-isotropic",
    }
    record["schema_version"] = 3
    return record


def attach_screw_coupon_block(record: dict, *, screw: dict, rated_deflection_mm: float,
                              stiffness_map: dict,
                              predicted_ratio: float | None = None) -> dict:
    """Attach the schema-v3 ``coupon`` block for the DISPLAY (hand-screw-driven) variant to
    `record` IN PLACE, bump `record["schema_version"]` to 3, and return `record`.

    Unlike `attach_coupon_block` (gauge variant: a shim ladder of PUSH/PULL FORCE stops),
    this coupon has no force gauge at all — the input is set by counting screw turns, so
    `stops` is a ladder of quarter-turn steps from one quarter turn up to (and including)
    `rated_deflection_mm / screw["pitch_mm"]` turns: `deflection_mm = turns * pitch_mm`. There
    are no `measured_push_n` / `measured_pull_n` / `*_return_n` fields (no force gauge reads
    them) — only `predicted_output_mm` / `measured_output_mm`, exactly like the gauge
    variant's output-reading fields, computed the same fail-soft way (`None` when
    `predicted_ratio` is `None` or zero).

    `record["coupon"]["gauge"]` is `None` — there is no gauge in this variant."""
    d = float(rated_deflection_mm)
    pitch = float(screw["pitch_mm"])
    ratio = float(predicted_ratio) if _is_real(predicted_ratio) and predicted_ratio else None
    quarter = 0.25
    max_turns = d / pitch if pitch else 0.0
    n_steps = max(1, round(max_turns / quarter)) if max_turns > 0 else 0
    stops = []
    for i in range(1, n_steps + 1):
        turns = quarter * i
        deflection = turns * pitch
        stops.append({
            "turns": turns,
            "deflection_mm": deflection,
            "predicted_output_mm": (deflection / ratio) if ratio else None,
            "measured_output_mm": None,
        })
    record["coupon"] = {
        "gauge": None,
        "rated_deflection_mm": d,
        "screw": {"thread": screw.get("thread"), "pitch_mm": pitch},
        "predicted_ratio": ratio,
        "stops": stops,
        # M3: see attach_coupon_block's identical field — the display variant's stops have
        # no shim/gap concept (turns * pitch_mm IS the input), but the indicator baseline
        # still applies to measured_output_mm the same way.
        "indicator_zero_mm": None,
        "stiffness_map_predicted": dict(stiffness_map),
        "fidelity": "beam-linear-isotropic",
    }
    record["schema_version"] = 3
    return record


def output_ratio_fit_detail(record: dict) -> dict[str, Any]:
    """Least-squares slope-through-the-origin fit of EFFECTIVE input deflection vs the
    human-measured output reading (`measured_output_mm`) over `record["coupon"]["stops"]`
    — the output-side analogue of `stop_force_fit` (Codex M3).

    Per stop, the effective input is the SAME quantity `stop_force_fit` uses for its push
    side: `coupon["measured_gap_push_mm"] - stop["shim_mm"]` when `measured_gap_push_mm` is a
    real (finite, non-bool) number, else the nominal `deflection_mm`. The display variant's
    screw-turn stops have no shim/gap concept at all (`turns * pitch_mm` IS the input, exactly)
    so they always fall through to nominal `deflection_mm` — `measured_gap_push_mm` is simply
    absent from that coupon block.

    Before fitting, a recorded baseline `coupon["indicator_zero_mm"]` (the unloaded indicator
    reading — `None`/absent defaults to 0.0) is subtracted from every `measured_output_mm`, so
    an indicator that wasn't already reading exactly zero at rest doesn't bias the fitted
    ratio.

    Returns ``{"ratio": float|None, "n": int, "used_measured_gaps": bool,
    "baseline_mm": float}``. ``ratio`` is the MEASURED reduction ratio, ``1 / slope`` (slope =
    output/input; ratio = input/output, matching `precision.precision_report`'s
    `reduction_ratio` convention) — `None` if fewer than 2 stops carry a real
    `measured_output_mm` (a slope-through-origin fit needs >= 2 points, and a fitted zero slope
    has no finite ratio)."""
    result: dict[str, Any] = {
        "ratio": None, "n": 0, "used_measured_gaps": False, "baseline_mm": 0.0,
    }
    coupon = record.get("coupon")
    if not isinstance(coupon, dict):
        return result

    baseline_raw = coupon.get("indicator_zero_mm")
    baseline = float(baseline_raw) if _is_real(baseline_raw) else 0.0
    result["baseline_mm"] = baseline

    gap = coupon.get("measured_gap_push_mm")
    use_gap = _is_real(gap)
    result["used_measured_gaps"] = use_gap

    pts: list[tuple[float, float]] = []
    for s in coupon.get("stops") or []:
        if not isinstance(s, dict):
            continue
        y = s.get("measured_output_mm")
        if not _is_real(y):
            continue
        shim = s.get("shim_mm")
        if use_gap and _is_real(shim):
            x = float(gap) - float(shim)
        else:
            d = s.get("deflection_mm")
            if not _is_real(d):
                continue
            x = float(d)
        pts.append((x, float(y) - baseline))
    result["n"] = len(pts)
    if len(pts) < 2:
        return result
    num = sum(x * y for x, y in pts)
    den = sum(x * x for x, y in pts)
    if den <= 0:
        return result
    slope = num / den
    if slope == 0:
        return result
    result["ratio"] = 1.0 / slope
    return result


def output_ratio_fit(record: dict) -> float | None:
    """Thin float-returning wrapper over `output_ratio_fit_detail` (Codex M3), kept for
    backward compatibility with existing callers/tests that expect a bare float|None."""
    return output_ratio_fit_detail(record)["ratio"]


def stop_force_fit(record: dict) -> dict[str, Any]:
    """Least-squares push/pull stiffness fit THROUGH THE ORIGIN over the coupon's hard-stop
    ladder (`record["coupon"]["stops"]`) — replaces the single-sided `stop_force_stiffness`
    (Codex H2): the old fit used the NOMINAL `deflection_mm` unconditionally and ignored every
    pull reading, discarding exactly the measurements (`measured_gap_push_mm` /
    `measured_gap_pull_mm`, `measured_pull_n`) the protocol asks the operator to record to make
    the fit accurate.

    For each side ("push" / "pull"), a stop's x-value is:
    - `coupon["measured_gap_<side>_mm"] - stop["shim_mm"]` — the REAL physical deflection at
      that stop, given the printed gap — when that gap is a real (finite, non-bool) number; OR
    - the nominal `deflection_mm` (`rated_deflection_mm - shim_mm`) otherwise.

    Only stops whose `measured_<side>_n` is real contribute to that side. Slope =
    sum(x*F) / sum(x**2) (closed-form least-squares line through the origin). Fewer than 2
    usable points on a side -> that side's fit is None: you cannot fit a slope-through-origin
    from a single point, and a fabricated 1-point "fit" would be misleading. `combined` pools
    BOTH sides' (x, F) points into one fit (still needs >=2 points total, which push+pull
    together can clear even when neither side alone does).

    Returns {"push": float|None, "pull": float|None, "combined": float|None,
             "n_push": int, "n_pull": int,
             "used_measured_gap_push": bool, "used_measured_gap_pull": bool}."""
    result: dict[str, Any] = {
        "push": None, "pull": None, "combined": None,
        "n_push": 0, "n_pull": 0,
        "used_measured_gap_push": False, "used_measured_gap_pull": False,
    }
    coupon = record.get("coupon")
    if not isinstance(coupon, dict):
        return result
    stops = coupon.get("stops") or []

    def _side_points(force_key: str, gap: Any) -> tuple[list[tuple[float, float]], bool]:
        use_gap = _is_real(gap)
        pts: list[tuple[float, float]] = []
        for s in stops:
            if not isinstance(s, dict):
                continue
            f = s.get(force_key)
            if not _is_real(f):
                continue
            shim = s.get("shim_mm")
            if use_gap and _is_real(shim):
                x = float(gap) - float(shim)
            else:
                d = s.get("deflection_mm")
                if not _is_real(d):
                    continue
                x = float(d)
            pts.append((x, float(f)))
        return pts, use_gap

    def _fit(pts: list[tuple[float, float]]) -> float | None:
        if len(pts) < 2:
            return None
        num = sum(x * f for x, f in pts)
        den = sum(x * x for x, f in pts)
        if den <= 0:
            return None
        return num / den

    push_pts, used_push = _side_points("measured_push_n", coupon.get("measured_gap_push_mm"))
    pull_pts, used_pull = _side_points("measured_pull_n", coupon.get("measured_gap_pull_mm"))
    result["n_push"], result["n_pull"] = len(push_pts), len(pull_pts)
    result["used_measured_gap_push"], result["used_measured_gap_pull"] = used_push, used_pull
    result["push"] = _fit(push_pts)
    result["pull"] = _fit(pull_pts)
    result["combined"] = _fit(push_pts + pull_pts)
    return result


def stop_force_stiffness(record: dict, side: str = "push") -> float | None:
    """Thin wrapper over `stop_force_fit` for callers that just want one side's fitted slope
    (`side` in {"push", "pull", "combined"}); kept for backward compatibility (existing
    callers/tests expect a bare float|None for push data)."""
    return stop_force_fit(record).get(side)


def calibration_summary(records: list[dict]) -> dict[str, Any]:
    """Predicted-vs-measured deltas per metric over the records that HAVE measured values.

    Returns {"n_records": int, "n_with_measured": int, "by_metric": {metric: {n, mean_ratio,
    mean_pct_error}}, "note": ...}. Only records whose `measured[metric]` is a real number
    contribute — predicted-only records (the default) are counted but contribute no delta, so
    the summary is honest about how little real data exists yet.

    Records that carry a `coupon` block (schema v3) with a fitted `stop_force_fit` combined
    (push+pull pooled) stiffness contribute an EXTRA `(k_travel_predicted_n_per_mm, fitted_k)`
    pair under the existing `input_stiffness_n_per_mm` metric (alongside — not instead of —
    any linear-solve `predicted`/`measured` pair the record might also carry for that same
    key), and count that record as measured even if it has no `predicted`/`measured` dicts at
    all. Records with no `coupon` block behave exactly as before (unaffected).

    Similarly, a `coupon` block with a real `predicted_ratio` and a fitted `output_ratio_fit`
    (>= 2 stops with `measured_output_mm`) contributes an EXTRA `(predicted_ratio,
    measured_ratio)` pair under `reduction_ratio` — UNLESS the record already carries a plain
    `measured["reduction_ratio"]` (a real number), in which case the coupon-derived pair is
    skipped so the metric isn't double-counted from two different sources for the same
    record."""
    by_metric: dict[str, list[tuple[float, float]]] = {k: [] for k, _ in PREDICTED_METRICS}
    n_with = 0
    for r in records:
        pred, meas = r.get("predicted", {}), r.get("measured", {})
        has_any = False
        coupon = r.get("coupon")
        if isinstance(coupon, dict):
            k_meas = stop_force_fit(r)["combined"]
            k_pred = coupon.get("k_travel_predicted_n_per_mm")
            if _is_real(k_meas) and _is_real(k_pred) and k_pred != 0:
                by_metric["input_stiffness_n_per_mm"].append((float(k_pred), float(k_meas)))
                has_any = True
            if not _is_real(meas.get("reduction_ratio")):
                ratio_pred = coupon.get("predicted_ratio")
                ratio_meas = output_ratio_fit(r)
                if _is_real(ratio_pred) and _is_real(ratio_meas) and ratio_pred != 0:
                    by_metric["reduction_ratio"].append((float(ratio_pred), float(ratio_meas)))
                    has_any = True
        for k, _ in PREDICTED_METRICS:
            p, m = pred.get(k), meas.get(k)
            if _is_real(p) and _is_real(m) and p != 0:
                by_metric[k].append((float(p), float(m)))
                has_any = True
        if has_any:
            n_with += 1
    out_metrics = {}
    for k, pairs in by_metric.items():
        if not pairs:
            continue
        ratios = [m / p for p, m in pairs]
        pct_err = [100.0 * (m - p) / p for p, m in pairs]
        out_metrics[k] = {
            "n": len(pairs),
            "mean_measured_over_predicted": sum(ratios) / len(ratios),
            "mean_pct_error": sum(pct_err) / len(pct_err),
        }
    return {
        "n_records": len(records),
        "n_with_measured": n_with,
        "by_metric": out_metrics,
        "note": ("no measured data yet — log real fabricated-part measurements to populate"
                 if n_with == 0 else f"{n_with} record(s) with measured data"),
    }
