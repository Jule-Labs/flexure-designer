import sys
from types import SimpleNamespace

import pytest

from flexure_designer_gen3.builder import reducer_verify
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec


@pytest.mark.parametrize(
    ("verdict", "status"),
    [
        ("pass", "verified"),
        ("fail", "failed"),
        ("error", "inconclusive"),
        ("unjudgeable", "inconclusive"),
    ],
)
def test_verify_maps_full_scorecard_and_keeps_it(monkeypatch, verdict, status):
    card = {"tier": "full", "verdict": verdict, "spec_id": "S6_reducer_100x_edm"}
    calls = []

    def evaluate(comp, req, *, tier, timeout_s):
        calls.append((comp, req, tier, timeout_s))
        return SimpleNamespace(to_dict=lambda: card)

    monkeypatch.setattr(reducer_verify, "bounded_evaluate", evaluate)
    result = reducer_verify.verify(8.0)

    assert result["status"] == status
    assert result["scorecard"] == card
    assert result["requirements"]["spec_id"] == "S6_reducer_100x_edm"
    assert len(calls) == 1
    assert calls[0][1].spec_id == "S6_reducer_100x_edm"
    assert calls[0][2:] == ("full", 300)


def test_verify_passes_requested_depth_to_fixed_reference(monkeypatch):
    depths = []
    monkeypatch.setattr(
        reducer_verify,
        "s6_reference_two_lever_guided",
        lambda depth_mm: depths.append(depth_mm) or object(),
    )
    monkeypatch.setattr(
        reducer_verify,
        "bounded_evaluate",
        lambda comp, req, *, tier, timeout_s: SimpleNamespace(
            to_dict=lambda: {"tier": "full", "verdict": "pass", "spec_id": "S6_reducer_100x_edm"}
        ),
    )

    result = reducer_verify.verify(6.5)

    assert depths == [6.5]
    assert result["depth_mm"] == 6.5
    assert result["reference"] == reducer_verify.S6_REFERENCE_NAME
    assert load_pilot_spec("S6_reducer_100x_edm").spec_id == result["requirements"]["spec_id"]


@pytest.mark.parametrize("depth", [0, -1, 2.99, 20.01, float("nan"), float("inf")])
def test_verify_rejects_invalid_depth_before_solving(monkeypatch, depth):
    def unexpected(*args, **kwargs):
        pytest.fail("invalid depth reached model construction or solve")

    monkeypatch.setattr(reducer_verify, "s6_reference_two_lever_guided", unexpected)
    monkeypatch.setattr(reducer_verify, "bounded_evaluate", unexpected)

    with pytest.raises(ValueError):
        reducer_verify.verify(depth)


@pytest.mark.parametrize("tier,spec", [("fast", reducer_verify.SPEC), ("full", "other")])
def test_unrelated_pass_is_inconclusive(monkeypatch, tier, spec):
    card = {"tier": tier, "spec_id": spec, "verdict": "pass"}
    monkeypatch.setattr(
        reducer_verify, "bounded_evaluate", lambda *a, **k: SimpleNamespace(to_dict=lambda: card)
    )
    assert reducer_verify.verify(8)["status"] == "inconclusive"


@pytest.mark.parametrize(
    "mesh_metrics",
    [
        ["realized_not_mesh_converged"],
        ["realized_parasitic_not_mesh_converged"],
        ["realized_not_mesh_converged", "realized_parasitic_not_mesh_converged"],
    ],
)
@pytest.mark.parametrize("independent_failure", [False, True])
def test_full_fail_with_mesh_diagnostics_maps_status_and_preserves_scorecard(
    monkeypatch, mesh_metrics, independent_failure
):
    diagnostics = [{"metric": metric, "margin_frac": -1.0} for metric in mesh_metrics]
    diagnostics.append({"metric": "stress", "margin_frac": -0.1 if independent_failure else 0.2})
    card = {
        "tier": "full",
        "spec_id": reducer_verify.SPEC,
        "verdict": "fail",
        "diagnostics": diagnostics,
    }
    monkeypatch.setattr(
        reducer_verify, "bounded_evaluate", lambda *a, **k: SimpleNamespace(to_dict=lambda: card)
    )

    result = reducer_verify.verify(8)

    assert result["status"] == ("failed" if independent_failure else "inconclusive")
    assert result["scorecard"]["verdict"] == "fail"
    assert result["scorecard"]["diagnostics"] == diagnostics


def test_output_guard_before_solving(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    output.write_text("keep")
    monkeypatch.setattr(sys, "argv", ["verify", str(output), "--depth-mm", "8"])
    monkeypatch.setattr(reducer_verify, "verify", lambda _: pytest.fail("unexpected solve"))
    with pytest.raises(SystemExit) as exc:
        reducer_verify.main()
    assert exc.value.code == 2
    assert output.read_text() == "keep"
