"""Regression for the sim-to-real measurement-capture scaffold (``builder/measurements.py``).

The scaffold preps the calibration loop (#2) — pure schema + I/O + delta, with NO fabricated
data. These tests pin: a prediction snapshot is captured with an EMPTY measured half; the delta
summary contributes only from records that have REAL measured values; round-trip save/load.
The calibration step itself is parked (needs the user to fabricate + measure parts).
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.dynamics_fatigue import resonance_hz
from flexure_designer_gen3.builder.measurements import (
    PREDICTED_METRICS, calibration_summary, capture_prediction, load_records, record_path,
    save_record,
)


def test_capture_prediction_has_predicted_and_empty_measured():
    """A captured record has the predicted metrics populated and the measured half EMPTY
    (no fabrication) — the human fills measured after building the real part."""
    rec = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm")
    assert rec["kind"] == "flexure_measurement_record"
    # at least ratio + resonance predicted
    assert rec["predicted"]["reduction_ratio"] is not None
    assert rec["predicted"]["resonance_hz"] is not None
    # measured is entirely empty — nothing invented
    assert set(rec["measured"]) == {k for k, _ in PREDICTED_METRICS}
    assert all(v is None for v in rec["measured"].values())


def test_calibration_summary_ignores_predicted_only_records():
    """With only predicted-half records, the summary reports zero measured data and no deltas —
    it never treats a prediction as a measurement."""
    recs = [capture_prediction(get_builder("fact_y_guide")({}), "wire_edm")]
    s = calibration_summary(recs)
    assert s["n_records"] == 1
    assert s["n_with_measured"] == 0
    assert s["by_metric"] == {}
    assert "no measured data" in s["note"]


def test_calibration_summary_computes_deltas_from_real_measured():
    """When a record HAS measured values, the summary computes the predicted-vs-measured delta
    (measured/predicted ratio + % error) for that metric only."""
    rec = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm")
    rec["predicted"]["resonance_hz"] = 40.0
    rec["measured"]["resonance_hz"] = 34.0      # a (hypothetical) measured value supplied by a human
    s = calibration_summary([rec])
    assert s["n_with_measured"] == 1
    m = s["by_metric"]["resonance_hz"]
    assert m["n"] == 1
    assert math.isclose(m["mean_measured_over_predicted"], 34.0 / 40.0, rel_tol=1e-9)
    assert math.isclose(m["mean_pct_error"], -15.0, rel_tol=1e-9)


def test_save_load_round_trip(tmp_path):
    rec = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm", label="probe")
    p = save_record(rec, base=tmp_path)
    assert p.exists()
    loaded = load_records(base=tmp_path)
    assert len(loaded) == 1
    assert loaded[0]["label"] == "probe"
    assert all(v is None for v in loaded[0]["measured"].values())


def test_load_records_empty_when_no_dir(tmp_path):
    assert load_records(base=tmp_path / "does_not_exist") == []


def test_save_refuses_to_overwrite_measured_data(tmp_path):
    """save_record must NOT silently erase real measured data on a re-capture (reviewer High):
    it raises without force, and force=True is required to overwrite."""
    import pytest
    rec = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm", label="probe")
    rec["measured"]["resonance_hz"] = 34.0          # a real measured value
    save_record(rec, base=tmp_path)
    fresh = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm", label="probe")
    with pytest.raises(FileExistsError):
        save_record(fresh, base=tmp_path)           # would erase the measured value
    # the on-disk measured value is preserved
    assert load_records(base=tmp_path)[0]["measured"]["resonance_hz"] == 34.0
    # force=True allows the overwrite
    save_record(fresh, base=tmp_path, force=True)
    assert load_records(base=tmp_path)[0]["measured"]["resonance_hz"] is None


def test_save_refuses_to_overwrite_when_only_a_coupon_stop_is_measured(tmp_path):
    """Codex H1: the overwrite guard must also protect schema-v3 coupon data — a record whose
    ONLY real measured value lives in one stop's `measured_push_n` (not the top-level
    `measured` block) must still be refused without force=True, and `record_has_measured_data`
    must report it as measured."""
    from flexure_designer_gen3.builder.measurements import attach_coupon_block, record_has_measured_data

    rec = capture_prediction(get_builder("fact_y_guide")({}), "fdm", label="coupon_probe")
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={})
    assert record_has_measured_data(rec) is False

    rec["coupon"]["stops"][0]["measured_push_n"] = 6.9
    assert record_has_measured_data(rec) is True

    save_record(rec, base=tmp_path)
    fresh = capture_prediction(get_builder("fact_y_guide")({}), "fdm", label="coupon_probe")
    with pytest.raises(FileExistsError):
        save_record(fresh, base=tmp_path)              # would erase the measured stop
    assert load_records(base=tmp_path)[0]["coupon"]["stops"][0]["measured_push_n"] == 6.9
    save_record(fresh, base=tmp_path, force=True)       # force=True allows the overwrite
    assert load_records(base=tmp_path)[0].get("coupon") is None


def test_non_finite_measured_excluded(tmp_path):
    """NaN / inf measured values are NOT counted as real calibration data (reviewer Medium)."""
    rec = capture_prediction(get_builder("fact_y_guide")({}), "wire_edm")
    rec["predicted"]["resonance_hz"] = 40.0
    for bad in (float("nan"), float("inf")):
        rec["measured"]["resonance_hz"] = bad
        s = calibration_summary([rec])
        assert s["n_with_measured"] == 0
        assert s["by_metric"] == {}


def test_capture_prediction_v2_has_stiffness_and_oop():
    comp = get_builder("fact_y_guide")({})
    rec = capture_prediction(comp, process="fdm", label="v2test")
    assert rec["schema_version"] == 2
    assert rec["material"]
    assert rec["density_kg_m3"] > 0
    for key in ("input_stiffness_n_per_mm", "oop_stiffness_n_per_mm",
                "oop_min_mode_hz"):
        assert key in rec["predicted"]
        assert key in rec["measured"] and rec["measured"][key] is None
    assert rec["predicted"]["input_stiffness_n_per_mm"] > 0


def test_calibration_summary_accepts_v1_records():
    v1 = {"schema_version": 1, "kind": "flexure_measurement_record",
          "label": "old", "process": "wire_edm",
          "predicted": {"resonance_hz": 40.0},
          "measured": {"resonance_hz": 34.0}}
    s = calibration_summary([v1])
    assert s["n_with_measured"] == 1
    assert s["by_metric"]["resonance_hz"]["mean_pct_error"] == pytest.approx(-15.0)


def test_capture_prediction_has_resonance_added_mass_hz():
    """Codex M4: the added-mass pluck-test prediction gets its own schema slot instead of
    living only in scripts/make_first_part_kit.py's ad-hoc facts dict."""
    comp = get_builder("fact_y_guide")({})
    rec = capture_prediction(comp, process="fdm", label="added_mass_probe")
    assert "resonance_added_mass_hz" in dict(PREDICTED_METRICS)
    assert rec["predicted"]["resonance_added_mass_hz"] is not None
    assert rec["predicted"]["resonance_added_mass_hz"] > 0
    assert rec["measured"]["resonance_added_mass_hz"] is None
    assert rec["added_mass_probe_kg"] == pytest.approx(0.05)
    # a heavier probe mass must lower the added-mass resonance further.
    rec_heavy = capture_prediction(comp, process="fdm", label="added_mass_probe",
                                   added_mass_probe_kg=0.5)
    assert rec_heavy["predicted"]["resonance_added_mass_hz"] < rec["predicted"]["resonance_added_mass_hz"]


