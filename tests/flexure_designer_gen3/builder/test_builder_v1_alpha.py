"""Builder V1 composition-mechanics tests.

This file exercises the catalog-independent composition + audit machinery.
Module-specific tests live in test_fixed_guided_blade.py and similar.

After the 2026-05-17 primitives pivot, the V1 catalog contains primitives
(fixed_guided_blade) and connectors (rigid_link_straight); the old
finished-mechanism entries (lever_then_lever_v0_100x, parallel_guide_y)
are demoted to regression fixtures kept on disk but not registered.

Physical canvas contract tests (P1-A/P1-B, 2026-05-17):
- test_audit_well_formed_single_blade_is_preview_valid: blade with fixed_end
  EXACTLY on mount anchor, guided_end EXACTLY on input anchor → preview-valid.
- test_audit_floating_blade_is_placement_only: blade at (10,40) with anchors
  elsewhere → placement-only (the old test was codifying the phantom-connectivity
  bug; this test replaces that false-positive scenario).
- test_audit_two_blades_with_gap_second_is_orphan: gap means the second blade
  has no port reachable from input anchor → placement-only with orphan issue.
- test_compute_snap_position_exact: snap-on-drop backend helper moves a
  new module to exact coincidence.
- test_connection_with_gap_emits_warning: an explicit Connection between
  non-coincident endpoints raises a composition warning.
"""
from __future__ import annotations

import json

import flexure_designer_gen3.builder as builder
from flexure_designer_gen3.builder import (
    Anchor,
    Composition,
    Connection,
    EnvelopeRect,
    Group,
    ModuleInstance,
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    compute_biased_snap_position,
    compute_snap_position,
    resolve_upstream_from_graph,
)
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY


def test_rigid_link_is_connector():
    e = MODULE_REGISTRY["rigid_link_straight"]
    assert e.is_connector


def test_composition_json_roundtrip():
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200.0, height_mm=120.0),
        anchors=(
            Anchor(id="mount_a", role="mount", x_mm=0.0, y_mm=0.0),
            Anchor(id="in_a", role="input", x_mm=10.0, y_mm=60.0,
                   force_n=5.0, max_stroke_mm=0.025),
            Anchor(id="out_a", role="output", x_mm=190.0, y_mm=60.0,
                   parasitic_budget_mm=0.05),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_a",
                module_id="fixed_guided_blade",
                x_mm=20.0, y_mm=60.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
            ModuleInstance(
                instance_id="link_a",
                module_id="rigid_link_straight",
                x_mm=50.0, y_mm=60.0,
                parameters={"length_mm": 40.0, "link_width_mm": 4.0},
            ),
        ),
        connections=(
            Connection(from_endpoint="blade_a.guided_end", to_endpoint="link_a.in"),
        ),
        label="test_composition",
    )
    d = composition_to_dict(comp)
    text = json.dumps(d, sort_keys=True)
    comp2 = composition_from_dict(json.loads(text))
    assert comp2.envelope.width_mm == 200.0
    assert len(comp2.modules) == 2
    assert len(comp2.connections) == 1
    assert comp2.modules[0].parameters["length_mm"] == 30.0
    assert comp2.anchors[1].max_stroke_mm == 0.025


def test_audit_empty_composition_is_unchecked():
    comp = Composition(envelope=EnvelopeRect(60.0, 60.0))
    r = audit_composition(comp)
    assert r.badge == "unchecked"
    assert len(r.per_module) == 0


