import math
import statistics
from dataclasses import replace

# ---------------------------------------------------------------------------
# NOTE: the four tests below (test_elements_*) are added for the per-element
# stress + geometry payload introduced by the "elements" field in fe_preview.
# ---------------------------------------------------------------------------

import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder import examples as ex
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.fe_preview import deform_outline_chord_based, fe_preview
from flexure_designer_gen3.builder.registry import resolve_model


def test_chord_based_rigid_rotation():
    # One rigid element from (0,0)->(10,0). Rotate its far node up so the chord
    # rotates ~+5.7deg about the near node; a point on the bar must rotate with it.
    node_rest = {"H::a": (0.0, 0.0), "H::b": (10.0, 0.0)}
    node_disp = {"H::a": (0.0, 0.0), "H::b": (0.0, 1.0)}      # b moves +1 in y
    owned = [("H::e0", "H::a", "H::b")]
    rings = [[(0.0, 0.0), (10.0, 0.0), (10.0, 1.0), (0.0, 1.0), (0.0, 0.0)]]
    out = deform_outline_chord_based(rings, owned, node_rest, node_disp)
    far = out[0][1]          # the (10,0) corner -> should move up ~1.0 (rides node b)
    assert abs(far[1] - 1.0) < 0.05, far
    near = out[0][0]         # the (0,0) corner -> stays ~origin (rides node a)
    assert abs(near[0]) < 0.05 and abs(near[1]) < 0.05, near


def test_chord_based_ownership_filters_elements():
    # An outline point nearest to a NON-owned element must NOT pick it up — only
    # owned elements are candidates.
    node_rest = {"A::a": (0.0, 0.0), "A::b": (10.0, 0.0), "B::c": (5.0, 0.2)}
    node_disp = {"A::a": (0.0, 0.0), "A::b": (0.0, 0.0), "B::c": (0.0, 5.0)}  # B moves a lot
    owned_A = [("A::e0", "A::a", "A::b")]                    # only A's element
    rings = [[(5.0, 0.0), (6.0, 0.0), (6.0, 0.5), (5.0, 0.5), (5.0, 0.0)]]
    out = deform_outline_chord_based(rings, owned_A, node_rest, node_disp)
    # B::c is nearest geometrically but NOT owned, and A's element is static -> the
    # deformed outline must ~= the rest outline (absolute coords), i.e. barely move.
    assert all(abs(dp[0] - rp[0]) < 0.1 and abs(dp[1] - rp[1]) < 0.1
               for dp, rp in zip(out[0], rings[0])), out


def _by_id(res, iid):
    return next(pm for pm in res["per_module"] if pm["instance_id"] == iid)


def test_fe_preview_single_blade_scales_with_input():     # acceptance #2
    comp = ex.get_example("single_blade_cantilever")
    r1 = fe_preview(comp, 0.1)
    r2 = fe_preview(comp, 0.2)
    assert r1["preview_model"] == "linear_fe", r1
    assert abs(r1["achieved_input_stroke_mm"] - 0.1) < 1e-6
    assert abs(r2["output_displacement_mm"] - 2.0 * r1["output_displacement_mm"]) < 1e-6 * max(1.0, abs(r2["output_displacement_mm"]))


def test_fe_preview_lever_shows_real_rotation():           # acceptance #3
    comp = ex.get_example("flexure_pivot")
    r = fe_preview(comp, 0.3)
    assert r["preview_model"] == "linear_fe", r
    pm = _by_id(r, "hinge")
    m = next(mm for mm in comp.modules if mm.instance_id == "hinge")
    rest_rings = resolve_model("notch_hinge.geometry")(m.parameters, m.x_mm, m.y_mm, m.rotation_deg)["outline"]
    def_rings = pm["deformed_outline_world"]
    disps = [(dp[0]-rp[0], dp[1]-rp[1]) for rd, rr in zip(def_rings, rest_rings) for dp, rp in zip(rd, rr)]
    spread = statistics.pstdev([dx for dx, _ in disps]) + statistics.pstdev([dy for _, dy in disps])
    assert spread > 1e-4, f"deformation looks like pure translation (no rotation): spread={spread}"


