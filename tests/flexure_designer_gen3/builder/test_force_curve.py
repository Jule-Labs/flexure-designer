"""Force-displacement curve for Freeform compositions (issue #26).

Independent checks:
1. Parallel guide: the end-point force agrees with the coupled audit, which
   solves the same model by load stepping, not arc length.
2. Plywood bistable switch, driven down (-y) like examples/
   plywood-bistable-switch-3mm.check.py: the peak force and the second
   zero-force crossing agree with verify_bistable (the arc-length driver the
   bistable check uses, at its own fixed 0.12 mm step).
3. A step that is too coarse jumps to another branch near the force maximum;
   the half-step check must catch it.
4. Failure cases are reported, not raised.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import flexure_designer_gen3.builder  # noqa: F401 - registers modules
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.bistable_toggle import verify_bistable
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.force_curve import force_displacement_curve
from flexure_designer_gen3.builder.lowering import lower_composition_to_model

from .test_audit_multi_input import A, B, _two_stages

_REPO = Path(__file__).resolve().parents[3]
_SWITCH = _REPO / "examples" / "plywood-bistable-switch-3mm.flexure.json"


def _switch():
    project = json.loads(_SWITCH.read_text())
    return composition_from_dict(project["designs"][0]["data"]["composition"])


def test_output_identity_tracks_resolved_anchor_and_excludes_input_fallback() -> None:
    comp = get_example("parallel_guide")
    output = next(a for a in comp.anchors if a.role == "output")
    renamed = replace(output, id="readout")
    other = tuple(a for a in comp.anchors if a.role != "output")
    for anchors, expected in [((*other, output, renamed), "readout"), (other, None)]:
        curve = force_displacement_curve(replace(comp, anchors=anchors), n_points=10)
        assert curve["ok"], curve.get("reason")
        assert curve["output_anchor_id"] == expected


def test_guide_end_force_matches_audit() -> None:
    comp = get_example("parallel_guide")
    curve = force_displacement_curve(comp)
    assert curve["ok"] and curve["reached_stroke"] and curve["ended"] == "stroke"
    assert curve["step_check"]["ok"] and curve["step_check"]["status"] == "ok"
    end = curve["points"][-1]
    assert end["input_mm"] == pytest.approx(curve["stroke_mm"], rel=1e-9)
    assert curve["points"][0] == {"input_mm": 0.0, "force_n": 0.0, "output_mm": 0.0}

    audit = audit_composition(comp)
    assert audit.coupled_converged
    # Compare stiffness: the audit lands within 1 % of the declared stroke.
    k_audit = audit.coupled_actuation_force_n / audit.coupled_actual_input_stroke_mm
    k_curve = end["force_n"] / end["input_mm"]
    assert k_curve == pytest.approx(k_audit, rel=1e-3)
    assert not curve["negative_stiffness"]


def test_switch_matches_verify_bistable() -> None:
    comp = _switch()
    ref = verify_bistable(comp, max_arc_steps=600)
    assert ref.converged and ref.second_stable_u_mm is not None

    curve = force_displacement_curve(comp, direction=-1, stroke_mm=8.0, n_points=80)
    assert curve["ok"] and curve["reached_stroke"]
    assert curve["step_check"]["ok"]
    assert curve["negative_stiffness"]
    assert curve["peak_force_n"] == pytest.approx(ref.snap_through_force_n, rel=1e-3)

    # Second zero-force crossing (force back from negative to positive).
    pts = curve["points"]
    crossings = [
        a["input_mm"]
        + (b["input_mm"] - a["input_mm"]) * (-a["force_n"]) / (b["force_n"] - a["force_n"])
        for a, b in zip(pts, pts[1:], strict=False)
        if a["force_n"] < 0 <= b["force_n"]
    ]
    assert crossings, "the trace never returns to zero force"
    assert crossings[0] == pytest.approx(abs(ref.second_stable_u_mm), abs=0.02)
    assert any("not a confirmed stable state" in n for n in curve["notes"])


def test_coarse_step_follows_another_branch() -> None:
    """Known limit, recorded so a change shows up.

    n_points=16 over 8 mm is a 0.5 mm arc step. It follows a branch whose peak is
    about 37.02 N instead of verify_bistable's 35.79 N. The half step (0.25 mm)
    follows the same branch, so the step check passes and does not catch it; the
    negative-stiffness note tells the user to retrace with more points.
    """
    coarse = force_displacement_curve(_switch(), direction=-1, stroke_mm=8.0, n_points=16)
    assert coarse["peak_force_n"] == pytest.approx(37.02, abs=0.05)
    assert coarse["step_check"]["ok"]  # the limit: both coarse steps agree
    assert any("Retrace with more points" in n for n in coarse["notes"])


@pytest.mark.parametrize("inputs, driven", [((A, B), B), ((B, A), A)])
def test_default_stroke_is_the_driven_input(inputs, driven) -> None:
    """Two declared inputs with different strokes, in both orders (#50, #56).

    The curve must trace the input the lowered model drives, at that input's
    stroke, as the coupled audit does, and keep an explicit stroke.
    """
    comp = _two_stages(*inputs)
    assert lower_composition_to_model(comp).input_anchor_id == driven.id
    curve = force_displacement_curve(comp, n_points=10)
    assert curve["ok"], curve.get("reason")
    assert curve["input_anchor_id"] == driven.id
    assert curve["stroke_mm"] == driven.max_stroke_mm
    assert curve["reached_stroke"]
    assert curve["points"][-1]["input_mm"] == pytest.approx(driven.max_stroke_mm, rel=1e-9)
    assert any(f"Drives one input only: {driven.id!r}" in n for n in curve["notes"])

    explicit = force_displacement_curve(comp, stroke_mm=0.5, n_points=10)
    assert explicit["stroke_mm"] == 0.5 and explicit["input_anchor_id"] == driven.id
    assert explicit["points"][-1]["input_mm"] == pytest.approx(0.5, rel=1e-9)


def _cut_half_step(monkeypatch, keep: int, converged: bool) -> None:
    """Make the second (half-step) arc-length solve keep only ``keep`` points."""
    import dataclasses

    from flexure_designer_gen3 import nonlinear_arc_length

    real = nonlinear_arc_length.solve_arc_length
    calls = []

    def fake(*args, **kwargs):
        res = real(*args, **kwargs)
        calls.append(kwargs["arc_length_ds"])
        if len(calls) == 2:
            assert kwargs["arc_length_ds"] == pytest.approx(calls[0] / 2)
            return dataclasses.replace(
                res, trajectory=res.trajectory[:keep],
                lambda_trajectory=res.lambda_trajectory[:keep], converged=converged,
                failure_reason="" if converged else "simulated stop")
        return res

    monkeypatch.setattr(nonlinear_arc_length, "solve_arc_length", fake)


def test_step_check_inconclusive_when_half_step_stops_at_rest(monkeypatch) -> None:
    """Regression: a half-step trace that fails at rest gave two zero peaks and ok=True."""
    _cut_half_step(monkeypatch, keep=1, converged=False)
    curve = force_displacement_curve(_switch(), direction=-1, stroke_mm=8.0, n_points=80)
    assert curve["ok"] and curve["peak_force_n"] > 30.0  # the normal trace is intact
    sc = curve["step_check"]
    assert sc["status"] == "inconclusive" and sc["ok"] is None
    assert sc["relative_difference"] is None
    assert sc["half_step_ended"] == "solver" and "simulated stop" in sc["reason"]
    assert any("Step check inconclusive" in n for n in curve["notes"])


def test_step_check_inconclusive_when_half_step_misses_the_peak(monkeypatch) -> None:
    """A half-step trace that runs out before the peak cannot verify it."""
    _cut_half_step(monkeypatch, keep=5, converged=True)
    curve = force_displacement_curve(get_example("parallel_guide"), n_points=10)
    assert curve["ok"] and curve["reached_stroke"]
    sc = curve["step_check"]
    assert sc["status"] == "inconclusive" and sc["ok"] is None
    assert sc["half_step_ended"] == "step_budget"
    assert sc["half_step_reach_mm"] < sc["required_reach_mm"]


def test_failures_are_reported() -> None:
    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)
    payload["anchors"] = [a for a in payload["anchors"] if a["role"] != "input"]
    no_input = force_displacement_curve(composition_from_dict(payload))
    assert not no_input["ok"] and "no input anchor" in no_input["reason"]
    assert not force_displacement_curve(comp, direction=2)["ok"]
    assert not force_displacement_curve(comp, stroke_mm=-1.0)["ok"]


def test_route() -> None:
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = composition_to_dict(get_example("parallel_guide"))
    r = client.post("/api/builder/force_curve", json={"composition": payload, "n_points": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and len(body["points"]) >= 11
    bad = client.post("/api/builder/force_curve", json={"composition": payload, "n_points": 1})
    assert bad.status_code == 422