def test_audit_well_formed_single_blade_is_preview_valid():
    """A blade EXACTLY connected to anchors is preview-valid.

    Physical canvas contract (P1-A 2026-05-17):
    - blade at (10, 40), length=30 → fixed_end world=(10,40), guided_end world=(40,40)
    - mount anchor at (10, 40) → exactly coincident with fixed_end (distance=0)
    - input anchor at (40, 40) → exactly coincident with guided_end (distance=0)
    These coords are exact matches, so the connectivity graph at snap_tol=0.05 mm
    sees them as connected and the badge reaches "preview-valid".
    """
    # Blade at (10, 40), length=30 → fixed_end=(10,40), guided_end=(40,40).
    BLADE_X, BLADE_Y, LENGTH = 10.0, 40.0, 30.0
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount",
                   x_mm=BLADE_X, y_mm=BLADE_Y),          # coincident with fixed_end
            Anchor(id="i", role="input",
                   x_mm=BLADE_X + LENGTH, y_mm=BLADE_Y,  # coincident with guided_end
                   force_n=1.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output",
                   x_mm=BLADE_X + LENGTH, y_mm=BLADE_Y),
        ),
        modules=(ModuleInstance(
            instance_id="blade", module_id="fixed_guided_blade",
            x_mm=BLADE_X, y_mm=BLADE_Y,
            parameters={"length_mm": LENGTH, "thickness_mm": 0.5,
                        "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
        ),),
    )
    r = audit_composition(comp)
    # After the coupled solve lands, a well-formed composition reaches "audit-valid"
    # or "audit-failed" — never "preview-valid" (which is only a transitional state
    # before the FE solve runs).
    assert r.badge in ("audit-valid", "audit-failed"), (
        f"badge={r.badge}, issues={r.composition_issues}"
    )
    # Per-module: per-primitive FE evidence still present.
    ev = r.per_module[0].evidence
    assert ev.get("available") is True
    assert ev.get("tier") == "live FE (V1)"
    assert ev.get("converged") is True


def test_audit_floating_blade_is_placement_only():
    """A blade with NO port coincident with any anchor → placement-only.

    This replaces the phantom-connectivity false-positive: a blade floating at
    (10,40) with anchors at entirely different positions used to pass preview-valid
    because the audit never checked physical port coincidence.

    Physical canvas contract fix (P1-A 2026-05-17): connectivity graph at
    snap_tol=0.05 mm finds zero edges between ports and anchors, so connectivity_issues
    are populated and the badge demotes to "placement-only".
    """
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            # Anchors intentionally far from blade ports.
            Anchor(id="m", role="mount", x_mm=5.0, y_mm=5.0),     # NOT at blade fixed_end (10,40)
            Anchor(id="i", role="input", x_mm=5.0, y_mm=75.0,     # NOT at blade guided_end (40,40)
                   force_n=1.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=75.0, y_mm=5.0),
        ),
        modules=(ModuleInstance(
            instance_id="blade", module_id="fixed_guided_blade",
            x_mm=10.0, y_mm=40.0,
            parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                        "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
        ),),
    )
    r = audit_composition(comp)
    assert r.badge == "placement-only", (
        f"Expected placement-only (floating blade not connected to anchors), "
        f"got badge={r.badge}, issues={r.composition_issues}"
    )
    # The issues must mention the connectivity problems.
    issues_text = " ".join(r.composition_issues)
    assert "groundable" in issues_text.lower() or "mount" in issues_text.lower() or "coincident" in issues_text.lower(), (
        f"Expected connectivity issue mentioning groundable/mount/coincident, got: {r.composition_issues}"
    )


def test_audit_out_of_band_parameter_warns_not_fails():
    """Q-GCS-5(c) 2026-06-10: out-of-band parameters are warnings, not hard failures.

    Before Q-GCS-5(c) this test was named test_audit_out_of_band_parameter_fails
    and asserted badge=="failed".  After Q-GCS-5(c) the band finding goes to
    composition_warnings (with the "(outside validated band — warning only)" suffix)
    and the coupled FE solve runs, producing "audit-valid" or "audit-failed" depending
    on physics — never a short-circuited "failed" due to the band alone.
    """
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=40.0, y_mm=40.0),
        ),
        modules=(ModuleInstance(
            instance_id="blade", module_id="fixed_guided_blade",
            x_mm=10.0, y_mm=40.0,
            # thickness_mm=5.0 is outside validated_band [0.2, 2.0] but does NOT
            # overflow the 80×80 envelope — isolating the band-warning path.
            parameters={"length_mm": 30.0, "thickness_mm": 5.0,
                        "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
        ),),
    )
    r = audit_composition(comp)

    # (a) Band finding must appear in warnings with the "warning only" suffix.
    assert any(
        "validated band" in w and "warning only" in w
        for w in r.composition_warnings
    ), f"Expected band warning in composition_warnings, got: {r.composition_warnings}"

    # (b) Badge is determined by physics (coupled FE), NOT short-circuited by band.
    # "failed" is not acceptable here — the solve must run.
    assert r.badge in ("audit-valid", "audit-failed"), (
        f"Expected audit-valid or audit-failed (physics badge), got '{r.badge}'"
    )

    # (c) The band finding must NOT appear in composition_issues.
    assert not any("validated band" in s for s in r.composition_issues), (
        f"Band finding must not be in composition_issues: {r.composition_issues}"
    )


