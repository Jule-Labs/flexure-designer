"""Golden Flow integration tests for the productized wizard.

Each Golden Flow walks the wizard end-to-end on a known-supported family:

  Step A. Wizard recommend       (POST /api/wizard/recommend)
  Step B. Bounded-search argv    (server._build_driver_argv)
  Step C. Review canonical seed  (GET /api/canonical-seeds/{family_id})
  Step D. Verify metrics          (CanonicalSeedRef.refined_* fields)
  Step E. Manufacturability      (GET /api/canonical-seeds/{family_id}/{cand}/manufacturability)

NSGA-II is deliberately skipped — the productization point is the
end-to-end happy path on top of known seeds, not running a real search
(too slow for a test). Each flow asserts the wizard's recommendation +
the bundled seed metrics align with the spec the user posted.
"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv
from flexure_designer_gen3.canonical_seed_pool import (
    CANONICAL_SEED_POOL_LEVER_THEN_LEVER,
    CANONICAL_SEED_POOL_PARALLEL_GUIDE,
    derive_family_ratio_band,
    load_canonical_seed_pool,
)


client = TestClient(srv.app)


# ---------------------------------------------------------------------------
# Problem bodies (mirror the seeds' problem_spec.json for envelope match)
# ---------------------------------------------------------------------------


def _wli100_golden_body() -> dict:
    return {
        "domain_width_mm": 80.0, "domain_height_mm": 80.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 80.0, "y1": 8.0}],
        "input_point": {"x": 40.0, "y": 11.0, "dof": "y"},
        "output_point": {"x": 40.0, "y": 70.0, "dof": "y"},
        "magnitude_mm": 0.01, "sign": "same",
        "ratio_input_to_output": 100.0,
        "input_force_n": 75.0,
        "label": "golden-wli100",
    }


def _wli50_golden_body() -> dict:
    return {
        "domain_width_mm": 80.0, "domain_height_mm": 80.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 80.0, "y1": 8.0}],
        "input_point": {"x": 40.0, "y": 11.0, "dof": "y"},
        "output_point": {"x": 40.0, "y": 70.0, "dof": "y"},
        "magnitude_mm": 0.02, "sign": "same",
        "ratio_input_to_output": 50.0,
        "input_force_n": 75.0,
        "label": "golden-wli50",
    }


def _para_guide_y_golden_body() -> dict:
    return {
        "domain_width_mm": 60.0, "domain_height_mm": 60.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 60.0, "y1": 6.0}],
        "input_point": {"x": 30.0, "y": 9.0, "dof": "y"},
        "output_point": {"x": 30.0, "y": 55.0, "dof": "y"},
        "magnitude_mm": 0.5, "sign": "same",
        "ratio_input_to_output": 1.0,
        "input_force_n": 5.0,
        "label": "golden-parallel-guide-y",
    }


# ---------------------------------------------------------------------------
# Helper: pick the best canonical seed for a target ratio
# ---------------------------------------------------------------------------


def _best_seed(family_id: str, target_ratio: float):
    seeds = load_canonical_seed_pool(family_id)
    in_band = [s for s in seeds if s.refined_signed_ratio is not None]
    if not in_band:
        return None
    # Use refined_signed_ratio when available (the policy-evidence value).
    return min(in_band, key=lambda s: abs(s.refined_signed_ratio - target_ratio))


# ---------------------------------------------------------------------------
# Golden Flow: WLI 100:1
# ---------------------------------------------------------------------------


def test_golden_flow_wli_100x_end_to_end() -> None:
    body = _wli100_golden_body()

    # --- Step A: wizard recommend ---
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "lever_then_lever" in by_fid
    rec = by_fid["lever_then_lever"]
    assert rec["ui_label"] == "Family ready", (
        f"WLI 100x golden flow must show in-envelope Family ready, got {rec['ui_label']!r} "
        f"(reasons: {rec['details'].get('envelope_reasons')})"
    )
    assert rec["envelope_match"] is True
    assert rec["canvas_preset"] == "wli100"

    spec_hash = data["spec_hash"]
    spec = data["spec"]
    assert spec["motion_transforms"][0]["ratio_input_to_output"] == 100.0
    # After P1.1 fix: input_force_n=75.0 must round-trip into load_cases.
    forces = spec.get("load_cases", [{}])[0].get("forces", [])
    assert forces and float(forces[0][2]) == 75.0, (
        f"WLI 100x spec must carry 75.0 N in load_cases; got {forces}"
    )

    # --- Step B: bounded-search argv ---
    spec_path = Path("/tmp/golden-wli100-spec.json")
    argv = srv._build_driver_argv(
        spec_path=spec_path,
        pop_size=12, n_gen=8, seed=42,
        progress_path=Path("/tmp/p.json"),
        run_dir=Path("/tmp/r"),
        topology_observation=False,
        family_filter=["lever_then_lever"],
        target_yield_mpa=1200.0,
    )
    assert "--families" in argv
    assert argv[argv.index("--families") + 1] == "lever_then_lever"
    assert "--target-yield-mpa" in argv
    assert float(argv[argv.index("--target-yield-mpa") + 1]) == 1200.0

    # --- Step C: canonical seeds available ---
    seeds_resp = client.get("/api/canonical-seeds/lever_then_lever")
    assert seeds_resp.status_code == 200
    seeds_data = seeds_resp.json()
    seed_ids = [s["candidate_id"] for s in seeds_data["seeds"]]
    # WLI 100x family has three seeds at 100:1 plus one at 50:1.
    assert "lever_then_lever_cand_0007" in seed_ids
    assert "lever_then_lever_cand_0024" in seed_ids
    assert "cand_0052__t1_n3" in seed_ids
    assert "lever_then_lever_cand_0067" in seed_ids

    # Best seed for ratio=100 must be one of the 100x seeds.
    best = _best_seed("lever_then_lever", 100.0)
    assert best is not None
    assert best.candidate_id in (
        "lever_then_lever_cand_0007",
        "lever_then_lever_cand_0024",
        "cand_0052__t1_n3",
    )

    # --- Step D: verify metrics match stored CanonicalSeedRef values ---
    pool_by_id = {s.candidate_id: s for s in CANONICAL_SEED_POOL_LEVER_THEN_LEVER}
    stored = pool_by_id[best.candidate_id]
    rsp = next(s for s in seeds_data["seeds"] if s["candidate_id"] == best.candidate_id)
    assert rsp["refined_n_seg"] == stored.refined_n_seg
    assert rsp["refined_signed_ratio"] == stored.refined_signed_ratio
    assert rsp["refined_vol_frac_above_1200"] == stored.refined_vol_frac_above_1200
    # In-band evidence: refined ratio is within the per-spec band.
    from flexure_designer_gen3.spec import spec_from_json as _sfj
    import json as _json
    spec_obj = _sfj(_json.dumps(spec))
    lo, hi = derive_family_ratio_band("lever_then_lever", spec_obj)
    assert lo <= stored.refined_signed_ratio <= hi, (
        f"refined ratio {stored.refined_signed_ratio} outside per-spec band [{lo}, {hi}]"
    )
    assert stored.refined_max_bending_stress_proxy_in_plane_mpa <= 1200.0

    # --- Step E: manufacturability ---
    man_resp = client.get(
        f"/api/canonical-seeds/lever_then_lever/{best.candidate_id}/manufacturability"
    )
    assert man_resp.status_code == 200, man_resp.text
    man = man_resp.json()
    assert man["verdict"] == "OK", (
        f"WLI lever_then_lever seed {best.candidate_id} should have no geometric crossings; "
        f"got verdict={man['verdict']!r}, n_crossings={man['n_crossings']}"
    )
    assert man["n_crossings"] == 0
    assert man["caveat"] is None


# ---------------------------------------------------------------------------
# Golden Flow: WLI 50:1
# ---------------------------------------------------------------------------


def test_golden_flow_wli_50x_end_to_end() -> None:
    body = _wli50_golden_body()

    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "lever_then_lever" in by_fid
    rec = by_fid["lever_then_lever"]
    assert rec["ui_label"] == "Family ready", (
        f"WLI 50x golden flow must show in-envelope Family ready, got {rec['ui_label']!r} "
        f"(reasons: {rec['details'].get('envelope_reasons')})"
    )
    assert rec["envelope_match"] is True

    # Per-spec ratio band for 50:1 must be [35, 65], not the WLI-100 default.
    spec = data["spec"]
    assert spec["motion_transforms"][0]["ratio_input_to_output"] == 50.0
    from flexure_designer_gen3.spec import spec_from_json as _sfj
    import json as _json
    lo, hi = derive_family_ratio_band("lever_then_lever", _sfj(_json.dumps(spec)))
    assert (lo, hi) == (35.0, 65.0), f"per-spec band must be [35,65] for 50x; got [{lo},{hi}]"

    # Best seed for ratio=50 is the dedicated 50:1 seed.
    best = _best_seed("lever_then_lever", 50.0)
    assert best is not None
    assert best.candidate_id == "lever_then_lever_cand_0067", (
        f"WLI 50x best seed must be lever_then_lever_cand_0067; got {best.candidate_id}"
    )

    # Refined ratio sits inside the [35, 65] per-spec band.
    assert lo <= best.refined_signed_ratio <= hi
    assert best.refined_max_bending_stress_proxy_in_plane_mpa <= 1200.0

    # Manufacturability OK.
    man = client.get(
        f"/api/canonical-seeds/lever_then_lever/{best.candidate_id}/manufacturability"
    ).json()
    assert man["verdict"] == "OK"
    assert man["n_crossings"] == 0


# ---------------------------------------------------------------------------
# Golden Flow: 1:1 parallel guide (y-stroke)
# ---------------------------------------------------------------------------


def test_golden_flow_parallel_guide_y_end_to_end() -> None:
    body = _para_guide_y_golden_body()

    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "parallel_guide" in by_fid
    rec = by_fid["parallel_guide"]
    # parallel_guide should be in-envelope (60x60 y-stroke matches cand_0001 exactly).
    assert rec["ui_label"] == "Family ready", (
        f"parallel_guide y-stroke golden flow must show Family ready, got {rec['ui_label']!r} "
        f"(reasons: {rec['details'].get('envelope_reasons')})"
    )
    assert rec["envelope_match"] is True
    # Manufacturability caveat must be honestly surfaced in the rationale.
    assert "Caveat" in rec["rationale"] or "caveat" in rec["rationale"].lower(), (
        f"parallel_guide rationale must carry the M2-pending manufacturability caveat; got: "
        f"{rec['rationale']!r}"
    )

    # Best seed for ratio=1 (y-stroke).
    best = _best_seed("parallel_guide", 1.0)
    assert best is not None
    assert best.candidate_id in (
        "parallel_guide_cand_0001",
        "parallel_guide_cand_0030",
    )

    pool_by_id = {s.candidate_id: s for s in CANONICAL_SEED_POOL_PARALLEL_GUIDE}
    stored = pool_by_id[best.candidate_id]
    assert stored.refined_signed_ratio is not None
    assert 0.5 <= stored.refined_signed_ratio <= 2.0
    assert stored.refined_max_combined_stress_proxy_mpa is not None
    assert stored.refined_max_combined_stress_proxy_mpa <= 1200.0

    # Manufacturability: both parallel_guide seeds have 8 documented crossing
    # pairs (blade_spacing_mm=40 predates the Day 98 schema tightening).
    # Assert the exact known-xfail state; flip together with the M2 closure
    # commit when physical_blade_spacing=True seeds are promoted.
    man = client.get(
        f"/api/canonical-seeds/parallel_guide/{best.candidate_id}/manufacturability"
    ).json()
    assert man["verdict"] == "XFAIL_KNOWN_ISSUE", (
        f"parallel_guide seed {best.candidate_id} must be XFAIL_KNOWN_ISSUE "
        f"(M2 pending); got verdict={man['verdict']!r}, n_crossings={man['n_crossings']}"
    )
    assert man["n_crossings"] == 8, (
        f"parallel_guide seed {best.candidate_id}: expected 8 documented crossings; "
        f"got {man['n_crossings']}"
    )
    assert man["caveat"] is not None, "parallel_guide must surface manufacturability caveat"


# ---------------------------------------------------------------------------
# Golden Flow: 1:1 parallel guide (x-stroke) — P1.2 regression
# ---------------------------------------------------------------------------


def _para_guide_x_golden_body() -> dict:
    """X-stroke problem matching parallel_guide_cand_0030 (left_strip mount, x DOF)."""
    return {
        "domain_width_mm": 60.0, "domain_height_mm": 60.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 6.0, "y1": 60.0}],
        "input_point": {"x": 9.0, "y": 30.0, "dof": "x"},
        "output_point": {"x": 55.0, "y": 30.0, "dof": "x"},
        "magnitude_mm": 0.5, "sign": "same",
        "ratio_input_to_output": 1.0,
        "input_force_n": 5.0,
        "label": "golden-parallel-guide-x",
    }


def test_golden_flow_parallel_guide_x_end_to_end() -> None:
    """X-stroke parallel_guide golden flow: envelope selects cand_0030 (not
    cand_0001), and the envelope check returns match=True.
    Manufacturability: XFAIL_KNOWN_ISSUE with 8 crossings (same as y-stroke).
    """
    body = _para_guide_x_golden_body()

    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "parallel_guide" in by_fid
    rec = by_fid["parallel_guide"]
    assert rec["envelope_match"] is True, (
        f"parallel_guide x-stroke must be in-envelope; reasons: "
        f"{rec['details'].get('envelope_reasons')}"
    )
    # The envelope's best_seed must anchor to the x-stroke seed.
    assert rec["details"].get("envelope_best_seed") == "parallel_guide_cand_0030", (
        f"x-stroke problem must anchor to cand_0030; got "
        f"{rec['details'].get('envelope_best_seed')!r}"
    )

    # Manufacturability: XFAIL_KNOWN_ISSUE with 8 crossings (same caveat as y-stroke).
    man = client.get(
        "/api/canonical-seeds/parallel_guide/parallel_guide_cand_0030/manufacturability"
    ).json()
    assert man["verdict"] == "XFAIL_KNOWN_ISSUE", (
        f"parallel_guide_cand_0030 must be XFAIL_KNOWN_ISSUE (M2 pending); "
        f"got verdict={man['verdict']!r}"
    )
    assert man["n_crossings"] == 8, (
        f"parallel_guide_cand_0030: expected 8 documented crossings; got {man['n_crossings']}"
    )
    assert man["caveat"] is not None
