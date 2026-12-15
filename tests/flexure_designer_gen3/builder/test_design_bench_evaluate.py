"""A2-min: design_bench.evaluate for kinematic classes guide + reducer (fail-closed).

Realized-FEA-backed tests are marked slow (15-50 s each). Fast tier / early-exit tests are not.
"""
from __future__ import annotations

import dataclasses
import math

import pytest

from flexure_designer_gen3.builder.design_bench import Requirements
from flexure_designer_gen3.builder.design_bench.evaluate import evaluate
from flexure_designer_gen3.builder.examples import get_example


def _req(**kw):
    base = dict(spec_id="T", tier="T1", goal_text="t", kinematic_class="guide", axis="x",
                process="wire_edm", material_id="spring_steel", stroke_mm=0.1)
    base.update(kw)
    return Requirements(**base)


def _fails(sc, gate=None):
    return [d for d in sc.diagnostics if d.margin_frac < 0 and (gate is None or d.gate == gate)]


@pytest.mark.slow
def test_parallel_guide_passes_full_tier():
    sc = evaluate(get_example("parallel_guide"), _req(stiffness_floors={"y": 50.0}))
    assert sc.verdict == "pass", (sc.notes, [d.to_dict() for d in sc.diagnostics])
    assert not _fails(sc)
    for key in ("G2.realized_ratio_in_over_out", "G3.max_combined_mpa", "G3.max_bending_mpa",
                "G5.k_y_over_k_x"):
        assert sc.gate_inputs[key].finite
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].fidelity == "realized-T6-graded(across=16)"
    k = sc.gate_inputs["G2.k_realized_over_beam"]       # reported, never gated
    assert k.finite and 0.3 < k.value < 3.0
    assert sc.gate_inputs["G3.max_combined_mpa"].fidelity.startswith("beam-coupled-CR")
    assert any(n.startswith("wall_s:G2=") for n in sc.notes)
    assert "footprint" in sc.graded


@pytest.mark.slow
def test_serpentine_spring_is_not_a_guide_when_floors_declared():
    # Without floors a serpentine clears kinematic validity (it articulates): the floors are
    # what separate a spring from a guide.
    sc = evaluate(get_example("serpentine"),
                  _req(axis="y", stroke_mm=2.0, stiffness_floors={"x": 20.0}))
    assert sc.verdict == "fail"
    d = _fails(sc, "G5")
    assert d and d[0].metric == "k_x/k_y"
    assert d[0].value < d[0].limit and d[0].margin_frac < 0
    assert d[0].fidelity == "beam-linear-isotropic"


def test_subfloor_blade_fails_g1b_with_offending_id():
    comp = get_example("parallel_guide")
    victim = next(m for m in comp.modules if m.module_id == "fixed_guided_blade")
    thin = dataclasses.replace(victim, parameters={**victim.parameters, "thickness_mm": 0.2})
    comp = dataclasses.replace(comp, modules=tuple(thin if m is victim else m for m in comp.modules))
    sc = evaluate(comp, _req())
    assert sc.verdict == "fail"
    d = _fails(sc, "G1b")
    assert len(d) == 1 and d[0].offending_ids == (victim.instance_id,)
    assert d[0].value == pytest.approx(0.2) and d[0].limit == pytest.approx(0.35)
    assert d[0].margin_frac == pytest.approx((0.2 - 0.35) / 0.35)


def test_precision_reducer_example_fails_g1b_and_names_it():
    # The shipped precision_reducer has 0.2 mm couplers: below the wire_edm 0.35 mm floor.
    sc = evaluate(get_example("precision_reducer"),
                  _req(kinematic_class="reducer", axis="y", stroke_mm=0.005, ratio_in_over_out=100.0))
    assert sc.verdict == "fail"
    assert _fails(sc, "G1b")


@pytest.mark.slow
def test_compact_reducer_realized_ratio_converges_to_221_and_fails_the_100_band():
    """compact_reducer default: beam audit ~100.5:1; the mesh-converged realized ratio is ~+221
    (docs/experiments/2026-11-10-realized-fea-mesh-convergence.md: 231/224/225/222 at 2/4/8/16 across).
    The two scorer levels (8, 16) agree within 5 %, so the finer value is JUDGED: the reducer fails the
    [70, 130] band on a real wrong-ratio verdict (2.2x the beam value), not on a mesh-convergence refusal."""
    from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS, build_compact_reducer
    comp = build_compact_reducer(DEFAULT_PARAMS)
    sc = evaluate(comp, _req(kinematic_class="reducer", axis="y", stroke_mm=0.05,
                             ratio_in_over_out=100.0))
    assert sc.verdict == "fail"
    g2 = _fails(sc, "G2")
    assert [d.metric for d in g2] == ["realized_ratio_in_over_out"], [d.to_dict() for d in g2]
    coarse = sc.gate_inputs["G2.realized_ratio_in_over_out_n8"]
    fine = sc.gate_inputs["G2.realized_ratio_in_over_out_n16"]
    assert coarse.fidelity == "realized-T6-graded(across=8)" and fine.fidelity == "realized-T6-graded(across=16)"
    # ground-clamp fix 2026-11-11: n=8 225.4 -> 211.7 (old fine pin 221.8, n=16 now 206.3; mount disc no longer clamps flexures)
    # boundary-split fix 2026-11-11: n=8 211.7 -> 206.9, n=16 206.3 -> 207.6 (the outline now follows the size field)
    assert coarse.value == pytest.approx(206.9, rel=0.03) and fine.value == pytest.approx(207.6, rel=0.03)
    assert abs(coarse.value - fine.value) / abs(fine.value) < 0.05
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].value == pytest.approx(fine.value)
    assert sc.gate_inputs["G2.audit_signed_ratio"].value == pytest.approx(100.5, rel=0.02)


@pytest.mark.parametrize("kind,kw", [
    ("amplifier", dict(kinematic_class="amplifier", ratio_in_over_out=0.333, stroke_mm=0.05, axis="y")),
    ("pivot", dict(kinematic_class="pivot", axis="theta", stroke_mm=None, stroke_rad=0.05)),
])
def test_unsupported_classes_are_unjudgeable(kind, kw):
    ex = "lever_amplifier" if kind == "amplifier" else "flexure_pivot"
    sc = evaluate(get_example(ex), _req(**kw))
    assert sc.verdict == "unjudgeable"
    assert any("no validator implemented" in d.hint for d in sc.diagnostics)


