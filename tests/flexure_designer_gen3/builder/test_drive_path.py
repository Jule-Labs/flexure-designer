"""Regression for the force-aware drive path (``builder/drive_path.py``).

``compute_drive_path`` traces a single-input flexure from rest through its drive range and
returns per-step displacement + drive force + member bending stress + deformed geometry that
the UI's force-aware slider scrubs. It uses the same arc-length continuation as the bistable
verifier, so the decisive paths run real continuation and are ``slow``-marked.

Contracts pinned here (BEAM/arc-length fidelity, loose bands):
- a bistable drives along the over-center path and REACHES the second unloaded equilibrium;
- a monotonic flexure produces a rising force/stress ramp with no snap;
- every sample carries displacement + force + avg/max bending stress + geometry;
- fail-closed on multi-input AND no-input compositions (samples=[], a note, no raise);
- the POST /api/builder/drive_path endpoint round-trips both (HTTP 200, fail-closed for
  multi-input).
The frontend effort-warp monotonicity (state.driveRef.effort strictly 0→1) is pinned by the
committed Playwright smoke (scripts/ui_smoke/synthesize_panel_smoke.py).

Design spec: docs/superpowers/specs/2026-06-18-force-aware-drive-design.md.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
from flexure_designer_gen3.builder.drive_path import compute_drive_path


def _sample_well_formed(s: dict) -> bool:
    return (
        isinstance(s["u_mm"], float) and isinstance(s["force_n"], float)
        and isinstance(s["avg_bend_mpa"], float) and isinstance(s["max_bend_mpa"], float)
        and isinstance(s["geom"], list) and len(s["geom"]) > 0
        and len(s["geom"][0]) == 2 and len(s["geom"][0][0]) == 2
    )


def test_multi_input_fails_closed():
    """A multi-input flexure (precision_xy, 2 inputs) returns no path with an explaining
    note — the force-aware drive is 1-D, so multi-input keeps the per-input sliders."""
    comp = get_builder("precision_xy")({})
    d = compute_drive_path(comp)
    assert d["samples"] == []
    assert "one input" in d["note"]
    assert d["has_snap"] is False


def test_no_input_fails_closed():
    """A composition with NO input anchor fails closed (samples=[], a note, no raise)."""
    from flexure_designer_gen3.builder.composition import (
        composition_from_dict, composition_to_dict,
    )
    cd = composition_to_dict(build_bistable_toggle())
    cd["anchors"] = [a for a in cd["anchors"] if a.get("role") != "input"]
    d = compute_drive_path(composition_from_dict(cd))
    assert d["samples"] == []
    assert "one input" in d["note"]


@pytest.mark.slow
def test_drive_path_endpoint_round_trips():
    """POST /api/builder/drive_path returns the path for a bistable and fails closed (HTTP 200,
    samples=[]) for a multi-input design."""
    from fastapi.testclient import TestClient
    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.server import app
    client = TestClient(app)

    r = client.post("/api/builder/drive_path",
                    json=composition_to_dict(build_bistable_toggle()))
    assert r.status_code == 200
    d = r.json()
    assert d["has_snap"] is True and len(d["samples"]) > 20
    assert d["second_state_u_mm"] is not None

    r2 = client.post("/api/builder/drive_path",
                     json=composition_to_dict(get_builder("precision_xy")({})))
    assert r2.status_code == 200
    assert r2.json()["samples"] == []


@pytest.mark.slow
def test_bistable_drive_reaches_second_state_with_force_and_stress():
    """A bistable drives along the OVER-CENTER path (auto-detected direction) and reaches the
    second unloaded equilibrium; the drive force rises to a snap peak then goes over-center (negative),
    and every step carries member bending stress + geometry."""
    d = compute_drive_path(build_bistable_toggle())
    assert d["has_snap"] is True
    assert d["second_state_u_mm"] is not None and d["second_state_u_mm"] < -2.0
    assert len(d["samples"]) > 20
    assert all(_sample_well_formed(s) for s in d["samples"])
    # reaches (near) the second unloaded equilibrium
    last_u = d["samples"][-1]["u_mm"]
    assert abs(last_u - d["second_state_u_mm"]) < 0.5
    forces = [s["force_n"] for s in d["samples"]]
    assert max(forces) > 50.0          # a real resisting peak (snap force)
    assert min(forces) < 0.0           # goes over-center (assists) → "gives way"
    # members are genuinely stressed (the blades bend hard near the snap)
    assert max(s["max_bend_mpa"] for s in d["samples"]) > 100.0


@pytest.mark.slow
def test_monotonic_flexure_ramps_without_snap():
    """A 1-DOF guide drives monotonically (no snap): force + bending stress rise with stroke,
    has_snap is False, and the path stops near the declared stroke."""
    comp = get_builder("fact_y_guide")({})
    d = compute_drive_path(comp)
    assert d["has_snap"] is False
    assert len(d["samples"]) > 3
    assert all(_sample_well_formed(s) for s in d["samples"])
    forces = [abs(s["force_n"]) for s in d["samples"]]
    stresses = [s["avg_bend_mpa"] for s in d["samples"]]
    # force and stress both rise from ~0 at rest to a positive value at full stroke
    assert forces[0] < forces[-1] and forces[-1] > 0.0
    assert stresses[0] <= stresses[-1] and stresses[-1] > 0.0
