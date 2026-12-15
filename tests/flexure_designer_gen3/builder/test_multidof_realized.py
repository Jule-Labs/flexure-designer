"""Validation tests for the multi-DOF realized-FEA oracle (verify_coupling /
verify_rotary) on the registered architectures. These run real continuum FEA
(slow ~minutes) — they are the durable proof that the registry entries actually
articulate as claimed, not just pass the manufacturability gate.
"""
import flexure_designer_gen3.builder  # noqa: F401 — registers modules
from flexure_designer_gen3.builder.architectures import list_architectures
from flexure_designer_gen3.builder.realized_fea import verify_coupling, verify_rotary
from flexure_designer_gen3.builder.xy_stage import build_xy_stage
from flexure_designer_gen3.builder.rotary_stage import build_rotary_stage


def test_registry_is_serializable():
    arch = list_architectures()
    names = {a["name"] for a in arch}
    assert {"xy_stage", "rotary_stage", "xytheta_stage"} <= names
    for a in arch:
        assert "builder" not in a  # no callables leak into the serializable view
        assert a["dof"] >= 1 and a["kind"] and a["validated_metric"]


def test_xy_stage_realized_decoupled():
    res = verify_coupling(build_xy_stage({}), drives=[("drive_x", "x"), ("drive_y", "y")],
                          output_id="xy_out")
    assert "error" not in res, res
    M = res["matrix"]
    dx, dy = M["drive_x/x"], M["drive_y/y"]
    xtalk_x = abs(dx["out_y"]) / abs(dx["out_x"])
    xtalk_y = abs(dy["out_x"]) / abs(dy["out_y"])
    # decoupled XY: each drive moves the output mainly along its own axis.
    assert xtalk_x < 0.05, f"drive_x cross-talk {xtalk_x}"
    assert xtalk_y < 0.05, f"drive_y cross-talk {xtalk_y}"


def test_rotary_stage_realized_clean_rotation():
    res = verify_rotary(build_rotary_stage({}), rim_right_id="rim_right",
                        rim_left_id="rim_left", center_id="center")
    assert "error" not in res, res
    # rotates (nonzero θ) with small center translation under a pure couple.
    assert abs(res["theta_rad_per_unit_load"]) > 0
    # Pin the honest θ-purity decomposition (Q-MD-ROTARY-PROBE): the SYMMETRIC
    # rotary rotates about a fixed centre -> common-mode translation is tiny
    # relative to the rotation amplitude. Guards against drift back to the old
    # uninformative center/rim_tangential ratio.
    for k in ("rotational_amplitude", "common_mode_translation",
              "common_to_rotational_ratio"):
        assert k in res, (k, res)
    assert res["parasitic_translation_ratio"] == res["common_to_rotational_ratio"]  # alias
    assert res["common_to_rotational_ratio"] < 0.1, res   # symmetric rotary is clean (~0.029)
    # the metric is the decomposition ratio, by construction:
    assert abs(res["common_mode_translation"] / res["rotational_amplitude"]
               - res["common_to_rotational_ratio"]) < 1e-9


def test_xytheta_xy_decoupled():
    # Reviewer F1: pin the MEASURED X/Y-decoupled result for the 3-DOF stage
    # (the θ DOF is intentionally NOT pinned — its decoupling is unresolved,
    # see Q-MD-ROTARY-PROBE / the experiment log).
    from flexure_designer_gen3.builder.xytheta_stage import build_xytheta_stage
    res = verify_coupling(build_xytheta_stage({}),
                          drives=[("drive_x", "x"), ("drive_y", "y")],
                          output_id="rotor_center")
    assert "error" not in res, res
    M = res["matrix"]
    dx, dy = M["drive_x/x"], M["drive_y/y"]
    assert abs(dx["out_y"]) / abs(dx["out_x"]) < 0.05  # drive_x -> mostly x
    assert abs(dy["out_x"]) / abs(dy["out_y"]) < 0.05  # drive_y -> mostly y


def test_verify_coupling_fails_closed_on_missing_anchor():
    # Reviewer F3: a bad caller gets a structured error fast (before any mesh),
    # not a KeyError.
    res = verify_coupling(build_xy_stage({}), drives=[("nope", "x")], output_id="xy_out")
    assert "error" in res and "missing_anchor" in res["error"], res
    res2 = verify_rotary(build_rotary_stage({}), rim_right_id="rim_right",
                         rim_left_id="rim_left", center_id="nope")
    assert "error" in res2 and "missing_anchor" in res2["error"], res2