def test_verifier_exception_is_error(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod

    def boom(comp, **kw):
        raise RuntimeError("synthetic verifier crash")
    monkeypatch.setattr(audit_mod, "audit_composition", boom)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert sc.verdict == "error"
    assert any("G0.audit_composition" in n for n in sc.notes)


def test_nan_stress_is_error_and_names_field(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def nan_stress(comp, **kw):
        return dataclasses.replace(real(comp, **kw), max_combined_stress_mpa=float("nan"))
    monkeypatch.setattr(audit_mod, "audit_composition", nan_stress)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert sc.verdict == "error"
    assert any("G3.max_combined_mpa" in n for n in sc.notes)
    assert math.isfinite(len(sc.to_json()))  # strict JSON still serialises


def test_realized_exception_and_nan_are_error(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf
    comp = get_example("parallel_guide")

    def boom(*a, **k):
        raise RuntimeError("fem exploded")
    monkeypatch.setattr(rf, "verify_realized", boom)
    sc = evaluate(comp, _req())
    assert sc.verdict == "error" and any("G2.verify_realized" in n for n in sc.notes)

    ok = rf.RealizedVerdict(process="wire_edm", ok=True, reason=None,
                            realized_signed_ratio_input_over_output=float("nan"),
                            realized_parasitic_ratio=0.0, dof_ok=True)
    monkeypatch.setattr(rf, "verify_realized", lambda *a, **k: ok)
    sc = evaluate(comp, _req(ratio_in_over_out=1.0))
    assert sc.verdict == "error"
    assert "G2.realized_ratio_in_over_out" in " ".join(sc.notes) or any(
        "G2.realized" in n for n in sc.notes)


def test_dof_ok_defaulted_is_error(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf
    v = rf.RealizedVerdict(process="wire_edm", ok=True, reason=None,
                           realized_signed_ratio_input_over_output=1.0,
                           realized_parasitic_ratio=0.0, dof_ok=None)
    monkeypatch.setattr(rf, "verify_realized", lambda *a, **k: v)
    sc = evaluate(get_example("parallel_guide"), _req())
    assert sc.verdict == "error" and any("G2.dof_ok" in n for n in sc.notes)


def test_fast_tier_never_passes():
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert sc.tier == "fast" and sc.verdict == "unjudgeable"
    assert not _fails(sc)
    # a clearly failing design is also never "fail" at fast tier
    comp = get_example("parallel_guide")
    victim = next(m for m in comp.modules if m.module_id == "fixed_guided_blade")
    thin = dataclasses.replace(victim, parameters={**victim.parameters, "thickness_mm": 0.2})
    comp = dataclasses.replace(comp, modules=tuple(thin if m is victim else m for m in comp.modules))
    sc = evaluate(comp, _req(), tier="fast")
    assert sc.verdict == "unjudgeable" and _fails(sc, "G1b")


def test_stress_gate_uses_combined_and_reports_bending():
    sc = evaluate(get_example("parallel_guide"), _req(stress_fraction_max=0.01), tier="fast")
    d = _fails(sc, "G3")
    assert d and d[0].metric == "max_sum_stress_mpa"   # 'combined' gate = extreme fibre bending + axial
    assert "G3.max_combined_mpa" in sc.gate_inputs
    assert d[0].limit == pytest.approx(15.0)
    assert "G3.max_bending_mpa" in sc.gate_inputs
    assert any(x.metric.startswith("dominant_stress_mode") for x in sc.diagnostics)


# --------------------------------------------------------------------------------------
# Reducer G2 rule (articulation reported, not gating) + stress_gate opt-in
# --------------------------------------------------------------------------------------
def _lever():
    from flexure_designer_gen3.builder import materials
    from flexure_designer_gen3.builder.recipes import build_lever
    return materials.with_material(
        build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}),
        "spring_steel")


def _lever_req(target, band):
    return _req(kinematic_class="reducer", axis="y", stroke_mm=0.05, ratio_in_over_out=target,
                ratio_band_in_over_out=band)


@pytest.mark.slow
def test_plain_lever_reducer_passes_g2_despite_low_articulation():
    """A plain 10:1 lever (gate-clean on wire_edm, realized ratio ~ -10.18 vs beam -9.99) reads
    not_articulating (the metric was calibrated on translation guides) but must pass G2 for a reducer.
    No gate fails (stress 62.6 MPa vs 750), but the overall verdict is UNJUDGEABLE, not pass: this
    requirement declares no ``parasitic_max`` and articulation is not gated for reducers, so output
    quality is unchecked (the bare lever's realized parasitic ratio is ~5.2: the output point 1 mm
    from the pivot moves mostly sideways). A reducer spec must declare a parasitic limit."""
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert not _fails(sc, "G2"), [d.to_dict() for d in _fails(sc, "G2")]
    assert sc.verdict == "unjudgeable", (sc.notes, [d.to_dict() for d in sc.diagnostics])
    assert any("parasitic_max not declared" in n for n in sc.not_checked), sc.not_checked
    # lever is mesh-converged: about -10.06 at both levels (beam -10.4); ground-clamp fix 2026-11-11 moved it
    # from -10.39 (mount disc no longer clamps the hinge root)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n8"].value == pytest.approx(-10.06, abs=0.3)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n16"].value == pytest.approx(-10.06, abs=0.3)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].value == pytest.approx(-10.06, abs=0.3)  # finer used (was -10.39 before the ground-clamp fix)
    # articulation is still REPORTED: dof_ok False (low articulation) + an explicit non-gating diagnostic
    assert sc.gate_inputs["G2.dof_ok_reported"].value == 0.0
    assert any(d.metric == "articulation_not_gated_for_reducer" for d in sc.diagnostics)


@pytest.mark.slow
def test_plain_lever_wrong_sign_target_fails_g2_on_ratio():
    sc = evaluate(_lever(), _lever_req(10.0, (9.0, 11.0)))
    d = [x for x in _fails(sc, "G2") if x.metric == "realized_ratio_in_over_out"]
    assert sc.verdict == "fail" and d
    assert d[0].value < 0 and "SIGN INVERTED" in d[0].hint


def _stub_realized(monkeypatch, **kw):
    from flexure_designer_gen3.builder import realized_fea as rf
    base = dict(process="wire_edm", ok=False, reason="not_articulating",
                realized_signed_ratio_input_over_output=10.18, realized_parasitic_ratio=5.0,
                dof_ok=False, n_soft_modes=1, realized_ratio_in_over_out_signed=-10.18,
                realized_readout_method="rigid_fit_host_body")
    base.update(kw)
    v = rf.RealizedVerdict(**base)
    monkeypatch.setattr(rf, "verify_realized", lambda *a, **k: v)


@pytest.mark.parametrize("flag", ["host_body_not_rigid", "host_body_unresolved_nearest_nodes_used"])
def test_reducer_readout_flag_blocks_g2_with_flag_diagnostic(monkeypatch, flag):
    _stub_realized(monkeypatch, realized_readout_flags=(flag,))
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert sc.verdict != "pass"
    g2 = _fails(sc, "G2")
    assert [d.metric for d in g2] == ["realized_readout_untrusted"]   # not a wrong-ratio failure
    assert flag in g2[0].hint and "NOT a wrong-ratio" in g2[0].hint


def test_reducer_stubbed_unflagged_in_band_has_no_g2_failure(monkeypatch):
    _stub_realized(monkeypatch)
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert not _fails(sc, "G2")


def _stub_realized_by_mesh(monkeypatch, coarse, fine, fine_raises=False, fine_ok=True,
                           para=(5.0, 5.0)):
    """verify_realized stub whose result depends on the ``flexure_mesh`` level it is called with.
    Records the ``elements_across`` of every call (None = default path)."""
    from flexure_designer_gen3.builder import realized_fea as rf
    calls = []

    def fake(*a, flexure_mesh=None, **k):
        n = getattr(flexure_mesh, "elements_across", None)
        calls.append(n)
        is_fine = n is not None and n >= 16
        if is_fine and fine_raises:
            raise RuntimeError("fine mesh blew up")
        r = fine if is_fine else coarse
        if is_fine and not fine_ok:
            return rf.RealizedVerdict(process="wire_edm", ok=False, reason="solve_diverged")
        return rf.RealizedVerdict(process="wire_edm", ok=False, reason="not_articulating",
                                  realized_signed_ratio_input_over_output=abs(r),
                                  realized_ratio_in_over_out_signed=r,
                                  realized_parasitic_ratio=para[1] if is_fine else para[0],
                                  dof_ok=False, n_soft_modes=1, realized_readout_method="rigid_fit_host_body")
    monkeypatch.setattr(rf, "verify_realized", fake)
    return calls


def test_reducer_mesh_agree_uses_finer_value(monkeypatch):
    calls = _stub_realized_by_mesh(monkeypatch, -10.0, -10.2)        # 2 % apart
    sc = evaluate(_lever(), _lever_req(-10.0, (-10.5, -9.5)))
    assert calls == [8, 16]                                          # converged mode only, two levels
    assert not _fails(sc, "G2"), [d.to_dict() for d in _fails(sc, "G2")]
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].value == pytest.approx(-10.2)   # finer value
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].fidelity == "realized-T6-graded(across=16)"
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n8"].value == pytest.approx(-10.0)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n16"].value == pytest.approx(-10.2)
    assert any("mesh-converged mode" in n for n in sc.notes)


