"""Focused S6 reducer checks for independent mesh-sensitive gates."""

import pytest

from flexure_designer_gen3.builder import realized_fea
from flexure_designer_gen3.builder.design_bench.evaluate import (
    _Acc,
    _apply_stress_trust,
    _g2_g4_realized,
    _g2_reducer_fast,
)
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec
from flexure_designer_gen3.builder.reducer_status import simulation_status


@pytest.mark.parametrize(
    ("ratios", "parasitics", "expected"),
    [
        ((129.7, 129.9), (0.001, 0.001), {"realized_not_mesh_converged"}),
        (
            (221.0, 221.1),
            (0.0099, 0.0102),
            {"realized_ratio_in_over_out", "realized_parasitic_not_mesh_converged"},
        ),
        (
            (-100.0, -100.1),
            (0.0099, 0.0102),
            {"realized_ratio_in_over_out", "realized_parasitic_not_mesh_converged"},
        ),
        (
            (130.169, 129.981),
            (0.050, 0.0501),
            {"realized_not_mesh_converged", "realized_parasitic_ratio"},
        ),
    ],
)
def test_s6_records_independent_ratio_and_parasitic_mesh_outcomes(
    monkeypatch, ratios, parasitics, expected
):
    calls = []

    def verify_realized(comp, process, *, flexure_mesh, **kwargs):
        across = flexure_mesh.elements_across
        calls.append(across)
        index = 0 if across == 8 else 1
        ratio = ratios[index]
        return realized_fea.RealizedVerdict(
            process=process,
            ok=False,
            reason="not_articulating",
            realized_signed_ratio_input_over_output=abs(ratio),
            realized_ratio_in_over_out_signed=ratio,
            realized_parasitic_ratio=parasitics[index],
            dof_ok=False,
            n_soft_modes=1,
            realized_readout_method="rigid_fit_host_body",
        )

    monkeypatch.setattr(realized_fea, "verify_realized", verify_realized)
    acc = _Acc()
    _g2_g4_realized(acc, object(), load_pilot_spec("S6_reducer_100x_edm"))

    failed_metrics = {d.metric for d in acc.diags if d.margin_frac < 0}
    assert calls == [8, 16]
    assert expected == failed_metrics


@pytest.mark.parametrize("flagged_mesh", [8, 16, "both"])
@pytest.mark.parametrize("independent_stress_miss", [False, True])
def test_s6_untrusted_readout_is_inconclusive_unless_stress_also_fails(
    monkeypatch, flagged_mesh, independent_stress_miss
):
    calls = []

    def verify_realized(comp, process, *, flexure_mesh, **kwargs):
        across = flexure_mesh.elements_across
        calls.append(across)
        return realized_fea.RealizedVerdict(
            process=process,
            ok=False,
            reason="not_articulating",
            realized_signed_ratio_input_over_output=99.4,
            realized_ratio_in_over_out_signed=99.4,
            realized_parasitic_ratio=0.05,
            realized_readout_detail={"input_stiffness_n_per_mm": 600.0},
            dof_ok=False,
            n_soft_modes=1,
            realized_readout_method="rigid_fit_host_body",
            realized_readout_flags=("host_body_not_rigid",)
            if flagged_mesh in (across, "both")
            else (),
        )

    monkeypatch.setattr(realized_fea, "verify_realized", verify_realized)
    req = load_pilot_spec("S6_reducer_100x_edm")
    acc = _Acc()
    _g2_g4_realized(acc, object(), req)
    assert acc.realized_k is None
    acc.put("G3.gated_stress_mpa", 400.0, "MPa", "beam-coupled-CR(n_seg=8)")
    acc.put("G3.stress_limit_mpa", 750.0, "MPa", "closed-form")
    _apply_stress_trust(acc, req)
    assert any("stress trust factor not applied" in note for note in acc.not_checked)
    assert "G3.corrected_stress_mpa" not in acc.gate_inputs
    assert {d.metric for d in acc.diags if d.margin_frac < 0} == {"realized_readout_untrusted"}
    if independent_stress_miss:
        acc.fail(
            "G3",
            "max_stress",
            75.0,
            50.0,
            -0.5,
            (),
            "beam-linear-isotropic",
            "independent stress limit exceeded",
        )
    card = {
        "tier": "full",
        "spec_id": req.spec_id,
        "verdict": "fail",
        "diagnostics": [d.to_dict() for d in acc.diags],
    }

    assert calls == [8, 16]
    assert "realized_readout_untrusted" in {
        d["metric"] for d in card["diagnostics"] if d["margin_frac"] < 0
    }
    assert simulation_status(card) == ("fail" if independent_stress_miss else "inconclusive")


def test_fast_screen_skips_stiffness_from_unresolved_host(monkeypatch):
    def untrusted(comp, process, **kwargs):
        return realized_fea.RealizedVerdict(
            process=process,
            ok=False,
            reason="not_articulating",
            realized_ratio_in_over_out_signed=99.4,
            realized_readout_detail={"input_stiffness_n_per_mm": 600.0},
            realized_readout_flags=("host_body_unresolved_nearest_nodes_used",),
        )

    monkeypatch.setattr(realized_fea, "verify_realized", untrusted)
    acc = _Acc()
    _g2_reducer_fast(acc, object(), load_pilot_spec("S6_reducer_100x_edm"))
    assert acc.realized_k is None
    assert acc.gate_inputs["G2.realized_ratio_in_over_out"].value == 99.4
