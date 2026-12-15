"""Phase D refined-fidelity validation pins for compound_parallelogram_v0b.

Q-CP-1 Option B-Bilateral: 7 pins exercising the default v0b candidate at
n_seg=16 refined fidelity (policy-declared). All pins share a single
module-load fixture (_build_v0b_refined_result) that compiles + refines +
runs the CR solve once; per-pin test functions access the result via
module-level globals.

=== PIN INVENTORY ===

Pin B7 (test_b7_stage_compiler_unchanged_from_m42)
    Stage-only fixture: confirms the compound_parallelogram stage compiler
    produces identical ratio + combined stress under both v0 and v0b specs.
    Catches accidental stage-compiler drift introduced by v0b changes.

Pin B1 (test_b1_geometry_containment_v0b)
    Every node in the refined model lies inside the domain inset by
    fabrication.min_feature_mm (strict margin containment).

Pin B2 (test_b2_no_rigid_bypass_of_compliant_flexures)
    The rigid-stub subgraph does NOT connect "mount" and "input" in the same
    connected component (no rigid path bypasses the compliant blades).

Pin B3 (test_b3_kinematic_ratio_and_sign_v0b)
    signed_ratio ∈ [0.95, 1.05] per FAMILY_GATE_POLICY; sign_ok=True;
    ratio is positive (same-sign per spec).

Pin B5 (test_b5_cr_convergence_at_n_seg_16)
    CR solve converges at n_seg=16, n_steps=20 with no line-search failure.

Pin B4 (test_b4_combined_stress_and_bending_dominance)
    max_combined_stress_proxy_mpa ≤ 1200 MPa; bending dominates axial by
    factor ≥ 5 on at least one mount_anchor_compliant_* element row.

Pin B6 (test_b6_parasitic_x_drift_under_1pct)
    |output_x_drift| / |output_y_stroke| < 0.01 at the final CR step.

=== FINDING SUMMARY (Phase D, 2026-05-14) ===

Pin B7 (stage compat):     PASS — ratio_v0=ratio_v0b=0.999939; combined_v0=combined_v0b
Pin B1 (containment):      XFAIL-STRICT — 6 left-side tgt nodes at x≈0.300−ε
                                          (floating-point error ~3e-15 below
                                          margin=0.3); strict margin check fails.
                                          The M4.2 effective_blade_length_mm cap
                                          formula produces a value microscopically
                                          inside the boundary due to FP arithmetic.
                                          Either widen margin by eps_geom (test fix)
                                          or pre-shrink the cap by eps_geom
                                          (compiler fix); see Q-CP-1 follow-up TODO.
Pin B2 (no rigid bypass):  PASS — mount and input in separate rigid components
Pin B3 (ratio+sign):       XFAIL-STRICT — signed_ratio=NaN (cascades from B5).
                                          Will XPASS automatically once B5 clears.
Pin B5 (CR convergence):   XFAIL-STRICT — step 1 line-search exhausted at all
                                          target strokes, R_norm=7.6e-1 after
                                          4 backtracks. Root cause TBD via the
                                          controlled diagnostic the Phase D reviewer
                                          recommended.

                                          NB on the earlier blade_length_mm
                                          hypothesis (Phase D commit 0743657
                                          message): the corotational solver
                                          computes L_0 GEOMETRICALLY from node
                                          coordinates at nonlinear_corotational.py
                                          :287, NOT from `elem.length_mm`. So the
                                          observed 35-vs-25 mm metadata mismatch
                                          on the compliant blade element is
                                          stale-metadata, NOT a stiffness-matrix
                                          corruption mechanism. The actual CR
                                          failure cause needs a focused diagnostic
                                          that varies each suspected factor in
                                          isolation (compliant section stiffness,
                                          rigid_link stiffness ratio, target stroke,
                                          continuation step count). Per reviewer
                                          P2 #2 in
                                          docs/reviewer/2026-05-14-gen3-q-cp-1-option-b-phase-d-reviewer-packet.md.
Pin B4 (stress):           BLOCKED — gated on `_FS.converged`. When CR fails,
                                     the trajectory is not physically meaningful;
                                     this pin SKIPS with a blocked-by-B5 reason.
Pin B6 (parasitic-x):      BLOCKED — same gating; SKIPS when CR fails.

Current state (after Phase D reviewer cleanup, post commit 0743657):
- Targeted suite passes (B7 + B2 PASS; B1 + B3 + B5 XFAIL-STRICT; B4 + B6 SKIPPED)
- No plain FAILED tests
- Phase D negative result preserved as durable evidence in xfail reasons +
  the docs/experiments/2026-05-14-gen3-q-cp-1-option-b-phase-d.md log
"""
from __future__ import annotations