def test_reducer_mesh_agree_band_check_uses_finer_value(monkeypatch):
    # both levels outside the band and the spread (0.05) cannot bring either back in: judged, on the finer value
    _stub_realized_by_mesh(monkeypatch, -10.4, -10.45)
    sc = evaluate(_lever(), _lever_req(-10.0, (-10.3, -9.0)))
    d = [x for x in _fails(sc, "G2")]
    assert [x.metric for x in d] == ["realized_ratio_in_over_out"] and d[0].value == pytest.approx(-10.45)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_spread"].value == pytest.approx(0.05)


def test_reducer_spread_straddling_a_band_edge_is_not_converged(monkeypatch):
    # -10.0 / -10.4 are 0.4 apart; with that spread the finer value could be inside or outside [-10.3, -9.0]
    _stub_realized_by_mesh(monkeypatch, -10.0, -10.4)
    sc = evaluate(_lever(), _lever_req(-10.0, (-10.3, -9.0)))
    assert [x.metric for x in _fails(sc, "G2")] == ["realized_not_mesh_converged"]


def test_reducer_mesh_disagree_fails_not_converged_with_both_values(monkeypatch):
    _stub_realized_by_mesh(monkeypatch, -10.0, -12.0)                # 16.7 % apart
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert sc.verdict == "fail"
    g2 = _fails(sc, "G2")
    assert [d.metric for d in g2] == ["realized_not_mesh_converged"]   # not a wrong-ratio verdict
    assert "-10" in g2[0].hint and "-12" in g2[0].hint and "mesh-dependent" in g2[0].hint
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n8"].value == pytest.approx(-10.0)
    assert sc.gate_inputs["G2.realized_ratio_in_over_out_n16"].value == pytest.approx(-12.0)


@pytest.mark.parametrize("kw", [dict(fine_raises=True), dict(fine_ok=False)])
def test_reducer_finer_run_failure_is_never_pass(monkeypatch, kw):
    """The finer level is the primary solve: a raise is an ERROR, a failed verdict a G2 failure."""
    _stub_realized_by_mesh(monkeypatch, -10.0, -10.0, **kw)
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert sc.verdict in ("error", "fail")


def test_parasitic_spread_that_cannot_flip_the_verdict_is_judged_pass(monkeypatch):
    """2.0e-6 vs 2.4e-6 (20 % apart) and 2.5e-5 vs 1.3e-5 (a 2x scatter) are both far inside the 1e-4 limit:
    max + spread <= limit, so the verdict is PASS on the finer value, with the spread reported."""
    for para in ((2.0e-6, 2.4e-6), (2.49e-5, 1.33e-5)):
        _stub_realized_by_mesh(monkeypatch, 1.0, 1.0, para=para)
        sc = evaluate(get_example("parallel_guide"), _req(parasitic_max=1e-4))
        ms = [d.metric for d in _fails(sc, "G2")]
        assert "realized_parasitic_not_mesh_converged" not in ms and "realized_parasitic_ratio" not in ms
        assert sc.gate_inputs["G2.realized_parasitic_ratio"].value == pytest.approx(para[1])      # finer level
        assert sc.gate_inputs["G2.realized_parasitic_ratio_spread"].value == pytest.approx(abs(para[0] - para[1]))


def test_parasitic_both_levels_clearly_over_the_limit_fails_on_the_value(monkeypatch):
    _stub_realized_by_mesh(monkeypatch, 1.0, 1.0, para=(3.0e-4, 3.2e-4))     # min - spread = 2.8e-4 > 1e-4
    sc = evaluate(get_example("parallel_guide"), _req(parasitic_max=1e-4))
    ms = [d.metric for d in _fails(sc, "G2")]
    assert "realized_parasitic_ratio" in ms and "realized_parasitic_not_mesh_converged" not in ms


def test_parasitic_spread_straddling_the_limit_fails_not_converged(monkeypatch):
    _stub_realized_by_mesh(monkeypatch, 1.0, 1.0, para=(6.0e-5, 9.0e-5))     # max + 3e-5 > 1e-4 >= min - 3e-5
    sc = evaluate(get_example("parallel_guide"), _req(parasitic_max=1e-4))
    ms = [d.metric for d in _fails(sc, "G2")]
    assert "realized_parasitic_not_mesh_converged" in ms
    assert "realized_parasitic_ratio" not in ms         # unconverged value is not judged against the limit


