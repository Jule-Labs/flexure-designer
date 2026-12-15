"""Regression for actuator/sensor co-design — the drive-train compatibility check
(``builder/drivetrain.py``).

The engine characterizes a flexure at its ports (ratio / peak drive force / strokes /
stiffness / resonance), inverts that into the minimum actuator+sensor envelope the flexure
demands, matches it against a representative catalog, and — given a chosen actuator/sensor —
scores force/stroke/resolution/range/bandwidth into a pass/warn/fail verdict.

These tests pin the contracts: the port comes from real machinery (real builders), the
ratio-direction math is correct (a 100:1 reducer turns a 1 um actuator step into a 10 nm
output step — the WLI case), the verdict rolls up honestly, fail-closed on no input/output,
and the endpoint round-trips. Catalog specs are REPRESENTATIVE archetypes (asserted present,
not validated as datasheet truth).

Design + decisions: D6 in docs/experiments/2026-06-19-tool-maturation-overnight-plan.md.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
from flexure_designer_gen3.builder.composition import (
    composition_from_dict, composition_to_dict,
)
from flexure_designer_gen3.builder.drivetrain import (
    ACTUATOR_CATALOG, SENSOR_CATALOG, _catalog_matches, _required_envelope, _rollup,
    _score_actuator, _score_sensor, drivetrain_report,
)


# --- a synthetic 100:1 reducer port, for deterministic ratio-direction math (no FE needed) ---
def _reducer_port(ratio=100.0, peak_force=8.0, in_stroke=5.0):
    return {
        "reduction_ratio": ratio, "is_reducer": ratio >= 1.0,
        "peak_input_force_n": peak_force, "input_stroke_mm": in_stroke,
        "output_stroke_mm": in_stroke / ratio, "input_stiffness_n_per_mm": peak_force / in_stroke,
        "resonance_hz": 120.0, "force_source": "arc-length",
    }


def test_port_comes_from_real_machinery():
    """A real single-input flexure yields a finite ratio, a positive peak drive force from the
    arc-length path, and finite strokes — the inputs the co-design needs."""
    r = drivetrain_report(get_builder("fact_y_guide")({}))
    assert r["ok"] is True
    p = r["port"]
    assert p["reduction_ratio"] > 0 and math.isfinite(p["reduction_ratio"])
    assert p["peak_input_force_n"] is not None and p["peak_input_force_n"] > 0
    assert p["force_source"] in ("arc-length", "linear")
    assert p["input_stroke_mm"] is not None and p["output_stroke_mm"] is not None


def test_required_envelope_inverts_the_port():
    """The inverted envelope demands actuator force WITH the safety margin, the input stroke,
    and (for a 100:1 reducer + 10 nm output target) a 1 um actuator step + 10 nm sensor res."""
    port = _reducer_port()
    env = _required_envelope(port, {"req_output_resolution_mm": 1.0e-5}, safety_factor=1.5)
    assert math.isclose(env["actuator_force_n"], 8.0 * 1.5)        # peak * margin
    assert math.isclose(env["actuator_stroke_mm"], 5.0)
    # a_step <= req_out * ratio = 1e-5 * 100 = 1e-3 mm (1 um) for 10 nm output
    assert math.isclose(env["actuator_resolution_mm"], 1.0e-3)
    assert math.isclose(env["sensor_range_mm"], 5.0 / 100.0)       # output stroke
    assert math.isclose(env["sensor_resolution_mm"], 1.0e-5)


def test_resolution_check_propagates_through_ratio():
    """A 1 um actuator step through a 100:1 reducer lands a 10 nm output step → meets a 10 nm
    target (pass), but a 5 nm target it cannot meet (fail)."""
    port = _reducer_port()
    act = {"max_force_n": 50, "max_stroke_mm": 25, "resolution_mm": 1.0e-3}   # 1 um step
    c_pass = _score_actuator(port, act, {}, {"req_output_resolution_mm": 1.0e-5}, 1.5)
    assert c_pass["resolution"]["status"] == "pass"
    assert math.isclose(c_pass["resolution"]["achieved_output_resolution_mm"], 1.0e-5)
    # a 2 nm target: achieved 10 nm is 5x too coarse → past the warn band → fail
    c_fail = _score_actuator(port, act, {}, {"req_output_resolution_mm": 2.0e-6}, 1.5)
    assert c_fail["resolution"]["status"] == "fail"


def test_force_check_uses_the_safety_factor():
    """force pass requires margin over peak; within [peak, margin*peak) is warn; below is fail."""
    port = _reducer_port(peak_force=10.0)
    # 16 N >= 1.5*10 = 15 → pass
    assert _score_actuator(port, {"max_force_n": 16.0}, {}, {}, 1.5)["force"]["status"] == "pass"
    # 12 N: >= peak (10) but < 15 → warn
    assert _score_actuator(port, {"max_force_n": 12.0}, {}, {}, 1.5)["force"]["status"] == "warn"
    # 8 N < peak → fail
    assert _score_actuator(port, {"max_force_n": 8.0}, {}, {}, 1.5)["force"]["status"] == "fail"


def test_sensor_checks_range_and_resolution():
    """sensor range must cover the output stroke; sensor resolution must be <= the target."""
    port = _reducer_port()                       # output stroke = 0.05 mm
    ok = _score_sensor(port, {"range_mm": 0.5, "resolution_mm": 5e-8},
                       {"req_output_resolution_mm": 1e-5})
    assert ok["sensor_range"]["status"] == "pass"
    assert ok["sensor_resolution"]["status"] == "pass"
    bad = _score_sensor(port, {"range_mm": 0.01, "resolution_mm": 1e-4},
                        {"req_output_resolution_mm": 1e-5})
    assert bad["sensor_range"]["status"] == "fail"          # 0.01 < 0.05
    assert bad["sensor_resolution"]["status"] == "fail"     # 1e-4 > 1e-5 (>2x)


def test_verdict_rolls_up_honestly():
    """fail dominates warn dominates pass; no checks → incomplete (never a false pass)."""
    assert _rollup({}) == "incomplete"
    assert _rollup({"a": {"status": "pass"}, "b": {"status": "warn"}}) == "warn"
    assert _rollup({"a": {"status": "pass"}, "b": {"status": "fail"}}) == "fail"
    assert _rollup({"a": {"status": "pass"}}) == "pass"


def test_no_actuator_gives_envelope_and_catalog_but_incomplete_verdict():
    """With no actuator/sensor supplied the report still inverts the requirement + lists catalog
    fits, but does NOT claim a pass — verdict is incomplete and missing inputs are named."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          spec={"req_output_resolution_mm": 1.0e-5})
    assert r["ok"] is True
    assert r["verdict"] == "incomplete"
    assert any("actuator" in m for m in r["missing_inputs"])
    assert r["required_envelope"]["actuator_force_n"] is not None
    assert r["catalog_matches"]["actuators"] and r["catalog_matches"]["sensors"]