def test_fe_preview_nested_gets_linear_fe_not_fallback():  # acceptance #4
    # compound_parallelogram is out-of-band → linear_fe solve runs (animation valid),
    # but badge must be non-green (caveat) and warnings must explain why.
    comp = ex.get_example("compound_parallelogram")
    r = fe_preview(comp, 0.05)
    assert r["preview_model"] == "linear_fe", r
    assert r["audit_badge"] != "preview-valid", r    # out-of-band → must not be green
    assert r["warnings"], r                           # non-empty: explains the caveat


def test_fe_preview_forced_fail_returns_labeled_nongreen_fallback(monkeypatch):  # acceptance #6
    comp = ex.get_example("single_blade_cantilever")
    import flexure_designer_gen3.builder.fe_preview as fp
    def boom(*a, **k):
        raise RuntimeError("forced solve failure")
    monkeypatch.setattr(fp, "solve_linear_frame", boom)
    r = fp.fe_preview(comp, 0.1)
    assert r["preview_model"] == "prbm_fallback", r
    assert r["audit_badge"] != "preview-valid", r          # non-green (reviewer P2)
    assert r.get("failure_reason"), r
    assert "per_module" in r                                 # still gives an outline (visual aid)


def test_fe_preview_both_modules_move_across_fused_boundary():   # acceptance #5
    """Pin element-name ownership across a fused boundary node.

    After lower_composition_to_model, coincident port nodes are fused to one
    lexicographic survivor name (e.g. link_in.out + hinge.port_a → "hinge::a").
    fe_preview groups elements by element.name prefix (stable, never remapped),
    so every module retains its owned elements regardless of which instance's
    node name survived the fuse.

    Composition: link_in → notch_hinge → hinge.
    Two fused boundaries:
      - (link_in.out, hinge.port_a) → fused to "hinge::a" at (20, 50)
      - (hinge.port_b, link_out.in) → fused to "hinge::b" at (35, 50)

    Regression guard: if ownership switched to NODE-name prefix, link_in's
    element (link_in::link, nodes link_in::in → hinge::a) would be claimed by
    "hinge" (because node_b is "hinge::a"), leaving link_in with NO owned
    elements.  Similarly link_out's element (link_out::link, nodes hinge::b →
    link_out::out) would be claimed by "hinge".  Both would go static.

    Physics note: link_in is grounded at its 'in' port (mount anchor) and its
    'out' port (hinge::a) barely translates under load — the rigid arm between
    two near-stationary endpoints moves ~sub-micron.  That is correct physics
    for a pinned-grounded arm, NOT an ownership bug.  The test therefore:
      1. Asserts all three modules appear in per_module (none silently dropped).
      2. Asserts every module has at least one owned element in the lowered model
         (proves element-name prefix ownership is intact at the source).
      3. Asserts the DRIVEN side of each fused boundary (hinge, link_out) moves
         significantly (> 1e-3 mm), proving deform_outline_chord_based received
         its elements and applied the correct displacement field.
      4. Prints each module's `moved` value for the controller's record.
    """
    from tests.flexure_designer_gen3.builder.test_notch_hinge import _hinge_two_bar_comp
    comp = _hinge_two_bar_comp()

    r = fe_preview(comp, 0.3)
    assert r["preview_model"] == "linear_fe", r

    # All three modules must appear (none dropped silently).
    module_ids_in_result = {pm["instance_id"] for pm in r["per_module"]}
    for m in comp.modules:
        assert m.instance_id in module_ids_in_result, (
            f"Module {m.instance_id!r} missing from per_module — lost in lowering?"
        )

    # Check element-name ownership in the lowered model directly.
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    lowered = lower_composition_to_model(comp)
    for m in comp.modules:
        owned_count = sum(
            1 for e in lowered.model.elements
            if e.name.startswith(f"{m.instance_id}::")
        )
        assert owned_count > 0, (
            f"{m.instance_id!r} has 0 owned elements in the lowered model — "
            f"ownership regressed to node-name prefix?"
        )

    # Stronger P1 guard: ownership is a DISJOINT partition — every element belongs
    # to EXACTLY one module by element.name. (The fuse is real: link_in::link has
    # endpoint node "hinge::a" and link_out::link has "hinge::b" — node-prefix grouping
    # would DOUBLE-CLAIM those boundary bars for the hinge; element.name grouping must not.)
    _inst_ids = [m.instance_id for m in comp.modules]
    for e in lowered.model.elements:
        owners = [i for i in _inst_ids if e.name.startswith(f"{i}::")]
        assert len(owners) == 1, (
            f"element {e.name!r} owned by {owners}; ownership must be a clean element-name "
            f"partition, not node-prefix (which double-claims fused boundary elements)"
        )

    # Compute per-module moved values and assert driven modules move significantly.
    moved_by_id = {}
    for pm in r["per_module"]:
        m = next(mm for mm in comp.modules if mm.instance_id == pm["instance_id"])
        rest = resolve_model(f"{m.module_id}.geometry")(
            m.parameters,
            float(m.x_mm),
            float(m.y_mm),
            float(getattr(m, "rotation_deg", 0.0) or 0.0),
        )["outline"]
        moved = max(
            abs(dp[0] - rp[0]) + abs(dp[1] - rp[1])
            for rd, rr in zip(pm["deformed_outline_world"], rest)
            for dp, rp in zip(rd, rr)
        )
        moved_by_id[pm["instance_id"]] = moved
        print(f"  {pm['instance_id']}: moved={moved:.8f} mm")

    # The hinge body and driven link_out arm must show real displacement.
    # link_in is grounded (mount at its 'in' port, hinge::a barely moves) —
    # its near-zero movement is correct physics, not an ownership failure.
    assert moved_by_id["hinge"] > 1e-3, (
        f"hinge outline static (lost owned elements?): moved={moved_by_id['hinge']}"
    )
    assert moved_by_id["link_out"] > 1e-3, (
        f"link_out outline static across fused hinge::b boundary: moved={moved_by_id['link_out']}"
    )


