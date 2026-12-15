"""Pilot specs S1/S4: guide judgement (parasitic gating, normalised rotational floors, hash pin).

Slow tests run real bounded full evaluations (10-30 s each).
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.builder.design_bench import Requirements
from flexure_designer_gen3.builder.design_bench.evaluate import evaluate
from flexure_designer_gen3.builder.design_bench.pilot_baselines import S3_REFERENCE_NAME, candidates, place
from flexure_designer_gen3.builder.design_bench.pilot_specs import (
    GUIDE_SPEC_IDS, PILOT_SPEC_IDS, REDUCER_SPEC_IDS, load_pilot_spec, spec_sha256)
from flexure_designer_gen3.builder.examples import get_example

# Pinned: changing a pilot spec means re-measuring baselines and re-pinning (BENCH_VERSION bump).
PINNED_SHA256 = {
    "S1_guide_y_1to1": "90c7cd7b95272e370cafcdea2b694b5dde57f22de38ad2975536c480ddf855c6",
    "S4_guide_compact": "41fadca7394f9cc1b733f202e2a27f16aa9fe683dee575b10e9afe30a278a1ad",
    "S3_reducer_10x": "bf0b784d9a64a0b8c82241fbdd63162906d1348bed82d05e57543d2b922d5416",
    "S6_reducer_100x_edm": "c5370a3ee9172ae7366a3cf566eca323028dc55ae5eff364e5248efcbe314654",
}


def _req(**kw):
    base = dict(spec_id="T", tier="T1", goal_text="t", kinematic_class="guide", axis="y",
                process="wire_edm", material_id="spring_steel", stroke_mm=1.0, ratio_in_over_out=1.0)
    base.update(kw)
    return Requirements(**base)


def _fails(sc, gate=None):
    return [d for d in sc.diagnostics if d.margin_frac < 0 and (gate is None or d.gate == gate)]


def test_pilot_spec_hashes_are_pinned():
    for sid in PILOT_SPEC_IDS:
        assert spec_sha256(sid) == PINNED_SHA256[sid], f"{sid} changed; re-measure baselines and re-pin"


def test_pilot_specs_load_and_declare_guide_discriminators():
    for sid in GUIDE_SPEC_IDS:
        r = load_pilot_spec(sid)
        assert r.kinematic_class == "guide" and r.axis == "y" and r.stroke_mm == 1.0
        assert r.parasitic_rotation_max_rad and r.cross_translation_max_frac
        assert "rz" in r.stiffness_floors and r.stiffness_ref_length_mm and "x" in r.stiffness_floors
    assert load_pilot_spec("S1_guide_y_1to1").envelope_wh_mm is None
    assert load_pilot_spec("S4_guide_compact").envelope_wh_mm is not None


def test_rz_floor_requires_reference_length():
    with pytest.raises(ValueError, match="stiffness_ref_length_mm"):
        _req(stiffness_floors={"rz": 10.0})
    assert _req(stiffness_floors={"rz": 10.0}, stiffness_ref_length_mm=20.0)
    for bad in (0.0, -1.0, float("nan")):
        with pytest.raises(ValueError):
            _req(parasitic_rotation_max_rad=bad)
        with pytest.raises(ValueError):
            _req(cross_translation_max_frac=bad)
    r = _req(stiffness_floors={"rz": 10.0}, stiffness_ref_length_mm=20.0,
             cross_translation_max_frac=0.03, parasitic_rotation_max_rad=1e-4)
    assert Requirements.from_json(r.to_json()) == r


@pytest.mark.slow
def test_rz_floor_is_dimensionless_k_rz_over_k_travel_l2():
    comp = place(candidates()["single_blade_cantilever"]())
    raw = evaluate(comp, _req(stiffness_floors={"x": 1.0}))
    k_raw = raw.gate_inputs["G5.k_rz_over_k_y"]
    assert k_raw.unit == "mm^2"                      # raw k_rz/k_travel is NOT dimensionless
    L = 20.0
    sc = evaluate(comp, _req(stiffness_floors={"rz": 1e9}, stiffness_ref_length_mm=L))
    n = sc.gate_inputs["G5.k_rz_over_k_y"]
    assert n.unit == "k_ratio" and n.value == pytest.approx(k_raw.value / L ** 2, rel=1e-6)
    d = _fails(sc, "G5")
    assert d and d[0].metric == "k_rz/(k_y*L_ref^2)" and d[0].value == pytest.approx(n.value)
    # out-of-plane axes are reported, never gated
    assert "G5.k_z_over_k_y" in sc.gate_inputs and not [x for x in _fails(sc) if "k_z" in x.metric]


@pytest.mark.slow
def test_parasitic_rotation_and_cross_translation_are_gated_with_diagnostics():
    comp = place(candidates()["single_blade_cantilever"]())
    sc = evaluate(comp, _req(parasitic_rotation_max_rad=6e-5, cross_translation_max_frac=0.001))
    assert sc.verdict == "fail"
    rot = [d for d in _fails(sc, "G2") if d.metric == "output_rotation_rad"]
    assert rot and rot[0].value > 1e-2 and rot[0].limit == pytest.approx(6e-5)
    assert rot[0].margin_frac < 0 and rot[0].fidelity.startswith("beam-coupled-CR") and rot[0].hint
    cross = [d for d in _fails(sc, "G2") if d.metric == "cross_translation_frac"]
    assert cross and cross[0].limit == pytest.approx(0.001)
    # undeclared => reported, not gated
    free = evaluate(comp, _req())
    assert not _fails(free, "G2")
    assert free.gate_inputs["G2.output_rotation_rad"].finite


@pytest.mark.slow
def test_s1_cantilever_fails_on_rotation():
    sc = evaluate(place(candidates()["single_blade_cantilever"]()), load_pilot_spec("S1_guide_y_1to1"))
    assert sc.verdict == "fail"
    metrics = {d.metric for d in _fails(sc, "G2")}
    assert "output_rotation_rad" in metrics
    assert any(d.gate == "G5" and d.metric.startswith("k_rz") for d in _fails(sc))


@pytest.mark.slow
def test_s1_serpentine_fails_on_stiffness_floors():
    sc = evaluate(place(candidates()["serpentine"]()), load_pilot_spec("S1_guide_y_1to1"))
    assert sc.verdict == "fail"
    g5 = {d.metric for d in _fails(sc, "G5")}
    assert "k_x/k_y" in g5 and any(m.startswith("k_rz") for m in g5)


@pytest.mark.slow
def test_s1_compound_parallelogram_fails_only_on_stage_platform():
    # 2026-11-10: it passed before stage_min_platform_mm; its 4 x 13.7 mm stage was then the design-relevant failure.
    # Pilot run 5: unequal blade lengths also fail the finite-stroke parasitic (arc error does not cancel).
    name = "compound_parallelogram (example params, y)"
    sc = evaluate(place(candidates()[name]()), load_pilot_spec("S1_guide_y_1to1"))
    assert sc.verdict == "fail"
    # 2026-11-10 (mesh-converged mode): its realized parasitic ratio (~1e-5 scale) is also not converged
    # between 8 and 16 across; both failures are reported, the platform one is the design-relevant one.
    # ground-clamp fix 2026-11-11: the ~1e-5 realized parasitic is now mesh-converged (the clamp no longer
    # grabs blade roots), so "realized_parasitic_not_mesh_converged" is gone from the old three-item set.
    assert {(d.gate, d.metric) for d in _fails(sc)} == {("G2", "stage_min_platform"),
                                                        ("G2", "finite_stroke_parasitic")}, \
        (sc.notes, [d.to_dict() for d in _fails(sc)])
    assert sc.gate_inputs["G2.output_rotation_rad"].fidelity.startswith("beam-coupled-CR")


@pytest.mark.slow
def test_s1_platform_compound_passes_with_equal_blade_lengths():
    """Arc-cancelling reference baseline (2026-11-10). Its old 28 / 16 mm blades failed the finite-stroke
    parasitic at 1.6e-2; equal inner/outer length and thickness (14 / 14 mm, t 0.35) cancel the arc error."""
    name = "compound_parallelogram + 26x26 platform (S1 tune, y)"
    sc = evaluate(place(candidates()[name]()), load_pilot_spec("S1_guide_y_1to1"))
    assert sc.verdict == "pass", (sc.notes, [d.to_dict() for d in _fails(sc)])
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value < 1e-4
    assert sc.gate_inputs["G2.realized_parasitic_ratio"].value < 1e-4
    assert sc.gate_inputs["G2.stage_platform_w_mm"].value >= 26.0
    assert sc.gate_inputs["G3.max_combined_mpa"].value < 750.0
    assert sc.graded["footprint"].value == pytest.approx(1274.7, rel=0.02)
    assert sc.gate_inputs["G2.realized_parasitic_ratio"].fidelity == "realized-T6-graded(across=16)"
    assert 0.3 < sc.gate_inputs["G2.k_realized_over_beam"].value < 3.0     # reported, never gated


@pytest.mark.slow
def test_s4_platform_compound_fails_only_on_output_rotation():
    """S4 reference baseline with equal 20 / 20 mm blades (the longest that fits 45 x 45): the arc error
    cancels (finite-stroke parasitic ~4e-5, realized ~7e-6, both inside 1e-4) but output rotation reads
    ~1.0e-4 rad against 6e-5. The inner span is capped by the 12 mm platform (span <= H - 2 = 10 mm) and
    rotation falls with inner span, so this spec is not passable by blade length / thickness alone."""
    name = "compound_parallelogram + 12x12 platform (S4 tune, y)"
    req = load_pilot_spec("S4_guide_compact")
    sc = evaluate(place(candidates()[name](), req.envelope_wh_mm), req)
    assert sc.verdict == "fail"
    assert [(d.gate, d.metric) for d in _fails(sc)] == [("G2", "output_rotation_rad")], \
        (sc.notes, [d.to_dict() for d in _fails(sc)])
    assert sc.gate_inputs["G2.output_rotation_rad"].value == pytest.approx(1.0e-4, rel=0.15)
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value < req.parasitic_max
    n8 = sc.gate_inputs["G2.realized_parasitic_ratio_n8"]
    n16 = sc.gate_inputs["G2.realized_parasitic_ratio_n16"]
    spread = sc.gate_inputs["G2.realized_parasitic_ratio_spread"]
    assert n8.fidelity == "realized-T6-graded(across=8)" and n16.fidelity == "realized-T6-graded(across=16)"
    assert max(n8.value, n16.value) + spread.value <= req.parasitic_max


@pytest.mark.slow
def test_s1_tuned_parallel_guide_fails_only_on_platform_but_shipped_params_fail_stress():
    c = candidates()
    ok = evaluate(place(c["parallel_guide (tuned L35 t0.4 span20, y)"]()), load_pilot_spec("S1_guide_y_1to1"))
    assert ok.verdict == "fail"
    # pilot run 5: the unfolded parallelogram also fails the finite-stroke parasitic (~1.7e-2, arc error)
    assert {(d.gate, d.metric) for d in _fails(ok)} == {("G2", "stage_min_platform"),
                                                       ("G2", "finite_stroke_parasitic")}, \
        (ok.notes, [d.to_dict() for d in _fails(ok)])
    shipped = evaluate(place(c["parallel_guide (example params L20 t0.5 span20, y)"]()),
                       load_pilot_spec("S1_guide_y_1to1"))
    assert shipped.verdict == "fail" and _fails(shipped, "G3")   # 20 mm blades at +/-1 mm exceed 50% yield


@pytest.mark.slow
def test_s4_compound_parallelogram_fails_only_on_stage_platform_in_45x45():
    name = "compound_parallelogram (example params, y)"
    req = load_pilot_spec("S4_guide_compact")
    sc = evaluate(place(candidates()[name](), req.envelope_wh_mm), req)
    assert sc.verdict == "fail"
    # ground-clamp fix 2026-11-11: the ~1e-5 realized parasitic is now mesh-converged (the clamp no longer
    # grabs blade roots), so "realized_parasitic_not_mesh_converged" is gone from the old three-item set.
    assert {(d.gate, d.metric) for d in _fails(sc)} == {("G2", "stage_min_platform"),
                                                        ("G2", "finite_stroke_parasitic")}, \
        (sc.notes, [d.to_dict() for d in _fails(sc)])


def _clamped_clamped_guide():
    """Pilot run 2 S1 winner (agent-designed): two clamped-clamped blades (L 50, t 0.35) joined at mid-span
    by a rigid link. Cheap in footprint, but a strongly stiffening (membrane) spring: ~6x linear force."""
    from flexure_designer_gen3.builder.composition import Anchor, Composition, EnvelopeRect, ModuleInstance
    L, D, X0, Y0 = 50.0, 3.0, 3.0, 5.0

    def blade(i, y):
        return ModuleInstance(instance_id=i, module_id="fixed_fixed_blade", x_mm=X0, y_mm=y,
                              parameters={"length_mm": L, "thickness_mm": 0.35,
                                          "out_of_plane_thickness_mm": 6.0, "n_seg": 16})
    xm = X0 + L / 2
    return Composition(
        envelope=EnvelopeRect(width_mm=L + 6, height_mm=2 * Y0),
        anchors=(
            Anchor(id="a", role="mount", x_mm=X0, y_mm=Y0 - D),
            Anchor(id="b", role="mount", x_mm=X0 + L, y_mm=Y0 - D),
            Anchor(id="c", role="mount", x_mm=X0, y_mm=Y0 + D),
            Anchor(id="d", role="mount", x_mm=X0 + L, y_mm=Y0 + D),
            Anchor(id="drive", role="input", x_mm=xm, y_mm=Y0 - D, force_n=1.0, force_axis="y",
                   max_stroke_mm=1.0),
            Anchor(id="readout", role="output", x_mm=xm, y_mm=Y0 - D, motion_axis="y"),
        ),
        modules=(
            blade("b1", Y0 - D), blade("b2", Y0 + D),
            ModuleInstance(instance_id="link", module_id="rigid_link_straight", x_mm=xm, y_mm=Y0 - D,
                           rotation_deg=90.0, parameters={"length_mm": 2 * D, "link_width_mm": 2.0}),
        ),
    )


def test_pilot_specs_declare_force_linearity_limit():
    for sid in GUIDE_SPEC_IDS:
        assert load_pilot_spec(sid).force_ratio_to_linear_max == 1.25


def test_pilot_specs_declare_stage_platform():
    assert load_pilot_spec("S1_guide_y_1to1").stage_min_platform_mm == (26.0, 26.0)   # M3 20 mm pattern + margin
    assert load_pilot_spec("S4_guide_compact").stage_min_platform_mm == (12.0, 12.0)


@pytest.mark.slow
def test_s1_clamped_clamped_guide_fails_on_force_linearity_while_stress_passes():
    sc = evaluate(_clamped_clamped_guide(), load_pilot_spec("S1_guide_y_1to1"))
    assert sc.verdict == "fail"
    f = [d for d in _fails(sc, "G2") if d.metric == "force_ratio_to_linear"]
    assert len(f) == 1 and f[0].limit == pytest.approx(1.25)
    assert f[0].value == pytest.approx(6.09, rel=0.1)
    assert sc.gate_inputs["G3.force_ratio_to_linear"].value == pytest.approx(f[0].value)
    assert not _fails(sc, "G3")        # the stress gate itself passes (b+a ~715 MPa < 750)


def test_s4_ranks_on_output_rotation_with_resolution_floor_and_footprint_tiebreak():
    from flexure_designer_gen3.builder.design_bench.scorecard import rank_key
    assert load_pilot_spec("S4_guide_compact").primary_metric == "output_rotation"
    g = lambda rot, fp: {"output_rotation_rad": {"value": rot}, "footprint": {"value": fp}}
    # noise-level rotations tie, footprint decides
    assert rank_key("output_rotation", g(1e-16, 900.0)) < rank_key("output_rotation", g(5e-7, 1000.0))
    assert rank_key("output_rotation", g(0.0, 1000.0)) == rank_key("output_rotation", g(9e-7, 1000.0))
    # above the floor the rotation decides, even against a smaller footprint
    assert rank_key("output_rotation", g(2e-6, 900.0)) > rank_key("output_rotation", g(1.5e-6, 1500.0))
    # higher-is-better metric flips sign
    h = lambda m, fp: {"stress_margin": {"value": m}, "footprint": {"value": fp}}
    assert rank_key("stress_margin", h(0.6, 1.0)) < rank_key("stress_margin", h(0.5, 1.0))


def test_frame_fell_back_hint_states_the_numbers():
    from flexure_designer_gen3.builder.design_bench.evaluate import _frame_hint
    msg = _frame_hint({"envelope_mm": (45.0, 45.0), "margin_mm": 6.9, "fell_back": True,
                       "expanded_for_mounts": False, "mechanism_bounds": (9.0, 6.225, 35.0, 38.775)})
    for frag in ("45 x 45", "6.90 mm", "31.20 x 31.20", "26.00 x 32.55", "y by 1.35 mm"):
        assert frag in msg, msg
    assert "x by" not in msg


# ---- reducer pilot specs (S3 10:1, S6 100:1) and their baseline outcome (2026-11-11) -----------------------
_BASELINES = "docs/experiments/artifacts/2026-11-10-design-agent-v0/pilot_baselines.json"


def test_reducer_pilot_specs_declare_what_a_reducer_needs_to_be_judgeable():
    s3, s6 = (load_pilot_spec(i) for i in REDUCER_SPEC_IDS)
    for r, ratio, band in ((s3, 10.0, (9.0, 11.0)), (s6, 100.0, (70.0, 130.0))):
        assert r.kinematic_class == "reducer" and r.axis == "y" and r.stroke_mm == 1.0
        assert r.ratio_in_over_out == ratio and r.resolved_ratio_band == band     # POSITIVE: same sense, gen3 convention
        assert r.parasitic_max is not None        # an undeclared limit leaves a reducer unjudgeable (never pass)
        assert r.process == "wire_edm" and r.material_id == "spring_steel" and r.stress_fraction_max == 0.5
        assert r.stress_gate == "combined" and r.envelope_wh_mm is None
    assert (s3.parasitic_max, s6.parasitic_max) == (0.05, 0.01)
    assert s3.stage_min_platform_mm is None and s6.stage_min_platform_mm == (26.0, 26.0)   # platform on S6 only
    assert s6.payload_kg == 0.32 and s3.payload_kg is None
    # amendment 17: S6 only: plate depth 3 to 20 mm is free, out-of-plane payload gate (CG 20 mm above the plate face,
    # cylinder 34 x 80 mm; controller assumptions, Q-BENCH-8)
    assert s6.plate_depth_range_mm == (3.0, 20.0) and s3.plate_depth_range_mm is None
    assert (s6.payload_cg_above_face_mm, s6.payload_diameter_mm, s6.payload_length_mm) == (20.0, 34.0, 80.0)
    assert s6.payload_cg_along_axis_mm == 25.0      # amendment 18


def test_reducer_baselines_artifact_records_no_passing_baseline_with_first_failing_check():
    """Outcome of the baseline pass over the library's reducers: NO LIBRARY candidate passes S3 or S6 (only the
    hand-built references do). The artifact holds, per candidate, every failing check with measured value and limit."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    d = json.loads((root / _BASELINES).read_text())["specs"]
    for sid in REDUCER_SPEC_IDS:
        sp = d[sid]
        assert sp["spec_sha256"] == PINNED_SHA256[sid]
        assert sp["candidates"]
        # Each reducer spec has exactly one passing candidate, its hand-built reference (S3: two chained levers;
        # S6: two chained levers driving a compound-parallelogram platform, both 2026-11-11). No LIBRARY reducer passes.
        from flexure_designer_gen3.builder.design_bench.pilot_baselines import S6_REFERENCE_NAME  # noqa: PLC0415
        ref = {"S3_reducer_10x": S3_REFERENCE_NAME, "S6_reducer_100x_edm": S6_REFERENCE_NAME}[sid]
        lib = [c for c in sp["candidates"] if c["design"] != ref]
        assert all(c["verdict"] == "fail" and c["first_failing_gate"] and c["failing"] for c in lib), sid
        assert len(lib) == len(sp["candidates"]) - 1 and sp["best_baseline"]["design"] == ref
    s6 = {c["design"]: c for c in d["S6_reducer_100x_edm"]["candidates"]}
    # the compact 100:1 reducer: realized ratio is ~2.2x the beam ratio, outside the band
    cr = s6["compact_reducer 100:1 (default, unfolded)"]
    assert cr["metrics"]["G2.realized_ratio_in_over_out"]["value"] > 130.0
    assert cr["metrics"]["G2.audit_signed_ratio"]["value"] < 130.0
    # a single lever inverts: the SIGN is the failing ratio reading
    assert s6["lever 100:1 (arms 100/1, hinge L4 t0.5)"]["metrics"]["G2.realized_ratio_in_over_out"]["value"] < 0
    # even with the target ratio lowered until the realized ratio is in band, parasitic and stress fail
    m = s6["compact_reducer 100:1 (target ratio set to 50 so the realized ratio is ~89)"]
    assert 70.0 <= m["metrics"]["G2.realized_ratio_in_over_out"]["value"] <= 130.0
    assert {f["metric"] for f in m["failing"]} >= {"finite_stroke_parasitic", "max_sum_stress_mpa"}


