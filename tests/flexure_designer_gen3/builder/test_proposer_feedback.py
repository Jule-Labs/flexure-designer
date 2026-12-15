"""Tests for Lever 1: metric-specific actionable proposer feedback."""
from __future__ import annotations

from flexure_designer_gen3.builder.proposer_feedback import build_metric_feedback
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec


def _spec(**kw):
    base = dict(
        target_ratio=100.0, ratio_rel_tol=0.5, expected_sign=None,
        max_parasitic_frac=0.05, max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
    )
    base.update(kw)
    return ScreenSpec(**base)


def _kill(reasons, ratio=None, parasitic=None, tilt=None):
    return ScreenRecord(
        tree_dict={}, verdict="kill", kill_reasons=list(reasons),
        ratio=ratio, parasitic_frac=parasitic, tilt_rad_per_mm=tilt,
    )


def test_empty_when_no_kills():
    assert build_metric_feedback([], _spec()) == ""


def test_surfaces_parasitic_value_and_limit_and_hint():
    recs = [
        _kill(["parasitic_kill: parasitic_frac=0.0733 max=0.05"],
              ratio=101.3, parasitic=0.0733),
    ]
    fb = build_metric_feedback(recs, _spec())
    # the actual measured value and the limit both appear
    assert "0.073" in fb and "0.05" in fb
    # ratio recognized as on-target (proposer should NOT chase ratio)
    assert "ON TARGET" in fb.upper() or "ON-TARGET" in fb.upper()
    # a parasitic-focused hint appears
    assert "PARASITIC" in fb.upper()
    assert "parallel" in fb.lower() or "clean" in fb.lower()


def test_surfaces_f1_floor_and_stiffness_hint():
    recs = [
        _kill(["first_mode_clamped_below_floor: 234.8 Hz < 300 Hz"], ratio=119.0),
    ]
    fb = build_metric_feedback(recs, _spec(min_first_mode_clamped_hz=300.0))
    assert "234" in fb and "300" in fb
    assert "RESONANCE" in fb.upper() or "STIFFER" in fb.upper() or "F1" in fb.upper()
    assert "thick" in fb.lower() or "stiff" in fb.lower() or "short" in fb.lower()


def test_ranks_closest_first():
    # A near-miss (small parasitic over) should be listed before a far-miss.
    near = _kill(["parasitic_kill: parasitic_frac=0.052 max=0.05"], ratio=100.0, parasitic=0.052)
    far = _kill(["parasitic_kill: parasitic_frac=0.5 max=0.05",
                 "interference_kill: a~b overlap=30.0mm2"], ratio=300.0, parasitic=0.5)
    fb = build_metric_feedback([far, near], _spec())
    assert fb.index("0.052") < fb.index("0.5"), "closest-to-passing must be listed first"


def test_propose_and_screen_invokes_feedback_builder():
    """propose_and_screen calls the provided feedback_builder and passes its
    output into the next round's propose() — proving the Lever-1 hook is wired."""
    from flexure_designer_gen3.builder.proposer import Proposer, propose_and_screen

    seen: list = []
    calls = {"n": 0}

    def spy(records, spec):
        calls["n"] += 1
        return "SENTINEL_METRIC_FEEDBACK"

    # Structurally-invalid proposals → always killed → round 2 always runs.
    bad1 = {"version": 1, "tree": {"type": "leaf", "kind": "bogus_kind_1", "params": {}}}
    bad2 = {"version": 1, "tree": {"type": "leaf", "kind": "bogus_kind_2", "params": {}}}

    class _P(Proposer):
        def __init__(self):
            self.i = 0

        def propose(self, goal, n, feedback, extra_guidance=None):
            seen.append(feedback)
            self.i += 1
            return [bad1 if self.i == 1 else bad2]

    spec = _spec()
    survivors, _ = propose_and_screen(
        "goal", spec, _P(), n_per_round=1, max_rounds=2, feedback_builder=spy,
    )
    assert survivors == []
    assert calls["n"] >= 1
    assert seen[0] is None  # round 1 has no feedback
    assert seen[1] == "SENTINEL_METRIC_FEEDBACK"  # round 2 got the builder output


def test_metric_feedback_surfaces_envelope_violation():
    recs = [
        _kill(["envelope_violation: geometry extent [0,0]-[231,46] mm outside budget 220x120 mm"],
              ratio=100.0),
    ]
    fb = build_metric_feedback(recs, _spec())
    assert "ENVELOPE" in fb
    assert "lateral_offset" in fb.lower() or "input_arm" in fb.lower()


def test_feedback_surfaces_manufacturability_embed_hint():
    from flexure_designer_gen3.builder.proposer_feedback import build_metric_feedback
    from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec
    rec = ScreenRecord(
        tree_dict={"version": 1, "tree": {}}, verdict="kill",
        kill_reasons=["mfg_geometry_kill: overlap coupler~in_stage"],
        ratio=10.0, signed_output="opposite", parasitic_frac=0.01,
        tilt_rad_per_mm=1e-4, buckling_load_factor=None, solve_ok=True)
    fb = build_metric_feedback([rec], ScreenSpec(target_ratio=10.0))
    assert "NOT MANUFACTURABLE" in fb
    assert "FUSED/EMBEDDED" in fb and "coupler" in fb.lower()