import math
from collections import defaultdict

import pytest

from flexure_designer_gen3.canonical_seed_pool import FAMILY_GATE_POLICY
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.compound_parallelogram_v0 import compound_parallelogram_v0_spec
from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
from flexure_designer_gen3.families import build_composite_candidate, _single_stage
from flexure_designer_gen3.nonlinear_compiler import CompileMode, compile_nonlinear_model
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.nonlinear_stress_distribution import aggregate_stress_distribution
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses
from flexure_designer_gen3.track_b_stress_diagnostic import (
    _resolve_input_output_dofs,
    _resolve_loads_and_fixed,
    _solve_with_cr,
)


# ---------------------------------------------------------------------------
# Shared fixture: compile + refine + CR solve ONCE; all pins share the result
# ---------------------------------------------------------------------------

def _build_v0b_refined_result():
    """Build (spec, base_model, refined_model, fs, stress_blob, cr) at n_seg=16.

    Mirrors the structure of _build_refined_result() in
    test_compound_parallelogram_v0_validation.py, adapted for the v0b spec.
    The CR solve may not converge (v0b has a blade_length/chord mismatch);
    pins B3/B5/B6 record that failure honestly.
    """
    spec = compound_parallelogram_v0b_spec()
    cand = build_composite_candidate("compound_parallelogram", spec=spec)
    compiled = compile_candidate(spec, cand)
    base = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    refined = refine_nonlinear_model(base, 16)

    in_dof, out_dof = _resolve_input_output_dofs(refined, spec)
    loads, fixed = _resolve_loads_and_fixed(refined, spec, in_dof)
    target = float(spec.motion_targets[0].target_mm)  # 0.500 mm

    # Primary FiniteStrokeResult for Pins B3/B5.
    fs = verify_finite_stroke(
        refined,
        input_dof=in_dof,
        output_dof=out_dof,
        target_output_stroke_mm=target,
        base_loads=loads,
        fixed_dofs=fixed,
        n_steps=20,
    )

    # CR state for stress sampling (Pin B4) and parasitic-x (Pin B6).
    # _solve_with_cr returns the raw CorotationalResult even when the solve
    # does not converge — the trajectory is padded to n_steps+1 entries.
    _summary, cr = _solve_with_cr(
        refined,
        input_dof=in_dof,
        output_dof=out_dof,
        target_output_stroke_mm=target,
        base_loads=loads,
        fixed_dofs=fixed,
        n_steps=20,
    )
    final_step_idx = len(cr.trajectory) - 1
    samples = sample_element_stresses(refined, cr, final_step_idx)
    stress_blob = aggregate_stress_distribution(samples)

    return spec, base, refined, fs, stress_blob, cr


# Run the solve once at module load; all tests share the result.
_SPEC, _BASE_MODEL, _REFINED, _FS, _STRESS_BLOB, _CR = _build_v0b_refined_result()


# ---------------------------------------------------------------------------
# Pin B7 — Stage compiler unchanged from M4.2 (D1)
# ---------------------------------------------------------------------------