def test_save_record_writes_strict_json_and_nulls_infinite_fatigue_with_note(tmp_path):
    """Codex M3: save_record's on-disk copy must round-trip through strict JSON
    (allow_nan=False) -- a predicted infinite fatigue_life_cycles (the NORMAL result for a
    below-endurance-limit design) is stored as null, with an explanatory note appended, and
    the CALLER's in-memory record is left untouched (so e.g. a human-readable report can still
    render "predicted infinite" from the original dict)."""
    rec = capture_prediction(get_builder("fact_y_guide")({}), "fdm", label="strict_json_probe")
    rec["predicted"]["fatigue_life_cycles"] = float("inf")
    rec["notes"] = ""

    path = save_record(rec, base=tmp_path)
    raw = path.read_text()
    assert "Infinity" not in raw and "NaN" not in raw
    import json as _json
    on_disk = _json.loads(raw)  # stdlib json.loads accepts bare Infinity by default --
    # the assertion above (raw text) is the real strict-JSON check; this just confirms shape.
    assert on_disk["predicted"]["fatigue_life_cycles"] is None
    assert "stored as null for strict JSON" in on_disk["notes"]

    # the caller's ORIGINAL in-memory dict must be unaffected (save_record must not mutate it).
    assert rec["predicted"]["fatigue_life_cycles"] == float("inf")
    assert rec["notes"] == ""


def test_record_path_matches_save_record_slug(tmp_path):
    """Codex H2: record_path must compute the exact path save_record writes to, so callers
    (server capture route, kit generator) can check existence without duplicating slug logic."""
    rec = capture_prediction(get_builder("fact_y_guide")({}), "fdm", label="path_probe")
    saved = save_record(rec, base=tmp_path)
    assert record_path("path_probe", "fdm", tmp_path) == saved


def test_output_ratio_fit_recovers_the_ratio():
    """Codex reducer-R3: `output_ratio_fit` recovers the measured reduction ratio from a
    least-squares slope-through-the-origin fit of input deflection vs measured output
    deflection, and `calibration_summary` folds the (predicted_ratio, measured_ratio) pair
    into the `reduction_ratio` metric — built via `attach_coupon_block` + manual stops (no
    need for a full `write_kit` run)."""
    from flexure_designer_gen3.builder.measurements import attach_coupon_block, output_ratio_fit

    rec = {"predicted": {}, "measured": {}}
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={}, predicted_ratio=14.8)

    for s in rec["coupon"]["stops"]:
        s["measured_output_mm"] = s["deflection_mm"] / 15.0

    ratio = output_ratio_fit(rec)
    assert ratio == pytest.approx(15.0)

    summ = calibration_summary([rec])
    assert summ["by_metric"]["reduction_ratio"]["n"] == 1
    pair = summ["by_metric"]["reduction_ratio"]
    assert pair["mean_measured_over_predicted"] == pytest.approx(15.0 / 14.8)