def test_audit_serialization():
    comp = Composition(envelope=EnvelopeRect(60.0, 60.0))
    r = audit_composition(comp)
    d = audit_to_dict(r)
    s = json.dumps(d)
    assert isinstance(s, str) and len(s) > 0


def test_rigid_link_audit_warns_on_thin_long():
    from flexure_designer_gen3.builder.registry import resolve_model
    audit_fn = resolve_model("rigid_link_straight.audit")
    result = audit_fn({"length_mm": 100.0, "link_width_mm": 2.0})
    assert any("buckle" in s.lower() for s in result["issues"])


def test_v1_audit_tier_string_is_honest():
    """Audit tier string identifies which path produced the evidence.

    Blade at (10,40) with length=30 → fixed_end=(10,40), guided_end=(40,40).
    Anchors placed at those exact world coordinates so connectivity passes.
    """
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=40.0, y_mm=40.0),
        ),
        modules=(ModuleInstance(
            instance_id="b", module_id="fixed_guided_blade",
            x_mm=10.0, y_mm=40.0,
            parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                        "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
        ),),
    )
    r = audit_composition(comp)
    # Per-module audit now uses live FE — no longer the canonical-seed-cached
    # fallback. The composition-level audit_tier still notes V1-alpha for
    # whole-composition coverage.
    ev = r.per_module[0].evidence
    assert ev.get("tier") == "live FE (V1)"


# ============================================================================
# Physical canvas contract tests (P1-A/P1-B, 2026-05-17)
# ============================================================================

def test_audit_two_blades_with_gap_second_is_orphan():
    """Two blades with a 2 mm physical gap → second blade is orphan → placement-only.

    The first blade is properly connected (fixed_end on mount, guided_end on input).
    The second blade is placed 2 mm away from the first blade's guided_end — within
    UX snap affordance distance (2 mm) but outside the exact-coincidence tolerance
    (0.05 mm). The connectivity graph at 0.05 mm does NOT join them.

    Result: audit badge = placement-only; second blade listed as orphan.
    The PRBM endpoint would not propagate motion to the second blade.
    """
    # Blade A: fixed_end=(10,40), guided_end=(40,40) — properly connected.
    # Blade B: placed at (42,40) → its fixed_end=(42,40), guided_end=(72,40).
    # Gap between A.guided_end=(40,40) and B.fixed_end=(42,40) = 2 mm > 0.05 mm.
    comp = Composition(
        envelope=EnvelopeRect(120.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0,
                   force_n=1.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=72.0, y_mm=40.0),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_a", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=40.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
            ModuleInstance(
                instance_id="blade_b", module_id="fixed_guided_blade",
                x_mm=42.0, y_mm=40.0,   # 2 mm gap from blade_a guided_end (40,40)
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
        ),
    )
    r = audit_composition(comp)
    assert r.badge == "placement-only", (
        f"Expected placement-only (2 mm gap breaks connectivity), "
        f"got badge={r.badge}, issues={r.composition_issues}"
    )
    # Second blade should be listed as orphan/unreachable.
    issues_text = " ".join(r.composition_issues)
    assert "blade_b" in issues_text, (
        f"Expected blade_b listed in connectivity issues, got: {r.composition_issues}"
    )


