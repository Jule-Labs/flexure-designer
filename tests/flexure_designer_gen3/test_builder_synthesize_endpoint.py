"""Tests for POST /api/builder/synthesize — the goal-driven SYNTHESIS endpoint.

Dispatches on ``method`` to one of the three invent/design synthesizers (FACT DOF→
topology, ground-structure mechanism invention, bistable toggle), runs its verifier, and
returns a canvas-loadable Composition + an honest tier + headline. The contract under test
is HONESTY + FAIL-CLOSED: unsupported/impossible goals return ``synthesized=False`` /
``composition=None`` gracefully (HTTP 200, no masked success), and a produced composition
always carries its own verdict.

Fast tests cover mechanism (pinned build + durable verdict) and the fail-closed/dispatch
paths. FACT and bistable run real FEA/arc-length and are ``slow``-marked.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.server import app

client = TestClient(app)

INVERTER = {"kind": "inverter", "input_axis": "x", "output_axis": "x"}

_MECH_ARTIFACT = (Path(__file__).resolve().parents[2]
                  / "docs/experiments/artifacts/2026-06-18-mechanism-synthesis.json")


def test_unknown_method_is_400():
    r = client.post("/api/builder/synthesize", json={"method": "teleporter"})
    assert r.status_code == 400
    assert "unknown synth method" in r.json()["detail"]


def test_mechanism_inverter_synthesizes_verified():
    """The validated inverter target: a canvas-loadable 8-blade composition + verified=True
    + durable signed-inversion headline."""
    r = client.post("/api/builder/synthesize",
                    json={"method": "mechanism", "target": INVERTER})
    assert r.status_code == 200
    d = r.json()
    assert d["method"] == "mechanism"
    assert d["synthesized"] is True
    assert d["verified"] is True
    assert d["composition"] is not None
    assert len(d["composition"]["modules"]) == 8
    assert all(m["module_id"] == "fixed_guided_blade" for m in d["composition"]["modules"])
    # durable verdict surfaced
    assert d["verdict"]["realized_signed_advantage"] > 0.9
    assert "inverter" in d["headline"]
    # honest tiering: novel-to-tool, not novel-to-field
    assert "not novel-to-field" in d["tier"]


def test_mechanism_served_geometry_matches_durable_verdict_artifact():
    """Drift guard (Codex Medium, 2026-06-18): the mechanism endpoint serves a PINNED build
    plus a HARDCODED durable verdict (_SYNTH_INVERTER_DURABLE, signed advantage +0.995). That
    verdict is only honest while the served geometry equals the geometry the artifact's
    realized FEA was measured on. Pin that equality so a future change to the (mutable)
    synthesis code that regenerates different geometry FAILS here instead of silently keeping
    the stale hardcoded verdict."""
    from flexure_designer_gen3.server import _SYNTH_INVERTER_DURABLE
    art = json.loads(_MECH_ARTIFACT.read_text())
    art_comp = art["composition"]
    served = client.post("/api/builder/synthesize",
                         json={"method": "mechanism", "target": INVERTER}).json()["composition"]
    assert served == art_comp, (
        "served synth_inverter geometry diverged from the durable-verdict artifact; "
        "re-run the realized verification and refresh _SYNTH_INVERTER_DURABLE before trusting "
        "the hardcoded +0.995 verdict")
    # the hardcoded verdict must also still agree with the artifact's measured numbers
    assert _SYNTH_INVERTER_DURABLE["realized_signed_advantage"] == art["result"]["realized_signed_advantage"]
    assert _SYNTH_INVERTER_DURABLE["n_blades"] == art["result"]["n_blades"] == len(art_comp["modules"])


def test_mechanism_unsupported_target_fails_closed():
    """A non-validated target (amplifier/guide/redirector) FAILS CLOSED: synthesized=False,
    composition=None, HTTP 200 with a no-go headline — NOT a 500, NOT a masked mechanism."""
    for bad in (
        {"kind": "ratio", "target_ratio": 5.0},
        {"kind": "guide", "input_axis": "y", "output_axis": "y"},
        {"kind": "inverter", "input_axis": "y", "output_axis": "y"},  # unvalidated axes
    ):
        r = client.post("/api/builder/synthesize", json={"method": "mechanism", "target": bad})
        assert r.status_code == 200, (bad, r.text)
        d = r.json()
        assert d["synthesized"] is False, bad
        assert d["composition"] is None, bad
        assert "no-go" in d["headline"].lower(), bad


def test_fact_impossible_spec_fails_closed():
    """A FACT-impossible spec (pure XY from a single blade) returns a graceful no-go, not a
    500 and not an unverified composition."""
    r = client.post("/api/builder/synthesize",
                    json={"method": "fact", "spec": {"kind": "xy_translation"}})
    assert r.status_code == 200
    d = r.json()
    assert d["synthesized"] is False
    assert d["composition"] is None
    assert "FACT-impossible" in d["headline"]


@pytest.mark.slow
def test_fact_y_guide_synthesizes_and_verifies_live():
    """FACT y-guide runs the LIVE realized-FEA verifier and reports the ~580x compliance
    ratio. Called via the dispatch helper directly rather than through TestClient: the
    realized mesher uses gmsh, whose signal handlers only work in the main thread, and
    Starlette's TestClient runs async endpoints in an anyio WORKER thread (the real uvicorn
    server runs them in the main thread — verified by curl/Playwright). This test exercises
    the same synthesis + verify_fact logic the endpoint calls, in the main thread."""
    from flexure_designer_gen3.server import _synth_fact
    d = _synth_fact({"spec": {"kind": "translation", "direction": [0.0, 1.0]}})
    assert d["method"] == "fact"
    assert d["synthesized"] is True
    assert d["verified"] is True
    assert d["composition"] is not None
    # the realized freedom/constrained compliance ratio (loose floor; pinned ~580)
    assert d["verdict"]["ratio"] > 50.0
    # canvas-loadable: the parallel-guide topology (2 blades + a stage island)
    mids = [m["module_id"] for m in d["composition"]["modules"]]
    assert mids.count("fixed_guided_blade") == 2


@pytest.mark.slow
def test_bistable_states_endpoint_returns_both_states():
    """The endpoint returns both beam shapes and flags the second state's instability."""
    from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
    from flexure_designer_gen3.builder.composition import composition_to_dict
    comp = composition_to_dict(build_bistable_toggle())
    r = client.post("/api/builder/bistable_states", json=comp)
    assert r.status_code == 200
    d = r.json()
    assert d["has_snap"] is True, d.get("note")
    assert d["snapped"] is not None
    assert len(d["rest"]) == len(d["snapped"]) > 0
    assert d["metrics"]["second_stable_u_mm"] < -2.0
    assert d["metrics"]["second_state_stability"] == "unstable"
    # the force-displacement curve (for the UI sparkline): [output_disp_mm, force_n] pairs,
    # spanning both wells (force crosses zero) with the snap peak near the verdict value
    fd = d["fd_curve"]
    assert len(fd) > 20 and all(len(p) == 2 for p in fd)
    forces = [f for _, f in fd]
    assert min(forces) < 0.0 < max(forces)  # through the snap (force changes sign)
    assert max(forces) >= d["metrics"]["snap_through_force_n"] - 1.0