def test_bandwidth_only_does_not_claim_pass():
    """A passing bandwidth-only check must NOT read as a clean pass — no actuator/sensor/
    resolution target means the drive train is unassessed (reviewer High: fail-closed verdict)."""
    r = drivetrain_report(get_builder("fact_y_guide")({}), spec={"min_bandwidth_hz": 1.0})
    assert r["checks"]["bandwidth"]["status"] == "pass"   # the lone check passes
    assert r["verdict"] == "incomplete"                    # but the verdict does NOT
    assert r["missing_inputs"]


def test_unknown_catalog_key_does_not_pass():
    """An unknown catalog key resolves to 'no actuator' → it can't be silently treated as a
    passing component (reviewer High)."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator={"catalog": "does_not_exist"},
                          spec={"min_bandwidth_hz": 1.0})
    assert r["actuator"] is None
    assert r["verdict"] != "pass"
    assert any("actuator" in m for m in r["missing_inputs"])


def test_actuator_and_sensor_without_resolution_target_is_incomplete():
    """force/stroke/range can all pass, but with NO output-resolution target the positioning
    dimension is unassessed → verdict is incomplete, never a clean pass (reviewer High)."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator={"catalog": "stepper_leadscrew"},
                          sensor={"catalog": "optical_encoder"})   # no req_output_resolution_mm
    ran = {k: c["status"] for k, c in r["checks"].items()}
    assert ran.get("force") == "pass" and ran.get("stroke") == "pass"
    assert "resolution" not in r["checks"]                 # couldn't run — no target
    assert r["verdict"] == "incomplete"