def test_output_ratio_fit_uses_measured_gap_and_baseline():
    """M3: `output_ratio_fit` must use the SAME effective input as `stop_force_fit`
    (`measured_gap_push_mm - shim_mm` when a real `measured_gap_push_mm` is on record,
    nominal `deflection_mm` otherwise) and must subtract a recorded `coupon.indicator_zero_mm`
    baseline from every `measured_output_mm` before fitting. `output_ratio_fit_detail` exposes
    the full `{"ratio", "n", "used_measured_gaps", "baseline_mm"}` result; `output_ratio_fit`
    stays a float|None wrapper over it for backward compatibility.

    Chosen so the baseline-corrected points are EXACTLY proportional to the measured-gap
    effective input (slope 0.05 -> ratio 20.0 to the last bit), so a naive fit using the
    NOMINAL deflection_mm (2.0 / 1.0) or the un-baselined raw measured_output_mm would recover
    a different, wrong ratio -- this test only passes once both fixes are wired in together."""
    from flexure_designer_gen3.builder.measurements import output_ratio_fit, output_ratio_fit_detail

    rec = {
        "predicted": {}, "measured": {},
        "coupon": {
            "indicator_zero_mm": 0.01,
            "measured_gap_push_mm": 2.2,
            "measured_gap_pull_mm": None,
            "stops": [
                {"shim_mm": 0.0, "deflection_mm": 2.0, "measured_output_mm": 0.12},
                {"shim_mm": 1.0, "deflection_mm": 1.0, "measured_output_mm": 0.07},
            ],
        },
    }

    detail = output_ratio_fit_detail(rec)
    assert detail["used_measured_gaps"] is True
    assert detail["baseline_mm"] == pytest.approx(0.01)
    assert detail["n"] == 2
    assert detail["ratio"] == pytest.approx(20.0, rel=1e-6)

    # backward-compatible float wrapper
    assert output_ratio_fit(rec) == pytest.approx(20.0, rel=1e-6)


def test_output_ratio_fit_detail_falls_back_to_nominal_deflection_with_zero_baseline():
    """No `measured_gap_push_mm` / `indicator_zero_mm` on record -> `output_ratio_fit_detail`
    behaves exactly as the pre-M3 `output_ratio_fit` did: nominal `deflection_mm`, zero
    baseline, `used_measured_gaps` False."""
    from flexure_designer_gen3.builder.measurements import attach_coupon_block, output_ratio_fit_detail

    rec = {"predicted": {}, "measured": {}}
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={}, predicted_ratio=14.8)
    assert rec["coupon"]["indicator_zero_mm"] is None

    for s in rec["coupon"]["stops"]:
        s["measured_output_mm"] = s["deflection_mm"] / 15.0

    detail = output_ratio_fit_detail(rec)
    assert detail["used_measured_gaps"] is False
    assert detail["baseline_mm"] == pytest.approx(0.0)
    assert detail["ratio"] == pytest.approx(15.0)


def test_output_ratio_fit_none_below_two_points():
    from flexure_designer_gen3.builder.measurements import attach_coupon_block, output_ratio_fit

    rec = {"predicted": {}, "measured": {}}
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={}, predicted_ratio=14.8)
    assert output_ratio_fit(rec) is None
    rec["coupon"]["stops"][0]["measured_output_mm"] = 0.13
    assert output_ratio_fit(rec) is None  # still only 1 point


def test_calibration_summary_skips_coupon_ratio_when_plain_measured_present():
    """No double count: if the record ALSO carries a plain measured['reduction_ratio'], the
    coupon-derived pair must not add a second entry for the same record."""
    from flexure_designer_gen3.builder.measurements import attach_coupon_block

    rec = {"predicted": {"reduction_ratio": 14.8}, "measured": {"reduction_ratio": 15.1}}
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={}, predicted_ratio=14.8)
    for s in rec["coupon"]["stops"]:
        s["measured_output_mm"] = s["deflection_mm"] / 15.0

    summ = calibration_summary([rec])
    assert summ["by_metric"]["reduction_ratio"]["n"] == 1


def test_resonance_hz_density_kwarg_changes_result():
    comp = get_builder("fact_y_guide")({})
    f_steel = resonance_hz(comp, payload_kg=0.0, density_kg_m3=7850.0)
    f_pla = resonance_hz(comp, payload_kg=0.0, density_kg_m3=1240.0)
    assert f_steel and f_pla and f_pla > f_steel  # lighter → higher f