def test_guide_is_solved_at_both_levels_in_converged_mode(monkeypatch):
    calls = _stub_realized_by_mesh(monkeypatch, 1.0, 1.0)
    evaluate(get_example("parallel_guide"), _req())
    assert calls == [8, 16]


@pytest.mark.parametrize("flag", ["host_body_not_rigid", "host_body_unresolved_nearest_nodes_used"])
def test_guide_readout_flag_fails_g2_with_untrusted_diagnostic(monkeypatch, flag):
    _stub_realized(monkeypatch, realized_signed_ratio_input_over_output=1.0,
                   realized_ratio_in_over_out_signed=1.0, realized_readout_flags=(flag,))
    sc = evaluate(get_example("parallel_guide"), _req())
    assert sc.verdict == "fail"
    assert "realized_readout_untrusted" in [d.metric for d in _fails(sc, "G2")]


def test_mechanism_dropped_reason_has_a_hint(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf
    v = rf.RealizedVerdict(process="wire_edm", ok=False, reason=rf.REASON_MECHANISM_DROPPED)
    monkeypatch.setattr(rf, "verify_realized", lambda *a, **k: v)
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)))
    assert [d.metric for d in _fails(sc, "G2")] == ["realized:mechanism_dropped_from_plate"]


def test_guide_not_articulating_still_fails_g2(monkeypatch):
    _stub_realized(monkeypatch, realized_signed_ratio_input_over_output=1.0,
                   realized_ratio_in_over_out_signed=1.0)
    sc = evaluate(get_example("parallel_guide"), _req())
    assert sc.verdict == "fail"
    assert [d.metric for d in _fails(sc, "G2")] == ["realized:not_articulating"]