def test_fully_specified_clean_pass_is_possible():
    """When every core input is present (actuator + sensor + resolution target) and all checks
    pass, the verdict IS a clean pass — the cap only bites when something is missing."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator={"catalog": "dc_servo_leadscrew"},
                          sensor={"catalog": "optical_encoder"},
                          spec={"req_output_resolution_mm": 1.0e-4})
    assert r["missing_inputs"] == []
    assert r["verdict"] in ("pass", "warn", "fail")        # a real assessed verdict, not incomplete


def test_catalog_matching_reports_fits_and_reasons():
    """A demanding envelope (huge force) excludes the low-force archetypes with a reason; a
    trivial envelope fits everything."""
    # demand high force but only a tiny stroke → the high-force/short-stroke piezo fits,
    # the low-force voice coil does not.
    hard = _catalog_matches({"actuator_force_n": 500.0, "actuator_stroke_mm": 0.01,
                             "actuator_resolution_mm": 1e-3, "sensor_range_mm": 0.01,
                             "sensor_resolution_mm": 1e-3})
    vc = next(a for a in hard["actuators"] if a["key"] == "voice_coil")
    assert vc["fits"] is False and any("force" in r for r in vc["reasons"])
    piezo = next(a for a in hard["actuators"] if a["key"] == "piezo_stack")
    assert piezo["fits"] is True                          # 800 N >= 500, 0.02 >= 0.01, fine res
    easy = _catalog_matches({"actuator_force_n": 1.0, "actuator_stroke_mm": 0.001,
                            "actuator_resolution_mm": 1.0, "sensor_range_mm": 0.001,
                            "sensor_resolution_mm": 1.0})
    assert all(a["fits"] for a in easy["actuators"])
    assert all(s["fits"] for s in easy["sensors"])


def test_custom_raw_actuator_sensor_specs():
    """A raw (non-catalog) actuator/sensor dict — what the UI's 'Custom…' fields send — is
    scored directly and passed through unchanged (not catalog-resolved)."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator={"label": "custom", "max_force_n": 200.0,
                                    "max_stroke_mm": 20.0, "resolution_mm": 5.0e-5},
                          sensor={"label": "custom", "range_mm": 10.0, "resolution_mm": 2.0e-5},
                          spec={"req_output_resolution_mm": 1.0e-4})
    assert r["actuator"]["label"] == "custom"      # passed through, not catalog-resolved
    assert "force" in r["checks"] and "sensor_range" in r["checks"]
    assert r["missing_inputs"] == []               # all core inputs present → fully assessed
    assert r["verdict"] in ("pass", "warn", "fail")


def test_custom_raw_dict_scores_identically_to_catalog():
    """A raw dict carrying the catalog archetype's numbers scores byte-identically to picking
    the catalog key — custom specs are not a different code path's results."""
    g = get_builder("fact_y_guide")({})
    spec = {"req_output_resolution_mm": 1.0e-4}
    by_key = drivetrain_report(g, actuator={"catalog": "dc_servo_leadscrew"},
                               sensor={"catalog": "optical_encoder"}, spec=spec)
    dc = next(a for a in ACTUATOR_CATALOG if a["key"] == "dc_servo_leadscrew")
    oe = next(s for s in SENSOR_CATALOG if s["key"] == "optical_encoder")
    raw = drivetrain_report(g, actuator={"label": "custom", **{k: dc[k] for k in
                            ("max_force_n", "max_stroke_mm", "resolution_mm")}},
                            sensor={"label": "custom", **{k: oe[k] for k in
                            ("range_mm", "resolution_mm")}}, spec=spec)
    assert raw["checks"] == by_key["checks"]
    assert raw["verdict"] == by_key["verdict"]


# Each required custom field → the scorecard check it powers. Used to pin that an absent OR zero
# value for ANY of the five fields removes its check and caps the verdict at incomplete.
_FULL_ACT = {"label": "custom", "max_force_n": 200.0, "max_stroke_mm": 20.0, "resolution_mm": 5.0e-5}
_FULL_SEN = {"label": "custom", "range_mm": 10.0, "resolution_mm": 2.0e-5}
_FIELD_TO_CHECK = [
    ("actuator", "max_force_n", "force"),
    ("actuator", "max_stroke_mm", "stroke"),
    ("actuator", "resolution_mm", "resolution"),
    ("sensor", "range_mm", "sensor_range"),
    ("sensor", "resolution_mm", "sensor_resolution"),
]