@pytest.mark.slow
def test_bistable_synthesizes_with_snapthrough_verdict():
    """Bistable toggle: a canvas-loadable composition + an arc-length snap-through verdict."""
    r = client.post("/api/builder/synthesize", json={"method": "bistable", "params": {}})
    assert r.status_code == 200
    d = r.json()
    assert d["synthesized"] is True
    assert d["composition"] is not None
    assert d["verdict"]["has_snap_through"] is True
    assert d["verdict"]["snap_through_force_n"] is not None
    assert d["verdict"]["second_state_stability"] == "unstable"
    assert d["verified"] is False
    assert "unstable" in d["headline"]
    # honest tier: NOT a linear-oracle architecture
    assert "linear-oracle" in d["tier"]


@pytest.mark.slow
def test_snap_peak_alone_does_not_verify_a_second_state():
    response = client.post(
        "/api/builder/synthesize", json={"method": "bistable", "params": {"rise_mm": 7}}
    )
    assert response.status_code == 200
    result = response.json()
    assert result["verdict"]["has_snap_through"]
    assert result["verdict"]["second_stable_u_mm"] is None
    assert result["verdict"]["second_state_stability"] == "unresolved"
    assert not result["verified"]
    assert "no second unloaded equilibrium" in result["headline"]
    states = client.post("/api/builder/bistable_states", json=result["composition"]).json()
    assert not states["has_snap"]
    assert states["metrics"]["second_state_stability"] == "unresolved"
    assert "traced range" in states["note"]