def test_stress_gate_bending_vs_combined_gates_the_named_field(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def stub(comp, **kw):   # sum/combined above the limit (1500*0.5=750 MPa), bending below
        return dataclasses.replace(real(comp, **kw), max_combined_stress_mpa=900.0,
                                   max_sum_stress_mpa=900.0, max_bending_stress_mpa=100.0)
    monkeypatch.setattr(audit_mod, "audit_composition", stub)
    comp = get_example("parallel_guide")
    c = evaluate(comp, _req(), tier="fast")
    assert [d.metric for d in _fails(c, "G3")] == ["max_sum_stress_mpa"]
    b = evaluate(comp, _req(stress_gate="bending"), tier="fast")
    assert not _fails(b, "G3")
    assert b.gate_inputs["G3.max_combined_mpa"].value == 900.0
    assert b.gate_inputs["G3.max_bending_mpa"].value == 100.0
    assert b.gate_inputs["G3.gated_stress_mpa"].value == 100.0
    assert any("G3 stress gate: bending" in n for n in b.notes)

    def stub2(comp, **kw):  # bending above the limit
        return dataclasses.replace(real(comp, **kw), max_combined_stress_mpa=900.0,
                                   max_sum_stress_mpa=900.0, max_bending_stress_mpa=800.0)
    monkeypatch.setattr(audit_mod, "audit_composition", stub2)
    b2 = evaluate(comp, _req(stress_gate="bending"), tier="fast")
    assert [d.metric for d in _fails(b2, "G3")] == ["max_bending_stress_mpa"]


# --------------------------------------------------------------------------------------
# Stroke-matched scorer (2026-11-10): membrane-stiffening double-sided guide must FAIL, not pass
# --------------------------------------------------------------------------------------
def _double_sided_guide():
    """Over-constrained guide from the S1 pilot run: four fixed_guided_blades (L=25, t=0.4), two per side,
    all grounded at the far end, holding one stage from BOTH sides (membrane stiffening)."""
    from flexure_designer_gen3.builder.composition import Anchor, Composition, EnvelopeRect, ModuleInstance
    L, H = 25.0, 30.0
    ox, oy = L + 5.0, H / 2 + 5.0

    def blade(i, x, y, rot):
        return ModuleInstance(instance_id=i, module_id="fixed_guided_blade", x_mm=x, y_mm=y, rotation_deg=rot,
                              parameters={"length_mm": L, "thickness_mm": 0.4,
                                          "out_of_plane_thickness_mm": 6.0, "n_seg": 8})
    mods = [ModuleInstance(instance_id="stage", module_id="rigid_island", x_mm=ox, y_mm=oy,
                           parameters={"width_mm": 10.0, "height_mm": H})]
    anchors = [Anchor(id="drive", role="input", x_mm=ox, y_mm=oy + H / 2, force_n=1.0, force_axis="y",
                      max_stroke_mm=1.0),
               Anchor(id="out", role="output", x_mm=ox, y_mm=oy + H / 2, motion_axis="y")]
    for k, (sx, rot) in enumerate([(-1, 0), (1, 180)]):
        for j, sy in enumerate([-1, 1]):
            mods.append(blade(f"b{k}{j}", ox + sx * L, oy + sy * H / 2, rot))
            anchors.append(Anchor(id=f"m{k}{j}", role="mount", x_mm=ox + sx * L, y_mm=oy + sy * H / 2))
    return Composition(envelope=EnvelopeRect(width_mm=2 * L + 10, height_mm=H + 10),
                       anchors=tuple(anchors), modules=tuple(mods))


def _s1_req(**kw):
    return _req(spec_id="S1x", axis="y", stroke_mm=1.0, stress_gate="combined", **kw)


@pytest.mark.slow
def test_double_sided_guide_fails_s1_g3_at_matched_stroke():
    sc = evaluate(_double_sided_guide(), _s1_req(), tier="full")
    assert sc.verdict == "fail"
    g3 = _fails(sc, "G3")
    assert [d.metric for d in g3] == ["max_sum_stress_mpa"]
    assert g3[0].limit == pytest.approx(750.0)
    gi = sc.gate_inputs
    assert gi["G3.achieved_input_stroke_mm"].value == pytest.approx(1.0, rel=0.01)
    assert gi["G3.max_bending_mpa"].value == pytest.approx(987.0, rel=0.05)
    assert gi["G3.max_axial_mpa"].value == pytest.approx(312.0, rel=0.10)
    assert gi["G3.max_sum_mpa"].value >= gi["G3.max_combined_mpa"].value
    assert gi["G3.force_ratio_to_linear"].value > 3.0   # stiffening: ~4.9x the linear force


def test_double_sided_guide_fast_tier_fails_g3_not_passes():
    sc = evaluate(_double_sided_guide(), _s1_req(), tier="fast")
    assert [d.metric for d in _fails(sc, "G3")] == ["max_sum_stress_mpa"]
    assert not any(d.metric == "stress_not_measured_at_stroke" for d in sc.diagnostics)


def test_stroke_shortfall_fails_closed_without_reporting_a_stress_pass(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def short(comp, **kw):   # stress looks fine, but the audit says the stage only moved half the stroke
        return dataclasses.replace(real(comp, **kw), max_sum_stress_mpa=1.0, max_combined_stress_mpa=1.0,
                                   max_bending_stress_mpa=1.0, coupled_actual_input_stroke_mm=0.05,
                                   coupled_input_stroke_ok=False)
    monkeypatch.setattr(audit_mod, "audit_composition", short)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")   # required stroke 0.1 mm
    d = [x for x in _fails(sc, "G3")]
    assert [x.metric for x in d] == ["stress_not_measured_at_stroke"]
    assert d[0].value == pytest.approx(0.05) and d[0].limit == pytest.approx(0.1)
    assert "membrane" in d[0].hint
    assert "G3.gated_stress_mpa" not in sc.gate_inputs      # no stress verdict was produced
    assert sc.verdict == "unjudgeable"                      # fast tier never carries pass/fail; never a pass


@pytest.mark.parametrize("ok,achieved", [(None, 0.1), (True, None), (True, 0.0985)])
def test_stroke_fields_missing_or_short_fail_closed(monkeypatch, ok, achieved):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def stub(comp, **kw):
        return dataclasses.replace(real(comp, **kw), coupled_input_stroke_ok=ok,
                                   coupled_actual_input_stroke_mm=achieved)
    monkeypatch.setattr(audit_mod, "audit_composition", stub)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert [x.metric for x in _fails(sc, "G3")] == ["stress_not_measured_at_stroke"]


# --------------------------------------------------------------------------------------
# force_ratio_to_linear_max: linearity limit (G2)
# --------------------------------------------------------------------------------------
def _stub_fratio(monkeypatch, value):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def stub(comp, **kw):
        return dataclasses.replace(real(comp, **kw), coupled_force_ratio_to_linear=value)
    monkeypatch.setattr(audit_mod, "audit_composition", stub)


def test_force_ratio_within_limit_has_no_failure(monkeypatch):
    _stub_fratio(monkeypatch, 1.1)
    sc = evaluate(get_example("parallel_guide"), _req(force_ratio_to_linear_max=1.25), tier="fast")
    assert not [d for d in _fails(sc) if d.metric == "force_ratio_to_linear"]
    assert sc.gate_inputs["G3.force_ratio_to_linear"].value == pytest.approx(1.1)


def test_force_ratio_above_limit_fails_g2_with_hint_in_both_tiers(monkeypatch):
    _stub_fratio(monkeypatch, 6.0)
    for tier in ("fast", "full"):
        sc = evaluate(get_example("parallel_guide"), _req(force_ratio_to_linear_max=1.25), tier=tier)
        d = [x for x in _fails(sc, "G2") if x.metric == "force_ratio_to_linear"]
        assert len(d) == 1, tier
        assert d[0].value == pytest.approx(6.0) and d[0].limit == pytest.approx(1.25)
        assert d[0].margin_frac == pytest.approx((1.25 - 6.0) / 1.25)
        assert "over-constrained" in d[0].hint and "folded" in d[0].hint
        assert sc.verdict != "pass"


def test_force_ratio_declared_but_missing_is_error_never_pass(monkeypatch):
    _stub_fratio(monkeypatch, None)
    sc = evaluate(get_example("parallel_guide"), _req(force_ratio_to_linear_max=1.25), tier="full")
    assert sc.verdict == "error"
    assert any("force_ratio_to_linear" in n for n in sc.notes)
    # undeclared + missing stays harmless
    sc2 = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert not any("force_ratio_to_linear" in n for n in sc2.notes if n.startswith("error"))


# --------------------------------------------------------------------------------------
# stage_min_platform_mm: the output rigid body must be big enough to carry a payload (G2)
# --------------------------------------------------------------------------------------
def test_platform_big_enough_has_no_failure_and_reports_size():
    # example parallel_guide: stage is a 20 x 10 mm rigid_island holding the output anchor
    sc = evaluate(get_example("parallel_guide"), _req(stage_min_platform_mm=(15.0, 8.0)), tier="fast")
    assert not [d for d in _fails(sc) if d.metric == "stage_min_platform"]
    assert sc.gate_inputs["G2.stage_platform_w_mm"].value == pytest.approx(20.0)
    assert sc.gate_inputs["G2.stage_platform_h_mm"].value == pytest.approx(10.0)
    assert not sc.not_checked


@pytest.mark.parametrize("need,metric_val,lim", [((26.0, 3.0), 20.0, 26.0), ((15.0, 26.0), 10.0, 26.0),
                                                 ((26.0, 26.0), 10.0, 26.0)])
def test_platform_too_small_fails_g2_with_worst_axis(need, metric_val, lim):
    sc = evaluate(get_example("parallel_guide"), _req(stage_min_platform_mm=need), tier="fast")
    d = [x for x in _fails(sc, "G2") if x.metric == "stage_min_platform"]
    assert len(d) == 1
    assert d[0].value == pytest.approx(metric_val) and d[0].limit == pytest.approx(lim)
    assert d[0].margin_frac < 0
    assert "platform" in d[0].hint


def test_platform_rotated_island_swaps_axes():
    comp = get_example("parallel_guide")
    st = next(m for m in comp.modules if m.module_id == "rigid_island")
    rot = dataclasses.replace(st, rotation_deg=90.0)
    comp = dataclasses.replace(comp, modules=tuple(rot if m is st else m for m in comp.modules))
    # rotated 90 deg about its centre; the output anchor is now off the 4 x 20 body unless it still falls in
    # it, so move the anchor onto the stage centre to isolate the axis swap
    out = next(a for a in comp.anchors if a.role == "output")
    comp = dataclasses.replace(comp, anchors=tuple(
        dataclasses.replace(a, x_mm=st.x_mm, y_mm=st.y_mm) if a is out else a for a in comp.anchors))
    sc = evaluate(comp, _req(stage_min_platform_mm=(8.0, 15.0)), tier="fast")
    assert not [d for d in _fails(sc) if d.metric == "stage_min_platform"]
    assert sc.gate_inputs["G2.stage_platform_w_mm"].value == pytest.approx(10.0)
    assert sc.gate_inputs["G2.stage_platform_h_mm"].value == pytest.approx(20.0)


def test_platform_not_checked_when_output_body_undeterminable():
    # single_blade_cantilever has no rigid island / link holding the output anchor
    sc = evaluate(get_example("single_blade_cantilever"), _req(stage_min_platform_mm=(5.0, 5.0)), tier="fast")
    assert any("stage_min_platform_mm" in n for n in sc.not_checked)
    assert not [d for d in _fails(sc) if d.metric == "stage_min_platform"]
    assert "G2.stage_platform_w_mm" not in sc.gate_inputs


def test_platform_not_checked_never_reaches_pass():
    from flexure_designer_gen3.builder.design_bench.scorecard import DesignScorecard
    sc = DesignScorecard("T", "full", "pass", {}, (), {}, ("G2:stage_min_platform_mm declared ...",), ())
    assert sc.verdict == "unjudgeable"


def test_platform_absent_field_is_unchanged():
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert not any("platform" in n for n in sc.not_checked)
    assert not any(k.startswith("G2.stage_platform") for k in sc.gate_inputs)
    assert not [d for d in sc.diagnostics if d.metric == "stage_min_platform"]


# --------------------------------------------------------------------------------------
# finite-stroke parasitic (pilot run 5, 2026-11-10): arc error from the stroke-matched nonlinear solve
# --------------------------------------------------------------------------------------
def _fsp_req(**kw):
    kw.setdefault("parasitic_max", 1e-4)
    return _req(spec_id="FSP", axis="y", stroke_mm=1.0, stress_gate="combined", **kw)


def _compound(outer, inner):
    from flexure_designer_gen3.builder.compound import build_compound
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import place
    return place(build_compound({"outer_blade_len_mm": outer, "inner_blade_len_mm": inner, "outer_blade_t_mm": 0.35,
                           "inner_blade_t_mm": 0.35, "outer_span_mm": 30.0, "inner_span_mm": 22.0},
                          "y", (26.0, 26.0)))


def test_plain_parallelogram_guide_fails_finite_stroke_parasitic():
    # hand estimate 0.6 * 1^2 / 35 = 1.7e-2; nonlinear beam solve measured 1.69e-2
    from flexure_designer_gen3.builder import recipes
    from flexure_designer_gen3.builder.design_bench.pilot_baselines import place
    comp = place(recipes.build_guide({"blade_len_mm": 35, "blade_t_mm": 0.4, "span_mm": 20}, "y"))
    sc = evaluate(comp, _fsp_req(), tier="fast")
    d = [x for x in _fails(sc, "G2") if x.metric == "finite_stroke_parasitic"]
    assert len(d) == 1 and d[0].limit == pytest.approx(1e-4)
    assert d[0].value == pytest.approx(1.7e-2, rel=0.15) and d[0].margin_frac < -100
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value == pytest.approx(d[0].value)
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].fidelity.startswith("beam-coupled-CR")
    assert "fold" in d[0].hint


def test_unfolded_two_stage_series_guide_fails_finite_stroke_parasitic():
    # pilot run 5's S1 'winner': two parallelograms in series pointing the same way (shortenings add);
    # hand estimate 1.9e-2, measured 2.3e-2
    import importlib.util
    from pathlib import Path
    p = (Path(__file__).resolve().parents[3] / "docs/experiments/artifacts/2026-11-10-design-agent-v0"
         / "pilot_runs/run5_S1/submitted_design.py")
    spec = importlib.util.spec_from_file_location("run5_s1_design", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sc = evaluate(mod.build(), _fsp_req(), tier="fast")
    v = sc.gate_inputs["G2.finite_stroke_parasitic"].value
    assert 1e-2 < v < 4e-2
    assert [x.metric for x in _fails(sc, "G2")] == ["finite_stroke_parasitic"]


def test_folded_equal_length_compound_passes_finite_stroke_parasitic():
    sc = evaluate(_compound(16.0, 16.0), _fsp_req(), tier="fast")
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value < 1e-4      # measured 1.3e-5
    assert not [x for x in _fails(sc) if x.metric == "finite_stroke_parasitic"]


def test_folded_unequal_length_compound_does_not_cancel():
    # same folded topology, 28 / 16 mm blades (the S1 reference tune): the shortenings do not cancel
    sc = evaluate(_compound(28.0, 16.0), _fsp_req(), tier="fast")
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value == pytest.approx(1.6e-2, rel=0.15)
    assert [x.metric for x in _fails(sc, "G2")] == ["finite_stroke_parasitic"]


def test_finite_stroke_parasitic_missing_output_displacement_is_error_not_pass(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def stub(comp, **kw):
        return dataclasses.replace(real(comp, **kw), coupled_output_displacement_mm=None)
    monkeypatch.setattr(audit_mod, "audit_composition", stub)
    sc = evaluate(get_example("parallel_guide"), _fsp_req(), tier="fast")
    assert sc.verdict == "error"
    assert any("finite_stroke_parasitic" in e for e in sc.not_checked)
    assert not sc.gate_inputs["G2.finite_stroke_parasitic"].finite


def test_finite_stroke_parasitic_not_checked_when_stroke_not_reached(monkeypatch):
    import flexure_designer_gen3.builder.audit as audit_mod
    real = audit_mod.audit_composition

    def short(comp, **kw):
        return dataclasses.replace(real(comp, **kw), coupled_actual_input_stroke_mm=0.5,
                                   coupled_input_stroke_ok=False)
    monkeypatch.setattr(audit_mod, "audit_composition", short)
    sc = evaluate(get_example("parallel_guide"), _fsp_req(), tier="full")
    assert "G2.finite_stroke_parasitic" not in sc.gate_inputs
    assert any("finite_stroke_parasitic" in e for e in sc.not_checked)
    assert sc.verdict != "pass"


def test_finite_stroke_parasitic_absent_without_declared_limit_is_reported_not_gated():
    sc = evaluate(_compound(28.0, 16.0), _fsp_req(parasitic_max=None), tier="fast")
    assert sc.gate_inputs["G2.finite_stroke_parasitic"].value > 1e-3
    assert not [x for x in _fails(sc) if x.metric == "finite_stroke_parasitic"]


def test_graded_parasitic_is_the_larger_of_realized_and_finite_stroke():
    from flexure_designer_gen3.builder.design_bench.evaluate import _Acc, _graded
    from flexure_designer_gen3.builder.design_bench.scorecard import Num
    for realized, finite, expect in ((2e-5, 1.5e-2, 1.5e-2), (3e-5, 1e-5, 3e-5)):
        acc = _Acc()
        acc.gate_inputs["G2.realized_parasitic_ratio"] = Num(realized, "ratio", "realized-T6-graded(across=16)")
        acc.gate_inputs["G2.finite_stroke_parasitic"] = Num(finite, "ratio", "beam-coupled-CR(n_seg=8)")
        _graded(acc, None, _fsp_req())
        assert acc.graded["parasitic"].value == pytest.approx(expect)
        assert any(n.startswith("graded parasitic = ") for n in acc.notes)


# --------------------------------------------------------------------------------------
# Fast tier, reducers only: one realized solve at 8 across (2026-11-11)
# --------------------------------------------------------------------------------------
def _count_realized_calls(monkeypatch, ratio=-10.18):
    from flexure_designer_gen3.builder import realized_fea as rf
    calls = []
    base = dict(process="wire_edm", ok=False, reason="not_articulating",
                realized_signed_ratio_input_over_output=abs(ratio), realized_parasitic_ratio=5.0,
                dof_ok=False, realized_ratio_in_over_out_signed=ratio)

    def fake(comp, process, **kw):
        calls.append(kw)
        return rf.RealizedVerdict(process=process, **{k: v for k, v in base.items() if k != "process"})
    monkeypatch.setattr(rf, "verify_realized", fake)
    return calls


def test_fast_tier_reducer_reports_one_realized_solve_at_8_across(monkeypatch):
    calls = _count_realized_calls(monkeypatch, ratio=-10.18)
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)), tier="fast")
    assert len(calls) == 1 and calls[0]["flexure_mesh"].elements_across == 8       # ONE solve, coarse level
    n = sc.gate_inputs["G2.realized_ratio_in_over_out"]
    assert n.value == pytest.approx(-10.18) and n.fidelity == "realized-T6-graded(across=8)"
    assert "G2.realized_ratio_in_over_out_n16" not in sc.gate_inputs               # no convergence check here
    assert sc.verdict == "unjudgeable" and not _fails(sc, "G2")                     # reported, never a verdict
    d = [x for x in sc.diagnostics if x.metric == "realized_ratio_fast_single_mesh"]
    assert len(d) == 1 and d[0].margin_frac == 0.0 and "inside the required band" in d[0].hint
    assert any("ONE realized solve" in n for n in sc.notes)


