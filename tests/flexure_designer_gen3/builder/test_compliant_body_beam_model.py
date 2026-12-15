"""Compliant-body beam model (FD_BEAM_BODY_MODEL) pins.

The model is OFF by default (unset or empty variable = pre-2026-11-12 behaviour, bit-identical). With "ABC"
(A exact free lengths, B slender bodies as Timoshenko beams, C root compliance 0.35 t) the beam model is pinned
against plate-FEA values hard-coded from the ablation table of the compliant-body study (converged mesh, wire_edm,
k scaled to design depth): S3 ref 9.835 / 2.767 N/mm, CR 100:1 206.544 / 498.206 N/mm, lever 10:1 -10.176,
ctl compound 14.694 N/mm.  Known residual: compact_reducer 100:1 ABC ratio measures +12.8 % off the plate (tolerance 15 %).
The flag-off tests pin the OLD model's known disagreement so a silent default flip is caught.
"""
from __future__ import annotations

import warnings

import pytest

import flexure_designer_gen3.builder  # noqa: F401  (registers modules)
import flexure_designer_gen3.builder.design_bench.pilot_baselines as PB
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.stiffness_map import stiffness_map

ENV = "FD_BEAM_BODY_MODEL"
pytestmark = pytest.mark.filterwarnings("ignore")


def _s3():
    return PB.place(PB.s3_reference_two_lever(), load_pilot_spec("S3_reducer_10x").envelope_wh_mm)


def _cr100():
    R = PB.reducer_candidates()
    return PB.place(R["compact_reducer 100:1 (default, unfolded)"][1]())


def _ctl_compound():
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP, build_compound
    return PB.place(build_compound(CP, "y"))


def _lever10():
    from flexure_designer_gen3.builder.recipes import build_lever
    return build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.8})


def _sig(comp):
    m = lower_composition_to_model(comp).model
    return (len(m.elements), m.nodes, m.elements)


def _k_in(comp):
    inp = next(a for a in comp.anchors if a.role == "input")
    return float(stiffness_map(comp, reference="input", travel_axis=inp.force_axis).k[inp.force_axis])


def _ratio(comp):
    return audit_composition(comp).coupled_signed_ratio


def _rel(a, b):
    return abs(a - b) / abs(b)


@pytest.mark.parametrize("make", [_s3, _cr100, _ctl_compound], ids=["s3", "cr100", "compound"])
def test_unset_and_empty_are_identical(monkeypatch, make):
    comp = make()
    monkeypatch.delenv(ENV, raising=False)
    unset = _sig(comp)
    monkeypatch.setenv(ENV, "")
    empty = _sig(comp)
    assert unset[0] == empty[0]
    assert unset[1] == empty[1]   # node coordinates
    assert unset[2] == empty[2]   # section properties


@pytest.mark.parametrize("make", [_s3, _cr100], ids=["s3", "cr100"])
def test_abc_differs_and_flag_does_not_leak(monkeypatch, make):
    comp = make()
    monkeypatch.delenv(ENV, raising=False)
    off = _sig(comp)
    monkeypatch.setenv(ENV, "ABC")
    abc = _sig(comp)
    assert abc[1] != off[1] or abc[2] != off[2]
    monkeypatch.delenv(ENV, raising=False)
    again = _sig(comp)
    assert again == off
    monkeypatch.setenv(ENV, "")
    assert _sig(comp) == off


def test_abc_s3_reference(monkeypatch):
    monkeypatch.setenv(ENV, "ABC")
    comp = _s3()
    assert _rel(abs(_ratio(comp)), 9.835) < 0.05
    assert _rel(_k_in(comp), 2.767) < 0.05


def test_abc_compact_reducer_100(monkeypatch):
    """Ratio residual of +12.8 % against the plate (206.5) is a known, accepted residual of the ABC model."""
    monkeypatch.setenv(ENV, "ABC")
    comp = _cr100()
    assert _rel(_k_in(comp), 498.2) < 0.05
    assert _rel(abs(_ratio(comp)), 206.5) < 0.15


def test_abc_compound_parallelogram_k(monkeypatch):
    monkeypatch.setenv(ENV, "ABC")
    assert _rel(_k_in(_ctl_compound()), 14.694) < 0.03


def test_abc_lever_10_ratio(monkeypatch):
    monkeypatch.setenv(ENV, "ABC")
    assert _rel(abs(_ratio(_lever10())), 10.176) < 0.03


def test_off_compact_reducer_pins_old_disagreement(monkeypatch):
    """Old model: ratio 100.54 (plate says 206.5), k 54.94 N/mm (plate 498.2). Fails if the default flips."""
    monkeypatch.delenv(ENV, raising=False)
    comp = _cr100()
    assert _rel(abs(_ratio(comp)), 100.54) < 0.02
    assert _rel(_k_in(comp), 54.94) < 0.05


def test_abc_root_skip_on_narrow_beam_body_run10(monkeypatch):
    """Run 10 (S6 opus s1): a 2 mm tab (modelled as a beam by B) receives a 0.968 mm blade (2.07 t < 3 t), so the C
    root extension is skipped there (double count with B's own bending, run-10 diagnostic 2026-11-13). Measured after
    the rule: ratio 82.58 (plate 97.9); before the rule it was 75.5 to 75.8."""
    import importlib.util
    from pathlib import Path
    root = Path(PB.__file__).resolve().parents[4]
    f = root / "docs/experiments/artifacts/2026-11-10-design-agent-v0/pilot_runs/run10_S6_opus_s1/submitted_design.py"
    if not f.exists():
        pytest.skip("run-10 design file not present")
    spec = importlib.util.spec_from_file_location("run10_design", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv(ENV, "ABC")
    r = _ratio(mod.build())
    assert r > 80.0
    assert abs(r / 82.58 - 1.0) < 0.03