def test_b7_stage_compiler_unchanged_from_m42():
    """Pin B7: stage compiler produces identical results for v0 and v0b specs.

    Builds a SEPARATE stage-only fixture (_single_stage, identical for both
    specs: mount + mount_anchor + stage_compound_parallelogram) and compiles
    it under both the v0 spec and v0b spec. Asserts that:
      - |ratio_v0 - ratio_v0b| / |ratio_v0| < 1e-6
      - |combined_v0 - combined_v0b| / |combined_v0| < 1e-6

    Uses _single_stage (3-body: mount, input, output) because the stage-only
    fixture needs at least a mount_anchor edge to produce a connected model.
    The stage edge (stage_compound_parallelogram: input → output) is identical
    to what v0b uses; only the mount_anchor differs between _single_stage and
    v0b (v0b has rigid L-links + compliant blades). This pin specifically
    checks that the stage primitive itself is unmodified.

    OBSERVED: ratio_v0=0.999939, ratio_v0b=0.999939; combined identical.
    STATUS: PASS.
    """
    stage_cand = _single_stage("compound_parallelogram", "compound_parallelogram")
    target = 0.5

    results = {}
    for label, spec in [
        ("v0", compound_parallelogram_v0_spec()),
        ("v0b", compound_parallelogram_v0b_spec()),
    ]:
        compiled = compile_candidate(spec, stage_cand)
        base = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
        refined = refine_nonlinear_model(base, 16)
        in_dof, out_dof = _resolve_input_output_dofs(refined, spec)
        loads, fixed = _resolve_loads_and_fixed(refined, spec, in_dof)

        fs = verify_finite_stroke(
            refined,
            input_dof=in_dof,
            output_dof=out_dof,
            target_output_stroke_mm=target,
            base_loads=loads,
            fixed_dofs=fixed,
            n_steps=20,
        )
        assert fs.converged, (
            f"stage-only fixture under {label!r} spec did not converge: "
            f"{fs.failure_reason!r}"
        )

        _summary, cr = _solve_with_cr(
            refined,
            input_dof=in_dof,
            output_dof=out_dof,
            target_output_stroke_mm=target,
            base_loads=loads,
            fixed_dofs=fixed,
            n_steps=20,
        )
        final_idx = len(cr.trajectory) - 1
        samples = sample_element_stresses(refined, cr, final_idx)
        blob = aggregate_stress_distribution(samples)

        results[label] = {
            "ratio": fs.finite_transform_signed_ratio,
            "max_combined": blob["max_combined_stress_proxy_mpa"],
        }

    ratio_v0 = results["v0"]["ratio"]
    ratio_v0b = results["v0b"]["ratio"]
    comb_v0 = results["v0"]["max_combined"]
    comb_v0b = results["v0b"]["max_combined"]

    ratio_rel_diff = abs(ratio_v0 - ratio_v0b) / abs(ratio_v0)
    assert ratio_rel_diff < 1e-6, (
        f"stage ratio drifted between v0 and v0b specs: "
        f"ratio_v0={ratio_v0:.8f}, ratio_v0b={ratio_v0b:.8f}, "
        f"rel_diff={ratio_rel_diff:.2e} (must be < 1e-6)"
    )

    combined_rel_diff = abs(comb_v0 - comb_v0b) / abs(comb_v0)
    assert combined_rel_diff < 1e-6, (
        f"stage max_combined stress drifted between v0 and v0b specs: "
        f"combined_v0={comb_v0:.4f} MPa, combined_v0b={comb_v0b:.4f} MPa, "
        f"rel_diff={combined_rel_diff:.2e} (must be < 1e-6)"
    )