def test_fe_preview_placement_only_when_output_anchor_unresolved():   # acceptance #1
    comp = ex.get_example("single_blade_cantilever")
    # Move the output anchor far off any port so it resolves to nothing.
    bad_anchors = tuple(
        replace(a, x_mm=a.x_mm + 999.0, y_mm=a.y_mm + 999.0) if a.role == "output" else a
        for a in comp.anchors
    )
    bad = replace(comp, anchors=bad_anchors)
    audit = audit_composition(bad)
    assert audit.badge == "placement-only", audit.badge          # audit says placement-only
    fe = fe_preview(bad, 0.1)
    assert fe["preview_model"] == "placement-only", fe
    assert fe["audit_badge"] != "preview-valid", fe
    assert "per_module" in fe and isinstance(fe["per_module"], list)


def test_fe_preview_out_of_band_is_caveat_not_green():
    """C1: single_blade with thickness=5.0 (out-of-band [0.2,2.0]) must yield preview-caveat.

    Q-GCS-5(c) 2026-06-10: out-of-band parameters are no longer hard failures in
    audit_composition — the coupled FE solve runs and the badge reflects physics
    ("audit-valid" or "audit-failed").  The trust contract is preserved in fe_preview:
    _design_caveat_issues independently flags the band condition so the linear-FE
    animation runs (useful visual) but audit_badge is demoted to "preview-caveat"
    (never "preview-valid"/green).  The warning is surfaced in the payload so the
    user sees the caveat.

    Trust-contract assertions:
      (a) audit_composition: band finding is in composition_warnings with "warning only"
          suffix; composition_issues does NOT contain the band finding.
      (b) audit_composition: badge is physics-driven ("audit-valid" or "audit-failed"),
          NOT the old short-circuited "failed".
      (c) fe_preview: preview_model == "linear_fe" (solve ran; animation is valid).
      (d) fe_preview: audit_badge == "preview-caveat" (non-green — trust contract held
          by fe_preview._design_caveat_issues at fe_preview.py:385-390).
      (e) fe_preview: warnings is non-empty (caveat is surfaced to the user).
    """
    comp = ex.get_example("single_blade_cantilever")
    # Patch the single blade's thickness to an out-of-band value.
    from dataclasses import replace as dc_replace
    new_modules = []
    for m in comp.modules:
        if m.module_id == "fixed_guided_blade":
            new_params = dict(m.parameters or {})
            new_params["thickness_mm"] = 5.0   # validated_band is [0.2, 2.0]
            new_modules.append(dc_replace(m, parameters=new_params))
        else:
            new_modules.append(m)
    bad = dc_replace(comp, modules=tuple(new_modules))

    # (a)/(b): audit_composition — physics badge, band finding in warnings not issues.
    audit = audit_composition(bad)
    assert audit.badge in ("audit-valid", "audit-failed"), (
        f"Q-GCS-5(c): expected physics badge (audit-valid/audit-failed), got '{audit.badge}'"
    )
    assert any(
        "validated band" in w and "warning only" in w
        for w in audit.composition_warnings
    ), f"Band finding must be in composition_warnings: {audit.composition_warnings}"
    assert not any("validated band" in s for s in audit.composition_issues), (
        f"Band finding must NOT be in composition_issues: {audit.composition_issues}"
    )

    # (c)/(d)/(e): fe_preview — linear FE runs, badge is caveat (not green), warnings surfaced.
    fe = fe_preview(bad, 0.1)
    assert fe["preview_model"] == "linear_fe", fe
    # (d): badge must be "preview-caveat" — the caveat tier defined in fe_preview.py
    # (see fe_preview.py:385-390: _design_caveat_issues detects the band condition and
    # sets audit_badge="preview-caveat" independently of audit_composition).
    assert fe["audit_badge"] == "preview-caveat", (
        f"expected 'preview-caveat' (non-green trust contract), got '{fe['audit_badge']}'"
    )
    assert fe["warnings"], fe   # (e) non-empty: at least one out-of-band caveat surfaced