@pytest.mark.parametrize("component,field,check", _FIELD_TO_CHECK)
@pytest.mark.parametrize("how", ["omit", "zero"])
def test_custom_missing_or_zero_field_does_not_green_pass(component, field, check, how):
    """For EVERY required custom field, an absent OR zero value removes its check, names the
    field in missing_inputs, and caps the verdict at incomplete — never a green pass (reviewer
    High, field level; pinned over all five fields × {omit, zero})."""
    act, sen = dict(_FULL_ACT), dict(_FULL_SEN)
    target = act if component == "actuator" else sen
    if how == "omit":
        target.pop(field)
    else:
        target[field] = 0.0
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator=act, sensor=sen, spec={"req_output_resolution_mm": 1.0e-4})
    assert check not in r["checks"]                       # unspecified/zero → not scored
    assert any(field in m for m in r["missing_inputs"])   # the gap is named
    assert r["verdict"] == "incomplete"                   # capped, never pass


def test_custom_all_fields_present_genuine_fail_still_surfaces():
    """The incomplete cap must NOT swallow a real failure: all fields present + a too-small
    sensor range → verdict 'fail' (the sensor_range check fails), not 'incomplete'."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator=dict(_FULL_ACT),
                          sensor={**_FULL_SEN, "range_mm": 0.001},   # << output stroke (~1 mm)
                          spec={"req_output_resolution_mm": 1.0e-4})
    assert r["missing_inputs"] == []                      # everything specified
    assert r["checks"]["sensor_range"]["status"] == "fail"
    assert r["verdict"] == "fail"


def test_catalog_select_by_key():
    """An actuator/sensor given as {"catalog": <key>} pulls the archetype spec and scores it."""
    r = drivetrain_report(get_builder("fact_y_guide")({}),
                          actuator={"catalog": "stepper_leadscrew"},
                          sensor={"catalog": "capacitive_probe"},
                          spec={"req_output_resolution_mm": 1.0e-4})
    assert r["actuator"]["key"] == "stepper_leadscrew"
    assert r["sensor"]["key"] == "capacitive_probe"
    assert "force" in r["checks"] and "stroke" in r["checks"]
    assert r["verdict"] in ("pass", "warn", "fail")


def test_bandwidth_check_is_optional_and_rule_of_thumb():
    """bandwidth only runs when min_bandwidth_hz is given; it's labelled a servo rule-of-thumb."""
    g = get_builder("fact_y_guide")({})
    assert "bandwidth" not in drivetrain_report(g)["checks"]
    r = drivetrain_report(g, spec={"min_bandwidth_hz": 1.0})
    assert "bandwidth" in r["checks"]
    assert "rule-of-thumb" in r["checks"]["bandwidth"]["fidelity"]


def test_bistable_drive_force_uses_arc_length_path():
    """A bistable's peak drive force is the real over-center arc-length limit force (the slider
    machinery), so force_source is arc-length and the force is positive."""
    r = drivetrain_report(build_bistable_toggle())
    assert r["ok"] is True
    assert r["port"]["force_source"] == "arc-length"
    assert r["port"]["peak_input_force_n"] > 0


def test_fails_closed_on_no_input():
    """No input anchor → ok=False with a note, verdict incomplete (never raises, never a pass)."""
    cd = composition_to_dict(get_builder("fact_y_guide")({}))
    cd["anchors"] = [a for a in cd["anchors"] if a.get("role") != "input"]
    r = drivetrain_report(composition_from_dict(cd))
    assert r["ok"] is False
    assert r["verdict"] == "incomplete"
    assert r["note"]


def test_catalog_specs_present():
    """The representative catalogs are populated with the fields the matcher reads."""
    assert len(ACTUATOR_CATALOG) >= 4 and len(SENSOR_CATALOG) >= 4
    for a in ACTUATOR_CATALOG:
        assert {"key", "max_force_n", "max_stroke_mm", "resolution_mm"} <= set(a)
    for s in SENSOR_CATALOG:
        assert {"key", "range_mm", "resolution_mm"} <= set(s)


def test_endpoint_round_trips():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app
    client = TestClient(app)
    comp = composition_to_dict(get_builder("fact_y_guide")({}))
    r = client.post("/api/builder/drivetrain", json={
        "composition": comp,
        "actuator": {"catalog": "stepper_leadscrew"},
        "sensor": {"catalog": "optical_encoder"},
        "spec": {"req_output_resolution_mm": 1.0e-4, "min_bandwidth_hz": 1.0},
    })
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert "port" in d and "required_envelope" in d and "catalog_matches" in d
    assert d["verdict"] in ("pass", "warn", "fail", "incomplete")
    assert "REPRESENTATIVE" in d["fidelity"]