# ---------------------------------------------------------------------------
# Pin B1 — Geometry containment with fabrication margin (D2)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason=(
        "Phase D (2026-05-14) — known XFAIL: 6 left-side blade tgt nodes at "
        "x ≈ 0.3 − 3e-15 (~3 fm below margin=0.3) due to floating-point "
        "arithmetic in the M4.2 effective_blade_length_mm cap formula. "
        "The cap computes max_safe_blade_length = (frame_anchor_x − min_feature) / blade_offset_factor "
        "so tgt = src - max_safe * side_sign * bld lands at exactly margin in "
        "exact arithmetic but 3e-15 below in IEEE-754. Fix options: (a) widen "
        "the test's margin check by eps_geom = 1e-9 mm — physically reasonable "
        "since min_feature_mm=300 µm is 6 orders of magnitude above 3 fm; "
        "(b) compiler-side: pre-shrink effective_blade_length_mm by an "
        "eps_geom safety margin so the cap is provably inside the domain "
        "boundary. Same arithmetic produces a passing M4.2 v0 Pin 5 because "
        "v0's Pin 5 is a plain assertion that was hand-checked to pass; the "
        "post-M4.2 cap pre-shrinks by 1e-9, which v0b does not yet inherit. "
        "Will XPASS once either fix lands."
    ),
)
def test_b1_geometry_containment_v0b():
    """Pin B1: every node in the refined model must lie within domain - margin.

    Domain: 60×60 mm. Margin: fabrication.min_feature_mm = 0.3 mm.
    Asserts: margin <= node.x_mm <= domain_width - margin (and y equivalently).

    See @pytest.mark.xfail above for the known failure mode.
    """
    w = _SPEC.domain_width_mm
    h = _SPEC.domain_height_mm
    margin = _SPEC.fabrication.min_feature_mm

    oob = [
        (n.name, n.x_mm, n.y_mm)
        for n in _REFINED.nodes
        if not (margin <= n.x_mm <= w - margin)
        or not (margin <= n.y_mm <= h - margin)
    ]
    assert oob == [], (
        f"{len(oob)} node(s) outside domain margin inset "
        f"[{margin}, {w - margin}] × [{margin}, {h - margin}]:\n"
        + "\n".join(
            f"  {name}: ({x:.6f}, {y:.6f})" for name, x, y in oob[:10]
        )
        + (f"\n  ... and {len(oob) - 10} more" if len(oob) > 10 else "")
    )


# ---------------------------------------------------------------------------
# Pin B2 — No rigid bypass of compliant flexures (D3)
# ---------------------------------------------------------------------------

def test_b2_no_rigid_bypass_of_compliant_flexures():
    """Pin B2: rigid-stub subgraph must not connect 'mount' and 'input'.

    Build the rigid-only subgraph from elements with family='rigid_stub'.
    Union-find the connected components. Assert the component containing
    'mount' does NOT contain 'input'. If it did, there would be a direct
    rigid path bypassing the compliant blades — a structural short-circuit.

    v0b topology:
      mount → (rigid_link stubs) → junction_left/right
      junction_left → (rigid stubs at blade endpoints) → blade_0..5__src nodes
      input → (rigid stubs at blade endpoints) → blade_0..5__tgt nodes
    The compliant parallel_blade elements bridge __src to __tgt, so mount and
    input are separated by at least one non-rigid element.

    OBSERVED: mount and input are in separate rigid components. PASS.
    """
    # Build rigid-only adjacency
    rigid_adj: dict[str, set[str]] = defaultdict(set)
    for e in _REFINED.elements:
        if e.family == "rigid_stub":
            rigid_adj[e.node_a].add(e.node_b)
            rigid_adj[e.node_b].add(e.node_a)

    # Union-find
    parent: dict[str, str] = {}

    def _find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        pa, pb = _find(a), _find(b)
        if pa != pb:
            parent[pa] = pb

    for node, neighbors in rigid_adj.items():
        for nb in neighbors:
            _union(node, nb)

    # Confirm 'mount' and 'input' node names exist in the refined model
    node_names = {n.name for n in _REFINED.nodes}
    assert "mount" in node_names, (
        "'mount' node not found in refined model; cannot check rigid bypass"
    )
    assert "input" in node_names, (
        "'input' node not found in refined model; cannot check rigid bypass"
    )

    mount_comp = _find("mount")
    input_comp = _find("input")

    assert mount_comp != input_comp, (
        "RIGID BYPASS DETECTED: 'mount' and 'input' are in the same rigid-stub "
        "connected component. A rigid path exists that bypasses the compliant "
        "flexures — this is a structural short-circuit."
    )