def test_fe_preview_emits_port_positions():
    """I2: every per_module entry under linear_fe must carry non-empty port_positions."""
    comp = ex.get_example("compound_parallelogram")
    r = fe_preview(comp, 0.05)
    assert r["preview_model"] == "linear_fe", r
    for pm in r["per_module"]:
        pp = pm.get("port_positions")
        assert pp and len(pp) > 0, (
            f"per_module entry for {pm['instance_id']!r} has empty port_positions: {pm}"
        )
        for entry in pp:
            for key in ("port_id", "world_x_mm", "world_y_mm"):
                assert key in entry, f"missing key {key!r} in port entry: {entry}"


def test_fe_preview_parasitic_is_solved_not_constant_zero():
    """[reviewer P1] parasitic readouts come from the solved output node, not 0.0.

    flexure_pivot's output DOF is the hinge tip's y-translation; the same tip
    necessarily swings in x (arc motion), so parasitic_x must be the real solved
    off-axis displacement (~-0.3 at a 0.3 mm stroke), NOT a hard-coded zero.
    compound_parallelogram is a genuinely clean x-guide, so ITS off-axis (y)
    parasitic stays ~0 — proving the field is read, not a constant either way.
    """
    fp = fe_preview(ex.get_example("flexure_pivot"), 0.3)
    assert fp["preview_model"] == "linear_fe", fp
    assert abs(fp["parasitic_x_mm"]) > 0.05, (
        f"flexure_pivot off-axis tip motion reported as ~0: parasitic_x={fp['parasitic_x_mm']}"
    )
    # output_rotation_rad is also surfaced (rotary primitive) and is non-trivial.
    assert abs(fp["output_rotation_rad"]) > 1e-3, fp

    cp = fe_preview(ex.get_example("compound_parallelogram"), 0.3)
    # x-guide: intended axis is x → parasitic_x pinned 0; parasitic_y is the solved
    # off-axis term, which for a clean parallelogram is ~0 (NOT a forced constant).
    assert cp["parasitic_x_mm"] == 0.0, cp
    assert abs(cp["parasitic_y_mm"]) < 1e-3, cp


def test_fe_preview_flags_rotary_output():
    """[P0-B] the notch-hinge output is flagged rotary (read as an angle); a blade is not.

    flexure_pivot's output_dof is the tip's y-translation, so output_displacement_mm /
    gain misrepresent a hinge as a 1:1 translator. output_is_rotary lets the UI show
    the joint rotation (output_rotation_rad) instead.
    """
    fp = fe_preview(ex.get_example("flexure_pivot"), 0.3)
    assert fp["preview_model"] == "linear_fe", fp
    assert fp["output_is_rotary"] is True, fp
    assert abs(fp["output_rotation_rad"]) > 1e-3, fp

    sb = fe_preview(ex.get_example("single_blade_cantilever"), 0.3)
    assert sb["preview_model"] == "linear_fe", sb
    assert sb["output_is_rotary"] is False, sb