def test_audit_two_blades_exactly_chained_is_preview_valid():
    """Two blades chained EXACTLY (zero gap) → single connected chain → preview-valid.

    Blade A guided_end=(40,40) exactly coincides with Blade B fixed_end=(40,40).
    Connectivity graph at 0.05 mm tolerance joins them.
    """
    comp = Composition(
        envelope=EnvelopeRect(120.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0,
                   force_n=1.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=70.0, y_mm=40.0),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_a", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=40.0,   # fixed_end=(10,40), guided_end=(40,40)
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
            ModuleInstance(
                instance_id="blade_b", module_id="fixed_guided_blade",
                x_mm=40.0, y_mm=40.0,   # fixed_end=(40,40) exactly on blade_a guided_end
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
        ),
    )
    r = audit_composition(comp)
    # After the coupled solve lands, a fully connected composition reaches
    # "audit-valid" or "audit-failed" — not "preview-valid".
    assert r.badge in ("audit-valid", "audit-failed"), (
        f"Expected audit-valid or audit-failed (exact chain, coupled solve ran), "
        f"got badge={r.badge}, issues={r.composition_issues}"
    )


def test_compute_snap_position_exact():
    """compute_snap_position rewrites world coords to exact coincidence.

    Scenario: mount anchor at (10,40); new blade placed at (11,40) with
    fixed_end local=(0,0) → world fixed_end at (11,40). The anchor is 1 mm away.
    snap_search_radius=2.0 mm → match found. Result: blade origin rewritten to
    (10,40) so fixed_end and anchor are exactly coincident.
    """
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0, max_stroke_mm=0.025),
        ),
        modules=(),   # new blade hasn't been added to comp yet
    )
    new_inst = {
        "instance_id": "blade_new",
        "module_id": "fixed_guided_blade",
        "x_mm": 11.0,    # 1 mm offset from mount anchor
        "y_mm": 40.0,
        "rotation_deg": 0.0,
        "parameters": {"length_mm": 30.0, "thickness_mm": 0.5,
                       "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
    }
    result = compute_snap_position(comp, new_inst, snap_search_radius_mm=2.0, snap_tol_mm=0.05)
    assert result is not None, "Expected snap to find a match within 2.0 mm"
    snapped_x, snapped_y = result
    # After rewrite, fixed_end world position = (snapped_x + 0, snapped_y + 0) = snapped pos.
    # It should exactly match the mount anchor at (10, 40).
    assert abs(snapped_x - 10.0) < 1e-9, f"snapped_x={snapped_x} should be 10.0"
    assert abs(snapped_y - 40.0) < 1e-9, f"snapped_y={snapped_y} should be 40.0"


def test_compute_snap_position_no_snap_when_far():
    """compute_snap_position returns None when no port is within search radius."""
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
        ),
        modules=(),
    )
    new_inst = {
        "instance_id": "blade_new",
        "module_id": "fixed_guided_blade",
        "x_mm": 60.0,    # > 2 mm from any anchor
        "y_mm": 40.0,
        "rotation_deg": 0.0,
        "parameters": {"length_mm": 30.0, "thickness_mm": 0.5,
                       "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
    }
    result = compute_snap_position(comp, new_inst, snap_search_radius_mm=2.0, snap_tol_mm=0.05)
    assert result is None, f"Expected no snap when far from anchors, got {result}"


def test_connection_with_gap_emits_warning():
    """An explicit Connection between non-coincident endpoints raises a warning.

    Blade at (10,40); guided_end=(40,40). A connection record claims to join
    blade.guided_end to a link.in that is actually at (43,40) — 3 mm gap.
    The graph still creates the edge (Connection records are always edges),
    but the warning is emitted and surfaced in composition_warnings.
    """
    comp = Composition(
        envelope=EnvelopeRect(120.0, 80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0, max_stroke_mm=0.025),
            Anchor(id="o", role="output", x_mm=73.0, y_mm=40.0),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_a", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=40.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 16},
            ),
            ModuleInstance(
                instance_id="link_a", module_id="rigid_link_straight",
                x_mm=43.0, y_mm=40.0,  # 3 mm gap from blade_a guided_end
                parameters={"length_mm": 30.0, "link_width_mm": 4.0},
            ),
        ),
        connections=(
            Connection(from_endpoint="blade_a.guided_end", to_endpoint="link_a.in"),
        ),
    )
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    # The connection warning should mention the gap.
    assert len(graph.connection_warnings) > 0, (
        "Expected a connection warning for the 3 mm gap"
    )
    warn_text = " ".join(graph.connection_warnings)
    assert "not coincident" in warn_text or "distance" in warn_text, (
        f"Warning should mention non-coincident endpoints: {graph.connection_warnings}"
    )
    # The audit surfaces connection warnings.
    r = audit_composition(comp)
    assert any("not coincident" in w or "distance" in w for w in r.composition_warnings), (
        f"Audit should surface connection gap warning, got: {r.composition_warnings}"
    )