def test_fast_tier_reducer_flags_out_of_band_and_wrong_sign_without_failing(monkeypatch):
    _count_realized_calls(monkeypatch, ratio=-10.18)
    sc = evaluate(_lever(), _lever_req(10.0, (9.0, 11.0)), tier="fast")
    d = next(x for x in sc.diagnostics if x.metric == "realized_ratio_fast_single_mesh")
    assert "OUTSIDE" in d.hint and "WRONG SIGN" in d.hint
    assert sc.verdict == "unjudgeable" and not _fails(sc, "G2")


def test_fast_tier_reducer_solver_failure_is_a_note_not_an_error(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf

    def boom(*a, **k):
        raise RuntimeError("gmsh exploded")
    monkeypatch.setattr(rf, "verify_realized", boom)
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)), tier="fast")
    assert sc.verdict == "unjudgeable" and "G2.realized_ratio_in_over_out" not in sc.gate_inputs
    assert any("realized ratio not available" in n for n in sc.notes)


def test_fast_tier_guide_runs_no_realized_solve(monkeypatch):
    calls = _count_realized_calls(monkeypatch)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert calls == [] and "G2.realized_ratio_in_over_out" not in sc.gate_inputs
    assert sc.verdict == "unjudgeable"


@pytest.mark.slow
def test_fast_tier_compact_reducer_realized_ratio_is_about_221_not_the_beam_100():
    from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS, build_compact_reducer
    import time
    t = time.perf_counter()
    sc = evaluate(build_compact_reducer(DEFAULT_PARAMS),
                  _req(kinematic_class="reducer", axis="y", stroke_mm=0.05, ratio_in_over_out=100.0), tier="fast")
    assert time.perf_counter() - t < 30.0
    assert sc.gate_inputs["G2.realized_ratio_in_over_out"].value == pytest.approx(211.7, rel=0.05)   # n=8 value; was 225.4 before the 2026-11-11 ground-clamp fix
    assert sc.gate_inputs["G2.audit_signed_ratio"].value == pytest.approx(100.5, rel=0.02)
    assert sc.verdict == "unjudgeable"