def test_fe_preview_port_dots_deform_but_rest_stays_for_welds():
    """[reviewer P2] port dots ride the solved field; rest stays put for weld detection.

    Each linear_fe port entry carries deformed_x/y_mm (canvas dots track the
    deformation) AND keeps world_x/y_mm at the rest position (renderConnections
    weld coincidence is detected at rest, so welded ports don't drift apart).
    """
    comp = ex.get_example("flexure_pivot")
    r = fe_preview(comp, 0.3)
    assert r["preview_model"] == "linear_fe", r
    hinge = _by_id(r, "hinge")
    # The moving lug's port dot must carry a deformed position that differs from its
    # rest world position — the dot is NOT pinned at the undeformed coordinate.
    moved_any = False
    for p in hinge["port_positions"]:
        assert "deformed_x_mm" in p and "deformed_y_mm" in p, p
        drift = abs(p["deformed_x_mm"] - p["world_x_mm"]) + abs(p["deformed_y_mm"] - p["world_y_mm"])
        if drift > 1e-3:
            moved_any = True
    assert moved_any, (
        "no port dot tracked the deformation — all stayed at rest world positions"
    )
    # Weld-detection contract: world_x/y_mm is the REST position — stroke-invariant —
    # while deformed_x/y_mm scales with stroke.  Compare the same port across strokes.
    r2 = fe_preview(comp, 0.6)
    hinge2 = _by_id(r2, "hinge")
    rest = {p["port_id"]: (p["world_x_mm"], p["world_y_mm"]) for p in hinge["port_positions"]}
    for p in hinge2["port_positions"]:
        rx, ry = rest[p["port_id"]]
        assert abs(p["world_x_mm"] - rx) < 1e-9 and abs(p["world_y_mm"] - ry) < 1e-9, (
            f"world_x/y_mm drifted with stroke for {p['port_id']!r} — weld detection would break"
        )


# ---------------------------------------------------------------------------
# Per-element stress + geometry payload tests
# ---------------------------------------------------------------------------

def test_elements_non_empty_and_valid_fields():
    """(a) elements list is non-empty; every entry has finite stress_mpa >= 0 and t_mm > 0."""
    comp = ex.get_example("single_blade_cantilever")
    r = fe_preview(comp, 0.1)
    assert r["preview_model"] == "linear_fe", r
    elements = r.get("elements")
    assert isinstance(elements, list), "elements key missing or not a list"
    assert len(elements) > 0, "elements list is empty for single_blade_cantilever"
    # stress_ref must also be present and contain the expected spring-steel keys.
    stress_ref = r.get("stress_ref")
    assert isinstance(stress_ref, dict), "stress_ref missing"
    assert "yield_mpa" in stress_ref and "fatigue_50pct_mpa" in stress_ref, stress_ref
    assert stress_ref["yield_mpa"] == 1500.0, stress_ref
    assert stress_ref["fatigue_50pct_mpa"] == 750.0, stress_ref
    for entry in elements:
        for key in ("instance_id", "a", "b", "da", "db", "t_mm", "stress_mpa"):
            assert key in entry, f"missing key {key!r} in element entry: {entry}"
        assert isinstance(entry["a"], list) and len(entry["a"]) == 2, entry
        assert isinstance(entry["b"], list) and len(entry["b"]) == 2, entry
        assert isinstance(entry["da"], list) and len(entry["da"]) == 2, entry
        assert isinstance(entry["db"], list) and len(entry["db"]) == 2, entry
        t = entry["t_mm"]
        s = entry["stress_mpa"]
        assert isinstance(t, float) and t > 0.0, f"t_mm must be positive float: {entry}"
        assert isinstance(s, float) and s >= 0.0, f"stress_mpa must be non-negative: {entry}"
        assert math.isfinite(t), f"t_mm non-finite: {entry}"
        assert math.isfinite(s), f"stress_mpa non-finite: {entry}"


