"""Tests for the problem-first wizard endpoint and frontend wiring.

Phase 2 (2026-05-15): the wizard is the primary user-facing entry point.
This test file pins:

- `POST /api/wizard/recommend` accepts a problem-shaped body, synthesizes a
  spec, persists it, and returns oracle-driven recommendations with plain-
  language ui_labels.
- The shape contract that the frontend renders.
- Edge cases: 1:1 problem -> parallel_guide=Ready; 100:1 -> lever_then_lever=Ready;
  unsolvable ratios -> no_recommendations=True.
- index.html surfaces the wizard DOM (view switcher, step pills, step panels,
  the dynamic family-filter selects).
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv

client = TestClient(srv.app)


# ---------------------------------------------------------------------------
# /api/wizard/recommend contract
# ---------------------------------------------------------------------------


def _wli100_body() -> dict:
    """A typical WLI 100:1 problem-shaped body."""
    return {
        "domain_width_mm": 60,
        "domain_height_mm": 40,
        "mounts": [
            {"x0": 0, "y0": 0, "x1": 10, "y1": 40},
            {"x0": 50, "y0": 0, "x1": 60, "y1": 40},
        ],
        "input_point": {"x": 25, "y": 5, "dof": "y"},
        "output_point": {"x": 25, "y": 35, "dof": "y"},
        "magnitude_mm": 1.0,
        "sign": "same",
        "ratio_input_to_output": 100.0,
        "label": "wizard-test-100x",
    }


def _para_y_body() -> dict:
    """A typical 1:1 parallel-guide y-stroke problem."""
    return {
        "domain_width_mm": 60,
        "domain_height_mm": 40,
        "mounts": [
            {"x0": 0, "y0": 0, "x1": 10, "y1": 40},
            {"x0": 50, "y0": 0, "x1": 60, "y1": 40},
        ],
        "input_point": {"x": 25, "y": 5, "dof": "y"},
        "output_point": {"x": 25, "y": 35, "dof": "y"},
        "magnitude_mm": 1.0,
        "sign": "same",
        "ratio_input_to_output": 1.0,
        "label": "wizard-test-1x",
    }


def test_wizard_recommend_returns_200() -> None:
    resp = client.post("/api/wizard/recommend", json=_wli100_body())
    assert resp.status_code == 200


def test_wizard_recommend_schema_version() -> None:
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    assert data.get("schema_version") == 1


def test_wizard_recommend_returns_spec_hash() -> None:
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    assert isinstance(data.get("spec_hash"), str)
    assert len(data["spec_hash"]) == 12
    assert isinstance(data.get("spec"), dict)
    # The persisted spec should be retrievable via the existing endpoint.
    resp = client.get(f"/api/specs/{data['spec_hash']}")
    assert resp.status_code == 200


def test_wizard_recommend_includes_required_fields() -> None:
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    required = {
        "schema_version", "spec_hash", "spec", "warnings",
        "recommendations", "no_recommendations",
        "oracle_warning", "out_of_scope_summary",
    }
    assert required.issubset(set(data.keys())), f"missing: {required - set(data.keys())}"


def test_wizard_recommend_wli_100x_includes_lever_then_lever_ready() -> None:
    """A WLI 100:1 problem should recommend lever_then_lever as Family ready.

    The 60x40 wizard-test problem is INSIDE the policy ratio band (100 in
    [70, 130]) but the production seeds use an 80x80 domain. The supported-
    envelope check (added 2026-05-15) demotes the label by suffixing
    "(out of envelope)"; the primary label still starts with "Family ready"
    so consumers gating on the prefix continue to work.
    """
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    recs = data["recommendations"]
    assert recs, "expected at least one recommendation"
    by_fid = {r["family_id"]: r for r in recs}
    assert "lever_then_lever" in by_fid
    assert by_fid["lever_then_lever"]["ui_label"].startswith("Family ready")
    assert by_fid["lever_then_lever"]["has_production_seed"] is True
    assert by_fid["lever_then_lever"]["canvas_preset"] == "wli100"
    # Family ready entries must include rationale prose mentioning evidence
    assert "Production-credible" in by_fid["lever_then_lever"]["rationale"]


def test_wizard_recommend_parallel_guide_ready_for_1to1() -> None:
    data = client.post("/api/wizard/recommend", json=_para_y_body()).json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "parallel_guide" in by_fid
    assert by_fid["parallel_guide"]["ui_label"].startswith("Family ready")


def test_wizard_recommend_orders_ready_before_experimental() -> None:
    """Family ready entries must appear before Experimental in the list order.

    The envelope suffix ("(out of envelope)") rides on top of the
    `Family ready` prefix; the sort comparator collapses both onto the
    same rank, so envelope-mismatch entries still beat Experimental.
    """
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    labels = [r["ui_label"] for r in data["recommendations"]]

    def _idx_starts(prefix: str) -> int | None:
        for i, l in enumerate(labels):
            if l.startswith(prefix):
                return i
        return None
    ready_i = _idx_starts("Family ready")
    if ready_i is not None and "Experimental" in labels:
        assert ready_i < labels.index("Experimental")
    if ready_i is not None and "Search-eligible" in labels:
        assert ready_i < labels.index("Search-eligible")


def test_wizard_recommend_emits_no_recommendations_for_unsolvable_ratio() -> None:
    body = _wli100_body()
    body["ratio_input_to_output"] = 999.0  # outside research-tier cap
    data = client.post("/api/wizard/recommend", json=body).json()
    assert data["no_recommendations"] is True
    assert data["oracle_warning"], "expected oracle_warning when nothing applies"
    assert isinstance(data["out_of_scope_summary"], list)
    assert len(data["out_of_scope_summary"]) > 0


def test_wizard_recommend_validation_missing_mounts() -> None:
    body = _wli100_body()
    body.pop("mounts")
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 422
    assert "mount" in resp.text.lower()


def test_wizard_recommend_validation_negative_ratio() -> None:
    body = _wli100_body()
    body["ratio_input_to_output"] = -1.0
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 422


def test_wizard_recommend_each_rec_has_details_block() -> None:
    """Every recommendation must include a details block so the frontend's
    'Details' disclosure can render researcher-grade fields without N/A
    fallback. Pins the wizard <-> server contract for the disclosure UI."""
    data = client.post("/api/wizard/recommend", json=_wli100_body()).json()
    for rec in data["recommendations"]:
        assert "details" in rec, f"missing details on {rec['family_id']}"
        d = rec["details"]
        # ratio_band may be None for research-tier families; acceptance_tier may
        # be None too. The keys must be present.
        for k in ("acceptance_tier", "ratio_band", "production_seed_count", "oracle_reason"):
            assert k in d


def test_wizard_recommend_maximize_stroke_uses_unit_ratio() -> None:
    body = _wli100_body()
    body["ratio_input_to_output"] = 100.0
    body["maximize_stroke"] = True
    data = client.post("/api/wizard/recommend", json=body).json()
    # With maximize_stroke True, the synthesizer should treat ratio as 1.0;
    # parallel_guide should now be Ready instead of OOS.
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    assert "parallel_guide" in by_fid, (
        "maximize_stroke=True should default ratio to 1.0 -> parallel_guide applicable"
    )


# ---------------------------------------------------------------------------
# Frontend wiring (DOM-presence smoke)
# ---------------------------------------------------------------------------


def test_index_html_contains_landing_switcher() -> None:
    body = client.get("/").text
    assert 'id="landing-switcher"' in body
    assert 'id="switch-wizard"' in body
    assert 'id="switch-workbench"' in body


def test_index_html_contains_wizard_step_pills() -> None:
    body = client.get("/").text
    assert 'id="wizard-steps"' in body
    for n in (1, 2, 3, 4):
        assert f'data-wizstep="{n}"' in body


def test_index_html_contains_wizard_step_panels() -> None:
    body = client.get("/").text
    for n in (1, 2, 3, 4):
        assert f'data-wizpanel="{n}"' in body


def test_index_html_wizard_step1_inputs() -> None:
    body = client.get("/").text
    for fid in (
        "wiz-domain-w", "wiz-domain-h", "wiz-mount-style",
        "wiz-input-x", "wiz-input-y", "wiz-input-dof",
        "wiz-output-x", "wiz-output-y", "wiz-output-dof",
        "wiz-magnitude", "wiz-sign", "wiz-ratio", "wiz-maximize",
        "wiz-max-stress", "wiz-min-feat",
    ):
        assert f'id="{fid}"' in body, f"missing #{fid} in wizard step 1"


def test_index_html_wizard_step3_run_button() -> None:
    body = client.get("/").text
    assert 'id="wiz-run"' in body
    assert 'id="wiz-family-override"' in body
    assert 'id="wiz-unlock-family"' in body


def test_index_html_calls_wizard_recommend_endpoint() -> None:
    """The wizard JS must reference the server endpoint by exact URL so a
    future endpoint rename trips the smoke test."""
    body = client.get("/").text
    assert "/api/wizard/recommend" in body


def test_index_html_dynamic_family_filter_attribute() -> None:
    """Both family-filter selects must carry the data-family-filter-dynamic
    attribute so populateFamilyFilters() can find them."""
    body = client.get("/").text
    assert 'data-family-filter-dynamic="true"' in body
    # Hardcoded compound_only / lever_then_lever options should no longer be
    # baked into the HTML (they're populated at runtime). The catalog cards
    # may still reference family ids, but the <option> tags inside the family
    # filter selects must be absent.
    # Heuristic: confirm the filter selects have no inline <option>.
    # Find the cv-family-filter open tag and look at the first closing </select>
    # to ensure there's no inline option list.
    import re
    m = re.search(
        r'id="cv-family-filter"[^>]*>\s*(.*?)\s*</select>',
        body, re.DOTALL,
    )
    assert m is not None, "cv-family-filter select not found"
    inner = m.group(1)
    assert "<option" not in inner, f"cv-family-filter must not have inline options: {inner[:200]}"

    m2 = re.search(
        r'id="nr-family-filter"[^>]*>\s*(.*?)\s*</select>',
        body, re.DOTALL,
    )
    assert m2 is not None, "nr-family-filter select not found"
    inner2 = m2.group(1)
    assert "<option" not in inner2, f"nr-family-filter must not have inline options: {inner2[:200]}"


def test_index_html_populate_family_filters_call() -> None:
    """The boot block must invoke populateFamilyFilters()."""
    body = client.get("/").text
    assert "populateFamilyFilters" in body


def test_index_html_preserves_existing_family_catalog() -> None:
    """The advanced view still contains the workbench family catalog so the
    Phase 1 surface is not removed."""
    body = client.get("/").text
    assert 'id="family-catalog"' in body
    assert "Mechanism family catalog" in body
    assert "renderFamilyCatalog()" in body


# ---------------------------------------------------------------------------
# P1.2 — Manufacturing inputs propagated (regression)
# ---------------------------------------------------------------------------


def test_wizard_manufacturing_inputs_propagated() -> None:
    """Wizard body with explicit material/min_feature_mm/max_stress_mpa must
    propagate those values into the synthesized spec, not default to the
    hardcoded Al6061T6/0.3/0.5 values."""
    body = _wli100_body()
    # Use Al6061T6 with a non-default min_feature_mm; only one material is
    # supported by the physics compiler (Al6061T6), so keep the material the
    # same but vary the fabrication constraint so we can distinguish defaults.
    body["material"] = "Al6061T6"
    body["min_feature_mm"] = 0.5
    body["max_stress_mpa"] = 900.0
    data = client.post("/api/wizard/recommend", json=body).json()
    assert data.get("schema_version") == 1
    spec = data.get("spec", {})
    assert spec.get("material_name") == "Al6061T6"
    fab = spec.get("fabrication", {})
    assert fab.get("min_feature_mm") == 0.5, (
        f"Expected min_feature_mm=0.5 (user override); got {fab.get('min_feature_mm')!r}. "
        "Manufacturing inputs must propagate, not default to 0.3."
    )
    assert spec.get("max_stress_mpa") == 900.0, (
        f"Expected max_stress_mpa=900.0; got {spec.get('max_stress_mpa')!r}."
    )


def test_wizard_manufacturing_inputs_default_when_absent() -> None:
    """Wizard body without manufacturing fields must fall back to hardcoded
    defaults (backward compat for older clients)."""
    body = _wli100_body()
    # Ensure these keys are absent (the helper already omits them)
    body.pop("material", None)
    body.pop("min_feature_mm", None)
    body.pop("max_stress_mpa", None)
    data = client.post("/api/wizard/recommend", json=body).json()
    assert data.get("schema_version") == 1
    spec = data.get("spec", {})
    assert spec.get("material_name") == "Al6061T6"
    fab = spec.get("fabrication", {})
    assert fab.get("min_feature_mm") == 0.3


# ---------------------------------------------------------------------------
# P1.3 — Best-candidate sort uses real archive fields (regression)
# ---------------------------------------------------------------------------


def test_index_html_review_sort_uses_kinematic_quality() -> None:
    """The wizard review JS must sort by composite_objectives.kinematic_quality,
    NOT by combined_loss / score (which do not exist in the archive schema).
    Pins the exact sort comparator and asserts combined_loss / score are absent
    from executable sort code (a comment mentioning them is the only exception)."""
    body = client.get("/").text
    # The sort comparator must exist in exactly the form written in index.html.
    assert "composite_objectives.kinematic_quality" in body, (
        "index.html review sort must reference composite_objectives.kinematic_quality"
    )
    # combined_loss must not appear in any executable expression.  The only
    # permitted occurrence is a comment that explicitly marks it as a broken
    # field: "combined_loss / score do not exist".  Check every line that
    # contains combined_loss: it must be a comment line OR contain the safety
    # annotation "do not exist".
    bad_lines = [
        ln for ln in body.splitlines()
        if "combined_loss" in ln
        and "do not exist" not in ln
        and not ln.strip().startswith("//")
    ]
    assert bad_lines == [], (
        "combined_loss must only appear in the '// ... do not exist' comment; "
        f"found in non-comment executable lines: {bad_lines[:3]}"
    )


# ---------------------------------------------------------------------------
# P2.1 — Unsupported families disabled in populateFamilyFilters (regression)
# ---------------------------------------------------------------------------


def test_index_html_populate_family_filters_disables_unsupported() -> None:
    """populateFamilyFilters() must set opt.disabled = true for unsupported
    families so they appear in the dropdown but cannot be selected normally."""
    body = client.get("/").text
    assert "opt.disabled = true" in body, (
        "populateFamilyFilters must set opt.disabled=true for unsupported families"
    )
    assert "unsupported — research mode required" in body, (
        "Unsupported family tier hint must read 'unsupported — research mode required'"
    )


# ---------------------------------------------------------------------------
# P1.1 — "Family ready" label (regression — pins renamed label)
# ---------------------------------------------------------------------------


def test_index_html_family_ready_css_class_present() -> None:
    """The wizard CSS must define .wiz-rec-card.family-ready (green left border)
    so the renamed label renders correctly. .wiz-rec-card.ready must be absent
    (replaced by .family-ready)."""
    body = client.get("/").text
    assert ".wiz-rec-card.family-ready" in body, (
        "CSS must define .wiz-rec-card.family-ready for the renamed label"
    )
    assert ".wiz-rec-label-badge.family-ready" in body, (
        "CSS must define .wiz-rec-label-badge.family-ready"
    )


# ---------------------------------------------------------------------------
# Phase 3 (2026-05-15) — graphical canvas in Step 1
# ---------------------------------------------------------------------------


def test_index_html_step1_has_canvas_host() -> None:
    """Step 1 of the wizard must contain the canvas SVG/toolbar host
    containers so the live #cv-svg-wrap can be re-parented into them."""
    body = client.get("/").text
    assert 'id="wiz-canvas-host"' in body, "missing wiz-canvas-host in Step 1"
    assert 'id="wiz-canvas-toolbar-host"' in body, "missing wiz-canvas-toolbar-host"