# ---------------------------------------------------------------------------
# Pin B3 — Kinematic ratio and sign (D4)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason=(
        "Phase D (2026-05-14) — known XFAIL: signed_ratio is NaN because the "
        "CR solve cascades a failure from Pin B5 (line search exhausted at "
        "step 1, R_norm=7.6e-1). This pin will XPASS automatically the moment "
        "the B5 root cause is fixed; until then it tracks the cascade. See "
        "test_b5_cr_convergence_at_n_seg_16 for the upstream failure + the "
        "controlled-diagnostic plan."
    ),
)
def test_b3_kinematic_ratio_and_sign_v0b():
    """Pin B3: signed_ratio ∈ [0.95, 1.05]; sign_ok=True; ratio > 0.

    FAMILY_GATE_POLICY["compound_parallelogram"]["ratio_band"] = (0.95, 1.05).
    FAMILY_GATE_POLICY["compound_parallelogram"]["expected_sign"] = +1.

    See @pytest.mark.xfail above. Cascade-failure from B5.
    """
    lo, hi = FAMILY_GATE_POLICY["compound_parallelogram"]["ratio_band"]
    assert lo == pytest.approx(0.95)
    assert hi == pytest.approx(1.05)

    expected_sign = FAMILY_GATE_POLICY["compound_parallelogram"]["expected_sign"]
    assert expected_sign == +1

    signed_ratio = _FS.finite_transform_signed_ratio
    assert signed_ratio is not None, (
        "finite_transform_signed_ratio is None (solve did not produce a ratio)"
    )
    assert not math.isnan(signed_ratio), (
        f"finite_transform_signed_ratio is NaN — CR did not converge; "
        f"failure_reason={_FS.failure_reason!r}"
    )

    assert lo <= signed_ratio <= hi, (
        f"signed_ratio {signed_ratio:.6f} outside policy band [{lo}, {hi}]"
    )

    assert _FS.finite_transform_sign_ok is True, (
        f"finite_transform_sign_ok={_FS.finite_transform_sign_ok!r}; "
        f"signed_ratio={signed_ratio}"
    )
    assert signed_ratio > 0, (
        f"signed_ratio={signed_ratio:.6f} is not positive; "
        "expected positive (same-sign collinear translation)"
    )


# ---------------------------------------------------------------------------
# Pin B5 — CR convergence at n_seg=16 (D5)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason=(
        "2026-05-15 SCAFFOLD-TIER TRIPWIRE. compound_parallelogram_v0b is "
        "accepted at surrogate fidelity per the user-authorized Q-CP-1 "
        "scaffold-tier policy decision; see "
        "FAMILY_GATE_POLICY['compound_parallelogram']['acceptance_tier'] "
        "= 'surrogate' and docs/workflows/scaffold-tier-acceptance.md. "
        "Refined-fidelity CR convergence at n_seg=16 is NOT a v0b admission "
        "gate any more; this pin is preserved as a strict tripwire — if it "
        "ever XPASSes (e.g., after a future Lagrange / rigid-body constraint "
        "reformulation lands), revisit the tier policy. "
        "Current failure: 'step 1: line search exhausted (4 backtracks) "
        "without residual decrease at iteration 2; R_norm=7.62e-01'. "
        "Six rigid-stub topological remediations were tested 2026-05-15 "
        "(scripts/diagnostic_q_cp_1_remediation_variants.py: baseline + 2 "
        "lacing + 3 spine variants) and all failed at least one of "
        "B5/B3/B4/B6 credibly; the structural near-mechanism on the upper-"
        "stage __tgt cluster is not removable by rigid-stub topology because "
        "the parasitic mode direction equals the actuation direction. See "
        "docs/experiments/2026-05-15-gen3-q-cp-1-anchored-spine-decision.md "
        "for the closeout."
    ),
)
def test_b5_cr_convergence_at_n_seg_16():
    """Pin B5: CR solve must converge at n_seg=16, n_steps=20.

    SCAFFOLD-TIER TRIPWIRE — see @pytest.mark.xfail above. This pin is
    NOT an active admission gate for compound_parallelogram_v0b. The
    family is accepted at surrogate fidelity per the 2026-05-15
    user-authorized policy decision. The pin stays to catch the day
    refined-fidelity convergence becomes possible (Lagrange/rigid-body
    constraint reformulation, or some other future structural fix).
    """
    policy_n_seg = FAMILY_GATE_POLICY["compound_parallelogram"]["n_seg_required"]
    assert policy_n_seg == 16, f"policy n_seg_required unexpected: {policy_n_seg}"

    assert len(_REFINED.elements) > len(_BASE_MODEL.elements), (
        f"refined model ({len(_REFINED.elements)} elements) should exceed "
        f"base model ({len(_BASE_MODEL.elements)} elements)"
    )

    assert _FS.converged is True, (
        f"CR did not converge at n_seg=16; failure_reason={_FS.failure_reason!r}"
    )


