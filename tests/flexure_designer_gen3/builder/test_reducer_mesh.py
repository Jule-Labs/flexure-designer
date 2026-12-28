"""Focused S6 reducer checks for independent mesh-sensitive gates."""


import pytest

from flexure_designer_gen3.builder import realized_fea
from flexure_designer_gen3.builder.design_bench.evaluate import _Acc, _g2_g4_realized
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec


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