def test_index_html_step1_has_refine_disclosure() -> None:
    """Step 1 must expose a 'Refine numerically' <details> disclosure that
    wraps the spatial fields (domain, mounts, input/output coords)."""
    body = client.get("/").text
    assert 'id="wiz-refine-disclosure"' in body
    assert "Refine numerically" in body
    assert "wiz-refine-body" in body


def test_index_html_step1_has_preset_dropdown_with_known_names() -> None:
    """The preset dropdown in Step 1 must list the same canonical preset
    names as the workbench canvas (blank + wli100/wli50/para_y/para_x)."""
    body = client.get("/").text
    assert 'id="wiz-preset"' in body, "missing #wiz-preset dropdown"
    for expected in (
        'value="wli100"', 'value="wli50"', 'value="para_y"', 'value="para_x"',
    ):
        assert expected in body, f"preset dropdown missing option {expected}"
    # Plain-language labels (so users see what they pick).
    assert "WLI 100x lever-then-lever" in body
    assert "1:1 parallel guide" in body


def test_index_html_wizard_canvas_remounts_on_view_switch() -> None:
    """activateLandingView must call _flexureCanvas.mountInto when wizard view
    activates, and restoreToWorkbench when workbench activates. This pins the
    re-parenting contract so the workbench canvas keeps working after switches."""
    body = client.get("/").text
    assert "mountInto" in body
    assert "restoreToWorkbench" in body
    # The view-switch handler must reference both names.
    assert "activateLandingView" in body