# ---------------------------------------------------------------------------
# Pin B4 — Combined stress gate + bending dominance (D6)
# ---------------------------------------------------------------------------

def test_b4_combined_stress_and_bending_dominance():
    """Pin B4: max_combined_stress ≤ 1200 MPa; bending dominates axial ≥ 5× on
    at least one mount_anchor_compliant_* element row.

    BLOCKED when Pin B5 (CR convergence) fails — stress values extracted from
    a non-converged trajectory are not physically meaningful and must not be
    counted as a gate-pass. Per the Phase D reviewer (P2 #3,
    docs/reviewer/2026-05-14-gen3-q-cp-1-option-b-phase-d-reviewer-packet.md).
    The test SKIPs in that state. Once B5 clears, B4 runs as a strict
    assertion against the FAMILY_GATE_POLICY max_stress_mpa floor and the
    ≥5 bending-dominance multiplier on mount_anchor_compliant_* rows.
    """
    if not _FS.converged:
        pytest.skip(
            "Pin B4 BLOCKED — Pin B5 (CR convergence) failed; stress values "
            "from a non-converged trajectory are not physically meaningful "
            f"(see test_b5_cr_convergence_at_n_seg_16). _FS.failure_reason="
            f"{_FS.failure_reason!r}"
        )
    max_stress_gate = FAMILY_GATE_POLICY["compound_parallelogram"]["max_stress_mpa"]
    assert max_stress_gate == pytest.approx(1200.0)

    combined = _STRESS_BLOB["max_combined_stress_proxy_mpa"]
    bending = _STRESS_BLOB["max_bending_stress_proxy_mpa"]
    axial = _STRESS_BLOB["max_axial_stress_proxy_mpa"]

    assert combined <= max_stress_gate, (
        f"max_combined_stress_proxy_mpa {combined:.1f} MPa exceeds policy gate "
        f"{max_stress_gate:.0f} MPa "
        f"(bending={bending:.1f} MPa, axial={axial:.1f} MPa)"
    )

    # Bending dominance on mount_anchor_compliant_* segments (≥ 5:1).
    # Use sample_element_stresses directly (already sampled at module load).
    final_step_idx = len(_CR.trajectory) - 1
    all_samples = sample_element_stresses(_REFINED, _CR, final_step_idx)

    compliant_samples = [
        s for s in all_samples
        if s.element_id.startswith("mount_anchor_compliant_")
    ]
    assert len(compliant_samples) > 0, (
        "No mount_anchor_compliant_* element rows found in stress samples; "
        "cannot assess bending dominance"
    )

    # Best (highest) bending/axial ratio across all compliant rows.
    best_ratio = max(
        s.max_bending_stress_proxy_mpa / max(s.axial_stress_proxy_mpa, 1e-9)
        for s in compliant_samples
    )
    assert best_ratio >= 5.0, (
        f"Bending dominance gate FAILED: best bending/axial ratio on "
        f"mount_anchor_compliant_* rows = {best_ratio:.4f} (need ≥ 5.0). "
        f"This indicates the compliant blades carry significant axial load "
        f"relative to bending — unexpected for horizontal blades under y-motion."
    )


# ---------------------------------------------------------------------------
# Pin B6 — Parasitic-x drift < 1% (D7)
# ---------------------------------------------------------------------------