# --------------------------------------------------------------------------------------
# Stress trust factor (design-bench amendment 15, 2026-11-11): gate on beam stress * max(1, r/1.10)^(2/3)
# --------------------------------------------------------------------------------------
def test_stress_trust_factor_deadband_and_exponent():
    from flexure_designer_gen3.builder.design_bench.evaluate import stress_trust_factor
    assert stress_trust_factor(0.925) == 1.0 and stress_trust_factor(1.07) == 1.0 and stress_trust_factor(1.10) == 1.0
    assert stress_trust_factor(2.2) == pytest.approx(2.0 ** (2.0 / 3.0))


def _trust_acc(r, raw=400.0, limit=750.0):
    from flexure_designer_gen3.builder.design_bench.evaluate import Num, _Acc
    acc = _Acc()
    acc.gate_inputs["G3.gated_stress_mpa"] = Num(raw, "MPa", "beam-coupled-CR(n_seg=8)")
    acc.gate_inputs["G3.stress_limit_mpa"] = Num(limit, "MPa", "closed-form")
    if r is not None:
        acc.gate_inputs["G2.k_realized_over_beam"] = Num(r, "ratio", "realized-T6-graded(across=16)")
    return acc


def test_trust_factor_reports_inputs_and_grades_on_the_corrected_stress():
    from flexure_designer_gen3.builder.design_bench.evaluate import _apply_stress_trust, _graded
    acc = _trust_acc(2.2)                                    # f = 1.587, 400 -> 634.9 MPa, still under 750
    _apply_stress_trust(acc, _req())
    gi = acc.gate_inputs
    assert gi["G3.beam_gated_stress_raw_mpa"].value == 400.0
    assert gi["G3.stress_trust_factor"].value == pytest.approx(2.0 ** (2 / 3))
    assert gi["G3.corrected_stress_mpa"].value == pytest.approx(400.0 * 2.0 ** (2 / 3))
    assert not acc.fails
    acc.gate_inputs["G3.max_combined_mpa"] = gi["G3.gated_stress_mpa"]
    _graded(acc, None, _req())
    assert acc.graded["stress_margin"].value == pytest.approx((750.0 - 400.0 * 2.0 ** (2 / 3)) / 750.0)


def test_trust_factor_fails_a_beam_pass_when_the_corrected_stress_exceeds_the_limit():
    from flexure_designer_gen3.builder.design_bench.evaluate import _apply_stress_trust
    acc = _trust_acc(2.2, raw=500.0)                         # 500 * 1.587 = 793.7 > 750
    _apply_stress_trust(acc, _req())
    assert acc.fails == ["G3"]
    d = acc.diags[0]
    assert d.metric == "stress_plate_corrected" and d.margin_frac < 0 and d.value == pytest.approx(793.7, abs=0.2)


def test_trust_factor_inside_the_deadband_changes_nothing():
    from flexure_designer_gen3.builder.design_bench.evaluate import _apply_stress_trust
    acc = _trust_acc(0.925, raw=740.0)
    _apply_stress_trust(acc, _req())
    assert not acc.fails and acc.gate_inputs["G3.corrected_stress_mpa"].value == 740.0