@pytest.mark.slow
def test_s6_compact_reducer_fails_the_band_on_the_realized_ratio_not_the_beam_ratio():
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import reducer_candidates
    b = reducer_candidates()["compact_reducer 100:1 (default, unfolded)"][1]
    sc = evaluate(place(b()), load_pilot_spec("S6_reducer_100x_edm"))
    assert sc.verdict == "fail"
    f = [d for d in _fails(sc, "G2") if d.metric == "realized_ratio_in_over_out"]
    assert f and f[0].value == pytest.approx(212.0, rel=0.05)   # ground-clamp fix 2026-11-11: was 222.7 +-5 %, finer level now 206.3 (n=8 211.7)
    assert sc.gate_inputs["G2.audit_signed_ratio"].value == pytest.approx(93.2, rel=0.05)


def test_s3_reference_artifact_row_passes_every_gate_with_positive_sign():
    """The hand-sized two-lever S3 reference is the only S3 baseline that passes; the artifact row records
    realized ratio in band at BOTH mesh levels, positive sign, both parasitics under 0.05, stress under 750 MPa."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    sp = json.loads((root / _BASELINES).read_text())["specs"]["S3_reducer_10x"]
    assert sp["best_baseline"]["design"] == S3_REFERENCE_NAME
    row = next(c for c in sp["candidates"] if c["design"] == S3_REFERENCE_NAME)
    assert row["verdict"] == "pass" and not row["failing"]
    m = row["metrics"]
    for k in ("G2.realized_ratio_in_over_out_n8", "G2.realized_ratio_in_over_out_n16"):
        assert 9.0 <= m[k]["value"] <= 11.0
    assert m["G2.realized_parasitic_ratio"]["value"] < 0.05 and m["G2.finite_stroke_parasitic"]["value"] < 0.05
    assert m["G3.max_sum_mpa"]["value"] < 750.0


@pytest.mark.slow
def test_s3_reference_passes_s3_live():
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import s3_reference_two_lever
    sc = evaluate(place(s3_reference_two_lever()), load_pilot_spec("S3_reducer_10x"))
    assert sc.verdict == "pass", [(d.gate, d.metric, d.value) for d in sc.diagnostics if d.margin_frac < 0]
    assert 9.0 <= sc.gate_inputs["G2.realized_ratio_in_over_out"].value <= 11.0


@pytest.mark.slow
def test_s6_reference_passes_s6_live():
    """The hand-built S6 reference (two levers + compound-parallelogram platform) passes every gate at the full tier:
    realized ratio in band at both mesh levels with positive sign, parasitic far under 0.01, corrected stress under limit."""
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import S6_REFERENCE_NAME, reducer_candidates, \
        s6_reference_two_lever_guided
    assert reducer_candidates()[S6_REFERENCE_NAME] == (100, s6_reference_two_lever_guided)
    sc = evaluate(place(s6_reference_two_lever_guided()), load_pilot_spec("S6_reducer_100x_edm"))
    assert sc.verdict == "pass", [(d.gate, d.metric, d.value) for d in sc.diagnostics if d.margin_frac < 0]
    gi = sc.gate_inputs
    for k in ("G2.realized_ratio_in_over_out_n8", "G2.realized_ratio_in_over_out_n16"):
        assert 70.0 <= gi[k].value <= 130.0
    assert gi["G2.realized_parasitic_ratio"].value < 0.01 and gi["G2.finite_stroke_parasitic"].value < 0.01
    assert gi["G3.corrected_stress_mpa"].value < 750.0
    assert gi["G5.payload_f1_hz"].value >= 150.0 and gi["G5.output_stiffness_input_held_n_per_mm"].value > 1000.0
    # amendment 17: the reference is 8 mm deep, the smallest of {3, 5, 6, 8, 10, 12, 15, 20} that clears the out-of-plane
    # payload gate (3 mm reads 56.8 Hz, 6 mm 138.8 Hz); the beam-ratio wire-offset readings are informational
    assert gi["G1.plate_depth_mm"].value == 8.0 and gi["G5.oop_f1_hz"].value >= 150.0
    assert 85.0 < gi["G2.beam_ratio_wire_plus10um"].value < 95.0 and 85.0 < gi["G2.beam_ratio_wire_minus10um"].value < 95.0


def test_s6_floating_stage_negative_example_fails_the_payload_gate_and_is_not_a_candidate():
    """The first S6 reference drove the compound's intermediate bar; the payload gate (input held) fails it:
    k_out about 27.5 N/mm, resonance about 47 Hz, sag about 114 um (beam model, no FE needed)."""
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import (
        S6_FLOATING_STAGE_NEGATIVE_NAME, reducer_candidates, s6_floating_stage_negative_example,
        s6_reference_two_lever_guided)
    assert S6_FLOATING_STAGE_NEGATIVE_NAME not in reducer_candidates()
    req = load_pilot_spec("S6_reducer_100x_edm")
    assert req.min_f1_hz == 150.0
    out = {}
    for name, b in (("old", s6_floating_stage_negative_example), ("new", s6_reference_two_lever_guided)):
        acc = ev._Acc()
        ev._g5_reducer_payload(acc, place(b()), req)
        out[name] = (acc.gate_inputs["G5.output_stiffness_input_held_n_per_mm"].value,
                     acc.gate_inputs["G5.payload_f1_hz"].value, "G5" in acc.fails)
    # 46.7 Hz before amendment 17; the in-plane mass now includes the 15.9 g platform plate at 3 mm, 45.6 Hz
    assert out["old"][0] == pytest.approx(27.5, rel=0.03) and out["old"][1] == pytest.approx(45.6, rel=0.03)
    assert out["old"][2] is True
    assert out["new"][0] > 1000.0 and out["new"][1] > 150.0 and out["new"][2] is False