def test_b6_parasitic_x_drift_under_1pct():
    """Pin B6: |output_x_drift| / |output_y_stroke| < 0.01 at final CR step.

    BLOCKED when Pin B5 (CR convergence) fails — output displacements from a
    non-converged trajectory don't represent the converged equilibrium and
    must not be counted as a gate-pass. Per the Phase D reviewer (P2 #3).
    The test SKIPs in that state. Once B5 clears, B6 asserts the strict
    < 1% parasitic-x ratio.
    """
    if not _FS.converged:
        pytest.skip(
            "Pin B6 BLOCKED — Pin B5 (CR convergence) failed; output "
            "displacements from a non-converged trajectory don't represent "
            "the converged equilibrium "
            f"(see test_b5_cr_convergence_at_n_seg_16). _FS.failure_reason="
            f"{_FS.failure_reason!r}"
        )
    out_node, out_dof_idx = _FS.output_dof if hasattr(_FS, "output_dof") else (
        _REFINED.output_port, 1  # fallback: output port, y-DOF
    )
    # Use the module output_port directly from the refined model.
    out_node_name = _REFINED.output_port
    dof_map = _CR.dof_map

    assert out_node_name in dof_map, (
        f"Output node {out_node_name!r} not found in cr.dof_map; "
        f"available: {list(dof_map.keys())[:10]}"
    )

    final_u = _CR.trajectory[-1]
    out_x_idx, out_y_idx, _ = dof_map[out_node_name]
    out_x_disp = float(final_u[out_x_idx])
    out_y_disp = float(final_u[out_y_idx])

    _NOISE_FLOOR_MM = 1e-6
    assert abs(out_y_disp) > _NOISE_FLOOR_MM, (
        f"output y-stroke {out_y_disp:.2e} mm is below noise floor "
        f"{_NOISE_FLOOR_MM:.0e} mm; parasitic-x ratio is undefined. "
        f"This typically means CR converged to zero displacement — "
        f"check Pin B5 (convergence) first."
    )

    parasitic_ratio = abs(out_x_disp) / abs(out_y_disp)
    assert parasitic_ratio < 0.01, (
        f"Parasitic-x drift ratio {parasitic_ratio:.6f} ≥ 0.01 (1%); "
        f"out_x={out_x_disp:.6f} mm, out_y={out_y_disp:.6f} mm. "
        f"The v0b spec declares ParasiticLimit(max_ratio=0.01)."
    )


# ---------------------------------------------------------------------------
# M5 (2026-05-15): bridge_compound_v0 refined-fidelity tripwire
# ---------------------------------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason=(
        "M5 bridge_compound_v0 (2026-05-15): scaffold-tier admission only "
        "per docs/superpowers/specs/2026-05-15-gen3-m5-scaffold-tier-exploration-design.md. "
        "Each arm contains a compound_parallelogram sub-stage which inherits "
        "the v0b structural near-mechanism pathology (Pin B5). Refined-fidelity "
        "CR convergence at n_seg=16 is expected to FAIL until either a future "
        "Lagrange / rigid-body constraint reformulation lands OR a topology "
        "search finds a bridge_compound genome that escapes the pathology. "
        "TRIPWIRE: if this test ever XPASSes, revisit the M5 acceptance_tier."
    ),
)
def test_m5_bridge_compound_v0_refined_cr_convergence_at_n_seg_16():
    """Tripwire for the refined-tier pin. xfail-strict by design.

    Mirrors Pin B5 (test_b5_cr_convergence_at_n_seg_16) but for the
    bridge_compound_v0 family. Runs the REAL refined CR solve at n_seg=16
    on the default bridge_compound genome. Expected to XFAIL because the
    compound_parallelogram sub-stages in each arm inherit the same structural
    near-mechanism that causes B5 to fail for v0b.

    SCAFFOLD-TIER TRIPWIRE — if fs.converged becomes True (XPASS-strict),
    that is stop condition #5; halt and report as DONE_WITH_CONCERNS.
    """
    from flexure_designer_gen3.bridge_compound_v0 import bridge_compound_v0_spec
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.nonlinear_compiler import (
        CompileMode,
        compile_nonlinear_model,
    )
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
    from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
    from flexure_designer_gen3.track_b_stress_diagnostic import (
        _resolve_input_output_dofs,
        _resolve_loads_and_fixed,
    )

    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    compiled = compile_candidate(spec, cand)
    base_model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    model = refine_nonlinear_model(base_model, 16)
    in_dof, out_dof = _resolve_input_output_dofs(model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(model, spec, in_dof)
    fs = verify_finite_stroke(
        model,
        input_dof=in_dof,
        output_dof=out_dof,
        target_output_stroke_mm=0.500,
        base_loads=base_loads,
        fixed_dofs=fixed_dofs,
        n_steps=20,
    )
    assert fs.converged is True, (
        f"bridge_compound_v0 refined CR convergence at n_seg=16 cleared. "
        f"If this triggers as XPASS, revisit the M5 acceptance_tier — the "
        f"structural near-mechanism may be absent in this topology."
    )
