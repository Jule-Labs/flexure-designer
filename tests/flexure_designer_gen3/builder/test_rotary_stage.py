"""Manufacturability-gate contract test for build_rotary_stage."""
from flexure_designer_gen3.builder.rotary_stage import build_rotary_stage
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import _acquire_manufacturable_geometry


def test_rotary_stage_default_passes_gate():
    c = build_rotary_stage({})
    poly, reason = _acquire_manufacturable_geometry(c, "wire_edm")
    assert reason is None, f"geometry not acquirable: {reason}"
    g = gate_manufacturability(c, "wire_edm", make_overlay=False)
    assert g.passed, (
        f"gate failed: "
        f"{[f.to_dict() for f in g.failures if f.to_dict().get('severity') in ('fail', 'error')]}"
    )
    # the named anchors exist with correct roles
    ids = {a.id for a in c.anchors}
    assert {"drive", "rim_right", "rim_left", "center"} <= ids