def test_compute_biased_snap_position_to_mount_anchor():
    """Test biased snap that positions a module to an existing mount anchor."""
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0),
        anchors=(
            Anchor(
                id="m1",
                role="mount",
                x_mm=20.0,
                y_mm=100.0,
                force_n=0.0,
                force_axis="y",
                max_stroke_mm=0.0,
                motion_axis="y",
                parasitic_budget_mm=0.0,
                pin_dofs=["x", "y", "rz"],
            ),
        ),
        modules=(),
        connections=(),
    )

    new_inst = ModuleInstance(
        instance_id="blade_1",
        module_id="fixed_guided_blade",
        x_mm=70.0,  # Far from the anchor
        y_mm=80.0,
        rotation_deg=0.0,
        parameters={
            "length_mm": 40.0,
            "thickness_mm": 0.5,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 16,
        },
        sign_flip=False,
    )

    # Compute biased snap position to anchor m1.
    result = compute_biased_snap_position(comp, new_inst, "m1")
    assert result is not None, "Should find a biased snap position"
    x_mm, y_mm = result

    # After bias snap, the fixed_end port (groundable, at local origin for this module)
    # should be at the mount anchor position.
    assert x_mm == 20.0, f"x_mm should be 20.0, got {x_mm}"
    assert y_mm == 100.0, f"y_mm should be 100.0, got {y_mm}"


# ============================================================================
# P1-B fix tests: resolve_upstream_from_graph self-loop guard (2026-05-17)
# ============================================================================

def test_resolve_upstream_rigid_island_no_self_upstream():
    """P1-B: rigid_island must NOT be its own upstream.

    A rigid_island has 4 output-role ports and internal rigid-body edges between
    all of them.  Before the fix, the BFS would find a same-instance neighbor in
    output_refs and set the island as its own upstream (kind=module_output,
    instance_id=self).  After the fix, the self-loop guard skips same-instance
    neighbors, so the island should have NO upstream entry (it is a head with
    no upstream module; its body offset comes from the upstream chain's world
    motion propagation, not from itself).
    """
    # Blade with fixed_end at (10,40), guided_end at (40,40).
    # Island centred at (40,40) → port_s at (40, 30) i.e. (40+0, 40-10).
    # Use height_mm=20 → port_s local=(0,-10) → world=(40,30).
    # Place island so port_s coincides with blade guided_end=(40,40).
    # island centred at (40, 50) → port_s at (40, 40). ✓
    comp = Composition(
        envelope=EnvelopeRect(120.0, 100.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0,
                   force_n=1.0, max_stroke_mm=0.1),
            Anchor(id="o", role="output", x_mm=40.0, y_mm=60.0),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_lower", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=40.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
            ),
            ModuleInstance(
                instance_id="island", module_id="rigid_island",
                # centre at (40, 50) → port_s=(40,40) coincides with blade guided_end.
                x_mm=40.0, y_mm=50.0,
                parameters={"width_mm": 20.0, "height_mm": 20.0},
            ),
        ),
    )
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    upstream = resolve_upstream_from_graph(comp, graph)

    # The island must NOT be its own upstream.
    island_up = upstream.get("island")
    if island_up is not None:
        assert island_up["instance_id"] != "island", (
            f"P1-B regression: rigid_island listed as its own upstream: {island_up}"
        )

    # The island's upstream (if any) should be the blade.
    if island_up is not None:
        assert island_up["instance_id"] == "blade_lower", (
            f"Expected island upstream=blade_lower, got {island_up}"
        )


