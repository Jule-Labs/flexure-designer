"""Tests for the stack_stages operator (serial stack of two flexure stages)."""
from __future__ import annotations

from flexure_designer_gen3.builder.stack import stack_stages, _find_platform
from flexure_designer_gen3.builder.recipes import build_guide, build_compound_parallelogram
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import (
    _acquire_manufacturable_geometry, verify_coupling,
)


_COMPOUND_P = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0,
               "input_arm_mm": 20.0, "output_arm_mm": 0.5, "hinge_len_mm": 14.0,
               "hinge_t_mm": 0.5}


def test_rotated_platform_base_no_longer_raises():
    # The compound parallelogram's moving platform (in_stage2) is rotated 180°. The
    # operator's rotation-aware snap remap must build the stack WITHOUT raising the old
    # "unrotated platform only" guard. (Whether the result is a USEFUL 2-DOF is a
    # separate kinematic question — the compound's inner stage is internal/delicate and
    # the engine's genuine-2-DOF test rejects it; see the experiment log. This pins the
    # OPERATOR capability only: a 90°-multiple rotated platform builds.)
    comp = build_compound_parallelogram(dict(_COMPOUND_P))
    assert abs(_find_platform(comp).rotation_deg - 180.0) < 1e-6
    top = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="y")
    st = stack_stages(comp, top)  # must not raise on the rotated platform
    roles = {a.id: a.role for a in st.anchors}
    assert roles.get("drive_base") == "input"
    assert roles.get("drive_top") == "input"
    assert roles.get("output") == "output"
    # The grown platform must KEEP its 180° rotation (not be silently zeroed), else the
    # rotation-aware remap would have mismapped the joins.
    grown = next(m for m in st.modules if m.instance_id == _find_platform(comp).instance_id)
    assert abs(grown.rotation_deg - 180.0) < 1e-6


def test_rotated_platform_welds_top_and_engine_rejects_suppressed_base():
    # Pins the rotation MATH via its consequence (reviewer P3): if the R(θ)/R(−θ) remap
    # mismapped the joins, the guide top would not weld to the rotated platform and
    # drive_top would not move the output. So a substantial drive_top response proves the
    # weld is correct. Separately, the compound base is kinematically SUPPRESSED, so the
    # engine's genuine-2-DOF test must REJECT it (balance below floor) — pinning the
    # honest "builds gate-clean but is not a usable 2-DOF base" outcome (no broken scoreboard).
    import math
    comp = build_compound_parallelogram(dict(_COMPOUND_P))
    top = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="y")
    st = stack_stages(comp, top)

    g = gate_manufacturability(st, "wire_edm", make_overlay=False)
    assert g.passed  # compound⊕guide[y] builds gate-clean on the rotated platform

    r = verify_coupling(st, drives=[("drive_base", "x"), ("drive_top", "y")], output_id="output")
    assert "error" not in r, r
    M = r["matrix"]
    nb = math.hypot(M["drive_base/x"]["out_x"], M["drive_base/x"]["out_y"])
    nt = math.hypot(M["drive_top/y"]["out_x"], M["drive_top/y"]["out_y"])
    assert nt > 1e-3, ("top did not weld to the rotated platform", nt)   # rotation weld OK
    balance = min(nb, nt) / max(nb, nt)
    assert balance < 0.2, ("compound base unexpectedly NOT suppressed", nb, nt)  # engine rejects


def _auto_xy():
    base = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    top = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="y")
    return stack_stages(base, top)


def test_stack_guide_on_guide_xy():
    base = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    top = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="y")
    xy = stack_stages(base, top)

    poly, reason = _acquire_manufacturable_geometry(xy, "wire_edm")
    assert reason is None, reason

    g = gate_manufacturability(xy, "wire_edm", make_overlay=False)
    assert g.passed, [f.to_dict() for f in g.failures if f.to_dict().get("severity") in ("fail", "error")]

    ids = {a.id for a in xy.anchors}
    # two inputs (one per stage) + one output + ground mounts:
    assert sum(1 for a in xy.anchors if a.role == "input") == 2, ids
    assert sum(1 for a in xy.anchors if a.role == "output") == 1, ids
    assert any(a.role == "mount" for a in xy.anchors)


def test_auto_generated_xy_is_decoupled():
    # THE generative payoff: the AUTO-GENERATED XY (stack_stages, not hand-built)
    # is not just gate-clean but a VALID, DECOUPLED mechanism at realized fidelity —
    # drive_base(x)->output mostly x, drive_top(y)->output mostly y. This is the
    # generate->validate loop closing. (Measured cross-talk ~0.1% / ~0.8%.)
    res = verify_coupling(_auto_xy(), drives=[("drive_base", "x"), ("drive_top", "y")],
                          output_id="output")
    assert "error" not in res, res
    M = res["matrix"]
    dx, dy = M["drive_base/x"], M["drive_top/y"]
    assert abs(dx["out_y"]) / abs(dx["out_x"]) < 0.05  # drive_base -> mostly x
    assert abs(dy["out_x"]) / abs(dy["out_y"]) < 0.05  # drive_top -> mostly y


def test_stack_guide_y_base_closes_via_placement_search():
    # POSITIVE CONTROL for the placement search (reviewer-requested): a y-guide base
    # (whose blades sit BESIDE its platform) fails the primary +y placement, so
    # stack_stages falls through to its obstacle-aware rectangular search and returns
    # a gate-clean, genuinely-2-DOF stack — no L/T platform needed. See
    # docs/experiments/2026-06-16-stack-placement-search.md.
    base = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="y")
    top = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    yx = stack_stages(base, top)

    g = gate_manufacturability(yx, "wire_edm", make_overlay=False)
    assert g.passed, [f.to_dict() for f in g.failures if f.to_dict().get("severity") in ("fail", "error")]

    res = verify_coupling(yx, drives=[("drive_base", "y"), ("drive_top", "x")],
                          output_id="output")
    assert "error" not in res, res
    M = res["matrix"]
    db, dt = M["drive_base/y"], M["drive_top/x"]
    import math
    nb = math.hypot(db["out_x"], db["out_y"]); nt = math.hypot(dt["out_x"], dt["out_y"])
    indep = abs(db["out_x"] * dt["out_y"] - db["out_y"] * dt["out_x"]) / (nb * nt)
    assert indep > 0.9, (indep, res)               # genuinely 2-DOF (orthogonal)
    assert min(nb, nt) / max(nb, nt) > 0.2, (nb, nt)  # both DOFs actually move