def test_index_html_flexure_canvas_exposes_state_api() -> None:
    """window._flexureCanvas must expose getState / setState / onChange so
    the wizard's Step 1 sync layer can stay current with canvas mutations."""
    body = client.get("/").text
    # These keys are on the object literal exposed by the canvas IIFE.
    assert "getState:" in body or "getState =" in body
    assert "setState:" in body or "setState =" in body
    assert "onChange:" in body or "onChange =" in body


def test_wizard_recommend_accepts_canvas_derived_payload() -> None:
    """A canvas-derived problem (built by walking mount_region + input_port +
    output_port elements) must POST cleanly to /api/wizard/recommend. This
    pins the contract that the client-side canvas->wizard-body translation
    in _canvasStateToWizardBody produces a server-acceptable payload."""
    # This is what _canvasStateToWizardBody emits for the WLI 100x preset.
    body = {
        "domain_width_mm": 60,
        "domain_height_mm": 40,
        "mounts": [
            {"x0": 0, "y0": 0, "x1": 10, "y1": 40},
            {"x0": 50, "y0": 0, "x1": 60, "y1": 40},
        ],
        "input_point": {"x": 25, "y": 5, "dof": "y"},
        "output_point": {"x": 25, "y": 35, "dof": "y"},
        "magnitude_mm": 1.0,
        "sign": "same",
        "ratio_input_to_output": 100.0,
        "label": "wizard-canvas-test",
    }
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["schema_version"] == 1
    assert isinstance(data["spec_hash"], str)
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    # A canvas-derived 100:1 problem must still recommend lever_then_lever.
    assert "lever_then_lever" in by_fid