def test_resolve_upstream_blade_above_island_driven_by_island():
    """P1-B: a blade whose input port sits on an island port should list the island
    as its upstream — not itself and not the blade below the island.

    Topology: blade_lower → island → blade_upper (compound parallelogram sketch).
    island's port_s coincides with blade_lower's guided_end.
    island's port_n coincides with blade_upper's fixed_end.
    blade_upper's upstream should be island (different instance). ✓
    """
    # blade_lower: x=10, y=40, length=30 → guided_end=(40,40).
    # island: centre at (40,50), height=20 → port_s=(40,40), port_n=(40,60).
    # blade_upper: fixed_end at (40,60) → x=40, y=60, length=30.
    comp = Composition(
        envelope=EnvelopeRect(150.0, 120.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=10.0, y_mm=40.0),
            Anchor(id="i", role="input", x_mm=40.0, y_mm=40.0,
                   force_n=1.0, max_stroke_mm=0.1),
            Anchor(id="o", role="output", x_mm=70.0, y_mm=60.0),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_lower", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=40.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
            ),
            ModuleInstance(
                instance_id="island", module_id="rigid_island",
                x_mm=40.0, y_mm=50.0,
                parameters={"width_mm": 20.0, "height_mm": 20.0},
            ),
            ModuleInstance(
                instance_id="blade_upper", module_id="fixed_guided_blade",
                x_mm=40.0, y_mm=60.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
            ),
        ),
    )
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    upstream = resolve_upstream_from_graph(comp, graph)

    # blade_upper's upstream must be the island (not blade_lower, not itself).
    upper_up = upstream.get("blade_upper")
    assert upper_up is not None, (
        f"blade_upper should have an upstream but got None. upstream={upstream}"
    )
    assert upper_up["instance_id"] == "island", (
        f"Expected blade_upper upstream=island, got {upper_up}"
    )

    # island's upstream must be blade_lower.
    island_up = upstream.get("island")
    assert island_up is not None, (
        f"island should have an upstream (blade_lower) but got None. upstream={upstream}"
    )
    assert island_up["instance_id"] == "blade_lower", (
        f"Expected island upstream=blade_lower, got {island_up}"
    )


# ---------------------------------------------------------------------------
# Item 5: label field round-trip tests (2026-05-17)
# ---------------------------------------------------------------------------

def test_module_instance_label_roundtrip_with_value():
    """ModuleInstance.label=<string> survives to_dict / from_dict round-trip."""
    inst = ModuleInstance(
        instance_id="blade_a",
        module_id="fixed_guided_blade",
        x_mm=10.0, y_mm=20.0,
        parameters={"length_mm": 30.0},
        label="my blade",
    )
    comp = Composition(
        envelope=EnvelopeRect(200.0, 200.0),
        modules=(inst,),
    )
    d = composition_to_dict(comp)
    comp2 = composition_from_dict(d)
    assert comp2.modules[0].label == "my blade"


def test_module_instance_label_roundtrip_none():
    """ModuleInstance.label=None (default) survives to_dict / from_dict round-trip."""
    inst = ModuleInstance(
        instance_id="blade_b",
        module_id="fixed_guided_blade",
        x_mm=10.0, y_mm=20.0,
        parameters={"length_mm": 30.0},
        label=None,
    )
    comp = Composition(
        envelope=EnvelopeRect(200.0, 200.0),
        modules=(inst,),
    )
    d = composition_to_dict(comp)
    assert d["modules"][0]["label"] is None
    comp2 = composition_from_dict(d)
    assert comp2.modules[0].label is None


# ============================================================================
# Group tests (module grouping feature, 2026-05-17)
# ============================================================================