def test_trust_factor_without_a_stiffness_ratio_is_listed_not_checked():
    from flexure_designer_gen3.builder.design_bench.evaluate import _apply_stress_trust
    acc = _trust_acc(None)
    _apply_stress_trust(acc, _req())
    assert not acc.fails and "G3.corrected_stress_mpa" not in acc.gate_inputs
    assert any(n.startswith("G3:stress trust factor not applied") for n in acc.not_checked)


def test_fast_tier_reducer_applies_the_trust_factor_from_its_single_realized_solve(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf
    from flexure_designer_gen3.builder import stiffness_map as sm

    def fake(comp, process, **kw):
        return rf.RealizedVerdict(process=process, ok=False, reason="not_articulating",
                                  realized_signed_ratio_input_over_output=10.0, realized_ratio_in_over_out_signed=-10.0,
                                  realized_parasitic_ratio=5.0, dof_ok=False,
                                  realized_readout_detail={"input_stiffness_n_per_mm": 6.0})
    monkeypatch.setattr(rf, "verify_realized", fake)
    monkeypatch.setattr(sm, "stiffness_map", lambda *a, **k: type("S", (), {"k": {"y": 2.0}})())
    sc = evaluate(_lever(), _lever_req(-10.0, (-11.0, -9.0)), tier="fast")
    assert sc.gate_inputs["G2.k_realized_over_beam"].value == pytest.approx(3.0)
    assert sc.gate_inputs["G2.k_realized_over_beam"].fidelity == "realized-T6-graded(across=8)"
    raw = sc.gate_inputs["G3.beam_gated_stress_raw_mpa"].value
    assert sc.gate_inputs["G3.corrected_stress_mpa"].value == pytest.approx(
        raw * (3.0 / 1.10) ** (2 / 3))


def test_fast_tier_guide_notes_that_the_trust_factor_is_not_applied(monkeypatch):
    _count_realized_calls(monkeypatch)
    sc = evaluate(get_example("parallel_guide"), _req(), tier="fast")
    assert "G3.stress_trust_factor" not in sc.gate_inputs
    assert any("stress trust factor not applied" in n for n in sc.notes)


# --------------------------------------------------------------------------------------
# Reducer payload resonance with the input held (amendment 16)
# --------------------------------------------------------------------------------------
def _payload_req(min_f1, payload=0.32):
    return dataclasses.replace(_lever_req(-10.0, (-11.0, -9.0)), min_f1_hz=min_f1, payload_kg=payload)


def test_reducer_payload_gate_reports_input_held_stiffness_and_gates_on_floor():
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    comp = _lever()
    req = _payload_req(None)
    k = ev._output_stiffness_input_held(comp, req)
    assert k is not None and math.isfinite(k) and k > 0.0
    f_expected = math.sqrt(k * 1000.0 / 0.32) / (2 * math.pi)
    # floor just below passes, just above fails with a G5 diagnostic that names the stiffness
    for floor, fails in ((f_expected * 0.9, False), (f_expected * 1.1, True)):
        acc = ev._Acc()
        ev._g5_reducer_payload(acc, comp, _payload_req(floor))
        assert acc.gate_inputs["G5.payload_f1_hz"].value == pytest.approx(f_expected)
        assert acc.gate_inputs["G5.output_stiffness_input_held_n_per_mm"].value == pytest.approx(k)
        assert acc.gate_inputs["G5.payload_sag_um"].value == pytest.approx(0.32 * 9.80665 / k * 1000.0)
        assert (len(_fails(ev.DesignScorecard("T", "fast", "fail", acc.gate_inputs, tuple(acc.diags), {}, (), ()), "G5")) == 1) == fails


def test_reducer_payload_is_reported_but_not_gated_without_a_floor_and_skipped_without_payload():
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    acc = ev._Acc()
    ev._g5_reducer_payload(acc, _lever(), _payload_req(None))
    assert "G5.payload_f1_hz" in acc.gate_inputs and not acc.fails
    acc2 = ev._Acc()
    ev._g5_reducer_payload(acc2, _lever(), _payload_req(None, payload=None))
    assert not acc2.gate_inputs


def test_guide_resonance_gate_is_unchanged_by_the_reducer_payload_gate(monkeypatch):
    """Guides keep the first-mode (input free) resonance gate; the input-held solve runs for reducers only."""
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    import flexure_designer_gen3.builder.dynamics_fatigue as df
    monkeypatch.setattr(df, "resonance_hz", lambda comp, **kw: 10.0)
    monkeypatch.setattr(ev, "_stiffness", lambda *a, **k: None)
    acc = ev._Acc()
    ev._g5(acc, get_example("parallel_guide"), _req(min_f1_hz=100.0))
    assert acc.gate_inputs["G5.f1_hz"].value == 10.0 and "G5.payload_f1_hz" not in acc.gate_inputs
    assert "G5" in acc.fails


def test_fast_tier_reducer_carries_the_payload_check(monkeypatch):
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    import flexure_designer_gen3.builder.realized_fea as rf
    monkeypatch.setattr(ev, "_g2_reducer_fast", lambda *a, **k: None)
    sc = evaluate(_lever(), _payload_req(1.0e6), tier="fast")
    assert "G5.payload_f1_hz" in sc.gate_inputs
    assert any(d.gate == "G5" and d.metric == "payload_f1_hz" for d in sc.diagnostics)


@pytest.mark.slow
def test_frame_held_ratio_is_informational_and_changes_no_gate(monkeypatch):
    """``G2.realized_ratio_frame_held`` (verify_realized(ground="frame_held")) is emitted for a spec that scores a
    realized ratio, and nothing else in the scorecard depends on it."""
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    req = _lever_req(-10.0, (-11.0, -9.0))
    with_key = evaluate(_lever(), req)
    key = "G2.realized_ratio_frame_held"
    assert key in with_key.gate_inputs, with_key.notes
    n = with_key.gate_inputs[key]
    assert n.finite and n.fidelity == "realized-T6-graded(across=16)"
    assert n.value == pytest.approx(with_key.gate_inputs["G2.realized_ratio_in_over_out"].value, rel=0.10)
    monkeypatch.setattr(ev, "_frame_held_info", lambda acc, comp_r, req: None)
    without = evaluate(_lever(), req)
    assert key not in without.gate_inputs
    assert with_key.verdict == without.verdict
    assert [d.to_dict() for d in with_key.diagnostics] == [d.to_dict() for d in without.diagnostics]
    assert with_key.graded == without.graded and with_key.not_checked == without.not_checked
    strip = lambda sc: {k: v for k, v in sc.gate_inputs.items() if k != key}
    assert strip(with_key) == strip(without)