def test_index_html_step1_submit_reads_canvas_state() -> None:
    """_readStep1 must consult window._flexureCanvas.getState() (canvas as
    primary input) and only fall back to the numeric fields when the canvas
    has no spatial elements. DOM-presence smoke check."""
    body = client.get("/").text
    assert "_canvasStateToWizardBody" in body, (
        "Step 1 must have a canvas-state -> wizard-body translator"
    )
    assert "_canvasHasMinimumElements" in body, (
        "Step 1 must guard the canvas-primary path on minimum-elements check"
    )
    # Canvas must drive the wizard read path (primary affordance).
    assert "window._flexureCanvas" in body


def test_index_html_step1_canvas_field_two_way_sync() -> None:
    """Canvas changes mirror into the numeric-refine fields and vice versa.
    The Wizard subscribes via _flexureCanvas.onChange and listens to field
    edits with _syncToCanvas."""
    body = client.get("/").text
    assert "_syncFromCanvas" in body
    assert "_syncToCanvas" in body


# ---------------------------------------------------------------------------
# P1 (2026-05-15 recheck) — max_stress_mpa propagates to --target-yield-mpa
# ---------------------------------------------------------------------------


def test_wizard_max_stress_propagates_to_target_yield() -> None:
    """max_stress_mpa posted to /api/wizard/recommend must be stored on the
    spec dict AND the _build_driver_argv helper must forward it as
    --target-yield-mpa so search actually uses the user's stress constraint."""
    from pathlib import Path
    import json

    body = _wli100_body()
    body["max_stress_mpa"] = 900.0
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    spec = data.get("spec", {})
    assert spec.get("max_stress_mpa") == 900.0, (
        f"max_stress_mpa must be stored on the spec dict; got {spec.get('max_stress_mpa')!r}"
    )

    # Verify the argv builder honours the value.
    from flexure_designer_gen3.server import _build_driver_argv, _DEFAULT_TARGET_YIELD_MPA

    dummy = Path("/tmp/dummy.json")
    argv = _build_driver_argv(
        spec_path=dummy,
        pop_size=12,
        n_gen=8,
        seed=42,
        progress_path=dummy,
        run_dir=dummy,
        topology_observation=False,
        family_filter=None,
        target_yield_mpa=900.0,
    )
    assert "--target-yield-mpa" in argv
    idx = argv.index("--target-yield-mpa")
    assert float(argv[idx + 1]) == 900.0, (
        f"--target-yield-mpa must equal 900.0; got {argv[idx+1]!r}"
    )

    # Default fallback when max_stress_mpa is absent.
    argv_default = _build_driver_argv(
        spec_path=dummy,
        pop_size=12,
        n_gen=8,
        seed=42,
        progress_path=dummy,
        run_dir=dummy,
        topology_observation=False,
        family_filter=None,
        target_yield_mpa=None,
    )
    idx2 = argv_default.index("--target-yield-mpa")
    assert float(argv_default[idx2 + 1]) == _DEFAULT_TARGET_YIELD_MPA, (
        f"default must be {_DEFAULT_TARGET_YIELD_MPA}; got {argv_default[idx2+1]!r}"
    )