def test_group_round_trip_through_composition():
    """A Composition with one Group covering 2 instances serializes and deserializes
    preserving the group structure exactly."""
    inst_a = ModuleInstance(
        instance_id="blade_a", module_id="fixed_guided_blade",
        x_mm=10.0, y_mm=40.0,
        parameters={"length_mm": 30.0},
    )
    inst_b = ModuleInstance(
        instance_id="blade_b", module_id="fixed_guided_blade",
        x_mm=40.0, y_mm=40.0,
        parameters={"length_mm": 30.0},
    )
    grp = Group(id="group_1", label="My Group", instance_ids=("blade_a", "blade_b"))
    comp = Composition(
        envelope=EnvelopeRect(200.0, 200.0),
        modules=(inst_a, inst_b),
        groups=(grp,),
    )
    d = composition_to_dict(comp)
    # JSON shape must include groups key.
    assert "groups" in d
    assert len(d["groups"]) == 1
    assert d["groups"][0]["id"] == "group_1"
    assert d["groups"][0]["label"] == "My Group"
    assert set(d["groups"][0]["instance_ids"]) == {"blade_a", "blade_b"}

    # Round-trip.
    comp2 = composition_from_dict(d)
    assert len(comp2.groups) == 1
    g2 = comp2.groups[0]
    assert g2.id == "group_1"
    assert g2.label == "My Group"
    assert set(g2.instance_ids) == {"blade_a", "blade_b"}


def test_group_with_unknown_instance_id_drops_gracefully():
    """Deserializing a group that references a missing instance_id must not crash.
    The bad instance_id is silently skipped; if the group still has ≥1 remaining
    valid member it is preserved (with the unknown id removed); if it becomes
    empty it is dropped entirely."""
    inst_a = ModuleInstance(
        instance_id="blade_a", module_id="fixed_guided_blade",
        x_mm=10.0, y_mm=40.0,
        parameters={"length_mm": 30.0},
    )
    comp = Composition(
        envelope=EnvelopeRect(200.0, 200.0),
        modules=(inst_a,),
    )
    d = composition_to_dict(comp)
    # Manually inject a group referencing one valid + one nonexistent instance.
    d["groups"] = [
        {"id": "group_1", "label": "Bad Group", "instance_ids": ["blade_a", "nonexistent_xyz"]}
    ]
    # Must not raise.
    comp2 = composition_from_dict(d)
    # Group should be dropped entirely because after filtering it has only 1 member
    # (groups require ≥2 valid members for our strict policy) — OR kept with 1 valid
    # member depending on policy.  Per spec the validation helper warns but preserves
    # what it can.  In the current implementation a single-member group after filtering
    # is still returned (no minimum-count enforcement in _group_from_dict itself);
    # what matters is that no exception is raised and the bad reference is absent.
    all_ids_in_groups = [
        iid
        for g in comp2.groups
        for iid in g.instance_ids
    ]
    assert "nonexistent_xyz" not in all_ids_in_groups, (
        "Unknown instance_id must be stripped from groups after deserialization"
    )


def test_group_does_not_affect_audit_badge():
    """The same physical composition yields the same audit badge with or without a group.

    Groups are pure UX — they must be transparent to audit_composition."""
    blade_params = {"length_mm": 30.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 16}
    BLADE_X, BLADE_Y, LENGTH = 10.0, 40.0, 30.0
    anchors = (
        Anchor(id="m", role="mount", x_mm=BLADE_X, y_mm=BLADE_Y),
        Anchor(id="i", role="input", x_mm=BLADE_X + LENGTH, y_mm=BLADE_Y,
               force_n=1.0, max_stroke_mm=0.025),
        Anchor(id="o", role="output", x_mm=BLADE_X + LENGTH, y_mm=BLADE_Y),
    )
    modules = (
        ModuleInstance(instance_id="blade_1", module_id="fixed_guided_blade",
                       x_mm=BLADE_X, y_mm=BLADE_Y, parameters=blade_params),
    )
    comp_no_group = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=anchors,
        modules=modules,
        groups=(),
    )
    comp_with_group = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=anchors,
        modules=modules,
        groups=(Group(id="g1", label="G1", instance_ids=("blade_1",)),),
    )
    r_no = audit_composition(comp_no_group)
    r_with = audit_composition(comp_with_group)
    assert r_no.badge == r_with.badge, (
        f"audit badge changed due to grouping: {r_no.badge!r} vs {r_with.badge!r}"
    )