def test_elements_linearity():
    """(b) doubling input_stroke_mm doubles stress_mpa (linear FE) and doubles da/db."""
    comp = ex.get_example("single_blade_cantilever")
    r1 = fe_preview(comp, 1.0)
    r2 = fe_preview(comp, 2.0)
    assert r1["preview_model"] == "linear_fe", r1
    assert r2["preview_model"] == "linear_fe", r2
    elems1 = {tuple(e["a"] + e["b"]): e for e in r1["elements"]}
    elems2 = {tuple(e["a"] + e["b"]): e for e in r2["elements"]}
    assert len(elems1) > 0, "no elements at stroke 1.0"
    # Every element present at stroke 1.0 must also appear at stroke 2.0.
    assert set(elems1.keys()) == set(elems2.keys()), (
        "element set changed between stroke 1.0 and 2.0"
    )
    for key in elems1:
        e1 = elems1[key]
        e2 = elems2[key]
        s1, s2 = e1["stress_mpa"], e2["stress_mpa"]
        if s1 < 1e-10:
            # Near-zero stress at both strokes — both should stay near zero.
            assert s2 < 1e-10, (
                f"element {e1['instance_id']!r}: stress near-zero at s=1 but {s2:.6f} at s=2"
            )
            continue
        ratio = s2 / s1
        assert abs(ratio - 2.0) < 1e-6 * max(1.0, abs(ratio)), (
            f"element {e1['instance_id']!r}: stress ratio = {ratio:.8f}, expected 2.0"
        )
        # da/db must also scale by 2×.
        for comp_idx in range(2):
            da1, da2 = e1["da"][comp_idx], e2["da"][comp_idx]
            db1, db2 = e1["db"][comp_idx], e2["db"][comp_idx]
            if abs(da1) > 1e-12:
                assert abs(da2 / da1 - 2.0) < 1e-6, (
                    f"element {e1['instance_id']!r} da[{comp_idx}] ratio = {da2/da1:.8f}"
                )
            if abs(db1) > 1e-12:
                assert abs(db2 / db1 - 2.0) < 1e-6, (
                    f"element {e1['instance_id']!r} db[{comp_idx}] ratio = {db2/db1:.8f}"
                )


def test_elements_rigid_stubs_excluded():
    """(c) rigid stub elements are excluded — no element has suspiciously large t_mm.

    The rigid_stub filter criterion is elem.family == "rigid_stub"
    (reused from deformation_export.py).  A rigid_stub has A and I scaled by
    STUB_STIFFNESS_RATIO=1000× vs the blade section, so its t_mm = sqrt(12*I/A)
    equals the BLADE t_mm (the 1000× cancels in the ratio).  The reliable
    guard is therefore to check via the lowered model that no returned element
    has family=="rigid_stub" by cross-referencing names.
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    comp = ex.get_example("compound_parallelogram")
    r = fe_preview(comp, 0.05)
    assert r["preview_model"] == "linear_fe", r
    lowered = lower_composition_to_model(comp)
    rigid_names = {
        e.name for e in lowered.model.elements if e.family == "rigid_stub"
    }
    if not rigid_names:
        # No rigid stubs in this model — test still passes (vacuously true).
        return
    # Build set of (instance_id, a, b) tuples from response elements for lookup.
    # We reconstruct element identity from the lowered model's rest positions.
    node_rest = {n.name: (float(n.x_mm), float(n.y_mm)) for n in lowered.model.nodes}
    rigid_ab_pairs = set()
    for e in lowered.model.elements:
        if e.family == "rigid_stub":
            ax, ay = node_rest.get(e.node_a, (0.0, 0.0))
            bx, by = node_rest.get(e.node_b, (0.0, 0.0))
            rigid_ab_pairs.add((round(ax, 6), round(ay, 6), round(bx, 6), round(by, 6)))
    for entry in r["elements"]:
        ax, ay = entry["a"]
        bx, by = entry["b"]
        key = (round(ax, 6), round(ay, 6), round(bx, 6), round(by, 6))
        assert key not in rigid_ab_pairs, (
            f"rigid_stub element appeared in elements payload: a={entry['a']} b={entry['b']}"
        )


def test_elements_placement_only_returns_empty():
    """(d) placement-only branch returns elements: [] and stress_ref."""
    comp = ex.get_example("single_blade_cantilever")
    # Move the output anchor far off any port so connectivity fails.
    bad_anchors = tuple(
        replace(a, x_mm=a.x_mm + 999.0, y_mm=a.y_mm + 999.0) if a.role == "output" else a
        for a in comp.anchors
    )
    bad = replace(comp, anchors=bad_anchors)
    fe = fe_preview(bad, 0.1)
    assert fe["preview_model"] == "placement-only", fe
    assert fe.get("elements") == [], (
        f"placement-only branch must return elements=[], got: {fe.get('elements')}"
    )
    assert "stress_ref" in fe, "stress_ref missing from placement-only response"
    assert "yield_mpa" in fe["stress_ref"] and "fatigue_50pct_mpa" in fe["stress_ref"]