# ---------------------------------------------------------------------------
# P2.1 (2026-05-15 recheck) — malformed manufacturing inputs return 422
# ---------------------------------------------------------------------------


def test_wizard_malformed_min_feature_returns_422() -> None:
    """POST with a non-numeric min_feature_mm must return 422, not silently
    fall back to the default."""
    body = _wli100_body()
    body["min_feature_mm"] = "not-a-number"
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 422, (
        f"Expected 422 for malformed min_feature_mm; got {resp.status_code}"
    )
    detail = resp.json()
    assert detail.get("field") == "min_feature_mm" or "min_feature_mm" in str(detail), (
        f"422 response must identify the bad field; got {detail!r}"
    )


def test_wizard_malformed_max_stress_returns_422() -> None:
    """POST with a negative max_stress_mpa must return 422."""
    body = _wli100_body()
    body["max_stress_mpa"] = -1.0
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 422, (
        f"Expected 422 for negative max_stress_mpa; got {resp.status_code}"
    )
    detail = resp.json()
    assert detail.get("field") == "max_stress_mpa" or "max_stress_mpa" in str(detail), (
        f"422 response must identify the bad field; got {detail!r}"
    )


def test_wizard_absent_manufacturing_uses_defaults() -> None:
    """POST with no manufacturing fields must succeed (200) and apply defaults.
    Backward-compat: older clients that omit these fields must not break."""
    body = _wli100_body()
    body.pop("material", None)
    body.pop("min_feature_mm", None)
    body.pop("max_stress_mpa", None)
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    spec = resp.json().get("spec", {})
    assert spec.get("material_name") == "Al6061T6"
    assert spec.get("fabrication", {}).get("min_feature_mm") == 0.3
    assert "max_stress_mpa" not in spec, (
        "max_stress_mpa must be absent from spec when not provided by client"
    )


