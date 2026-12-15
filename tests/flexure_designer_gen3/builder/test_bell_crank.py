"""Manufacturability + anchor-contract + realized X→Y redirection test for the
bell-crank flexure builder."""
from __future__ import annotations

from flexure_designer_gen3.builder.bell_crank import build_bell_crank
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import (
    _acquire_manufacturable_geometry, verify_coupling,
)


def test_bell_crank_passes_manufacturability_gate():
    c = build_bell_crank({})

    poly, reason = _acquire_manufacturable_geometry(c, "wire_edm")
    assert reason is None, f"not acquirable: {reason}"

    g = gate_manufacturability(c, "wire_edm", make_overlay=False)
    blocking = [
        f.to_dict()
        for f in g.failures
        if f.to_dict().get("severity") in ("fail", "error")
    ]
    assert g.passed, f"gate failed: {blocking}"

    ids = {a.id for a in c.anchors}
    assert {"input", "output"} <= ids


def test_bell_crank_default_is_four_blade_pivot():
    # Q-BELLCRANK-PIVOT: the default pivot is now 4-fold-symmetric (N/E/S/W
    # tangential blades + central hub) so the corner resists translation in every
    # direction. Four mounts (pm0..pm3), and the gate stays clean.
    c = build_bell_crank({})
    ids = {a.id for a in c.anchors}
    assert {"pm0", "pm1", "pm2", "pm3"} <= ids, sorted(ids)
    assert "hub" in {m.instance_id for m in c.modules}

    poly, reason = _acquire_manufacturable_geometry(c, "wire_edm")
    assert reason is None, f"not acquirable: {reason}"
    g = gate_manufacturability(c, "wire_edm", make_overlay=False)
    blocking = [
        f.to_dict() for f in g.failures
        if f.to_dict().get("severity") in ("fail", "error")
    ]
    assert g.passed, f"gate failed: {blocking}"


def test_bell_crank_two_blade_path_still_builds_and_gates():
    # Backward-compat: the legacy soft-revolute pair (pivot_blades=2) still
    # builds, gates clean, and exposes exactly two mounts + the redirect anchors.
    c = build_bell_crank({"pivot_blades": 2})
    ids = {a.id for a in c.anchors}
    assert {"input", "output", "pm0", "pm1"} <= ids
    assert "pm2" not in ids and "pm3" not in ids

    poly, reason = _acquire_manufacturable_geometry(c, "wire_edm")
    assert reason is None, f"not acquirable: {reason}"
    g = gate_manufacturability(c, "wire_edm", make_overlay=False)
    blocking = [
        f.to_dict() for f in g.failures
        if f.to_dict().get("severity") in ("fail", "error")
    ]
    assert g.passed, f"gate failed: {blocking}"


def test_bell_crank_redirects_x_to_y():
    # Realized-FEA pins the KINEMATIC contract the gate cannot check: driving the
    # input in X must move the output predominantly in Y (a 90° redirect). This
    # test guards against the backwards-anchor bug realized-FEA caught (X-force on
    # the horizontal arm is radial -> no torque; the vertical-arm tip moves in x
    # under rotation, not y -> redirection 0.56 < 1, i.e. NO redirect). The
    # corrected placement redirects Y-dominant; the DEFAULT 4-blade hub pivot
    # (Q-BELLCRANK-PIVOT) lands ~4.05 (vs ~1.8 for the legacy 2-blade pivot; a rigid
    # corner ceiling is ~28). Still PARTIAL (not clean), so we pin "Y-dominant with
    # the 4-blade improvement", not "clean".
    res = verify_coupling(build_bell_crank({}), drives=[("input", "x")], output_id="output")
    assert "error" not in res, res
    m = res["matrix"]["input/x"]
    assert abs(m["out_y"]) > abs(m["out_x"]), m   # output moves MORE in y than x (redirects)
    assert abs(m["out_y"]) / abs(m["out_x"]) > 3.0, m  # 4-blade pivot improvement (measured ~4.05)


def test_bell_crank_old_anchors_do_NOT_redirect():
    # Reviewer P2-1 negative control: the REJECTED original placement (input on the
    # horizontal arm, output on the vertical arm) gates fine but does NOT redirect
    # (X-force radial → no torque; vertical-arm tip moves in x under rotation).
    # Guards the kinematic correctness of the corrected placement.
    import dataclasses
    c = build_bell_crank({})
    by = {a.id: a for a in c.anchors}
    inp, out = by["input"], by["output"]
    swapped = []
    for a in c.anchors:
        if a.id == "input":
            swapped.append(dataclasses.replace(a, x_mm=out.x_mm, y_mm=out.y_mm))
        elif a.id == "output":
            swapped.append(dataclasses.replace(a, x_mm=inp.x_mm, y_mm=inp.y_mm))
        else:
            swapped.append(a)
    c_old = dataclasses.replace(c, anchors=tuple(swapped))
    res = verify_coupling(c_old, drives=[("input", "x")], output_id="output")
    assert "error" not in res, res
    m = res["matrix"]["input/x"]
    assert abs(m["out_y"]) / abs(m["out_x"]) < 1.0, m  # does NOT redirect (measured ~0.56)