# ---------------------------------------------------------------------------
# P1.1 — input_force_n wired end-to-end (reviewer finding 2026-05-16)
# ---------------------------------------------------------------------------


def test_wizard_recommend_uses_input_force_n() -> None:
    """POST with input_force_n=75.0 must carry that value into the synthesized
    spec's load_cases[0] force entry (not hardcode 5.0 N)."""
    body = _wli100_body()
    body["input_force_n"] = 75.0
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    spec = resp.json().get("spec", {})
    load_cases = spec.get("load_cases", [])
    assert load_cases, "spec must have at least one load_case"
    forces = load_cases[0].get("forces", [])
    assert forces, "load_case must have at least one force entry"
    actual_force = float(forces[0][2])
    assert actual_force == 75.0, (
        f"load_cases[0].forces[0][2] must be 75.0 (input_force_n); got {actual_force}"
    )


def test_wizard_recommend_defaults_input_force_to_5n_when_absent() -> None:
    """POST without input_force_n must fall back to 5.0 N (backward compat
    for clients that pre-date this field)."""
    body = _wli100_body()
    body.pop("input_force_n", None)
    resp = client.post("/api/wizard/recommend", json=body)
    assert resp.status_code == 200, resp.text
    spec = resp.json().get("spec", {})
    forces = spec.get("load_cases", [{}])[0].get("forces", [])
    assert forces, "load_case must have at least one force entry"
    actual_force = float(forces[0][2])
    assert actual_force == 5.0, (
        f"load_cases[0].forces[0][2] must default to 5.0 N when input_force_n absent; "
        f"got {actual_force}"
    )


def test_index_html_wizard_step1_has_input_force_field() -> None:
    """Step 1 of the wizard must expose an input-force numeric input so users
    can set the force budget before searching."""
    body = client.get("/").text
    assert 'id="wiz-input-force"' in body, "missing #wiz-input-force in wizard step 1"
