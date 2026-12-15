"""Option A FIRST WIN: a precision (parasitic-cancelled) family carrying a guide.

`coupled_mirror_guide` shares one rigid plate between two mirrored parallelogram chains, so
its output is a stiff, straight, externally-accessible 1:1 precision stage. It therefore
stacks DIRECTLY into a clean 2-DOF (no `add_guided_output` needed) — the first composable
NON-guide (precision-carrying) multi-DOF stage, validating Option A. Pinned here so a
regression that breaks the composition (e.g. a stack/realized change) is caught.

Mesh: 1.0 mm — fast enough for a test, fine enough to resolve the anchor patches on this
coupler-free merged assembly. The headline numbers (0.5 mm screen) are
gate-clean / indep 0.984 / suppression 2.91x / balance 0.87.
"""
from __future__ import annotations
import math

import pytest

from flexure_designer_gen3.builder.coupled_mirror_guide import (
    build_coupled_mirror_guide, PARAM_BOUNDS,
)
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.builder.stack import stack_stages
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import verify_coupling

_MESH = 1.0


def _cm():
    return build_coupled_mirror_guide({k: (v[0] + v[1]) / 2 for k, v in PARAM_BOUNDS.items()})


def test_precision_xy_registered_and_builds():
    # The win is registered as a first-class architecture the proposer/registry can emit.
    from flexure_designer_gen3.builder.architectures import list_architectures, get_builder
    names = [a["name"] for a in list_architectures()]
    assert "precision_xy" in names
    comp = get_builder("precision_xy")()
    roles = [a.role for a in comp.anchors]
    assert roles.count("input") == 2 and roles.count("output") == 1   # XY: 2 drives, 1 output


def test_coupled_mirror_guide_carries_a_guide_into_a_clean_2dof():
    cmg = _cm()
    # standalone precision-base response (for the suppression check below).
    bi = next(a for a in cmg.anchors if a.role == "input")
    bo = next(a for a in cmg.anchors if a.role == "output")
    rs = verify_coupling(cmg, drives=[(bi.id, "y")], output_id=bo.id, mesh_size=_MESH)
    assert "error" not in rs, rs
    sa = rs["matrix"][f"{bi.id}/y"]
    standalone = math.hypot(sa["out_x"], sa["out_y"])

    top = build_guide({"blade_len_mm": 18.0, "blade_t_mm": 0.5, "span_mm": 16.0}, motion_axis="x")
    st = stack_stages(cmg, top)

    # authoritative manufacturability gate
    g = gate_manufacturability(st, "wire_edm", make_overlay=False)
    assert g.passed, [f.to_dict() for f in g.failures
                      if f.to_dict().get("severity") in ("fail", "error")]

    # base drives y (the precision mirror-guide), top drives x (the carried guide)
    r = verify_coupling(st, drives=[("drive_base", "y"), ("drive_top", "x")],
                        output_id="output", mesh_size=_MESH)
    assert "error" not in r, r
    M = r["matrix"]
    a, b = M["drive_base/y"]["out_x"], M["drive_base/y"]["out_y"]
    c, d = M["drive_top/x"]["out_x"], M["drive_top/x"]["out_y"]
    n1, n2 = math.hypot(a, b), math.hypot(c, d)

    # --- anti-mirage assertions (reviewer F1): not just independence ---
    indep = abs(a * d - b * c) / (n1 * n2)
    assert indep > 0.9, (indep, "not a genuine 2-DOF")                 # orthogonal/independent
    assert n1 > 1e-4 and n2 > 1e-4, (n1, n2, "response below floor")   # both axes really move
    assert min(n1, n2) / max(n1, n2) > 0.4, (n1, n2, "unbalanced")     # nearly balanced
    assert standalone / n1 <= 5.0, (standalone, n1, "base axis suppressed")  # low suppression
    # axis dominance: base-drive moves the output mostly along y, top-drive mostly along x.
    assert abs(b) / n1 > 0.9, (a, b, "base drive not y-dominant")
    assert abs(c) / n2 > 0.9, (c, d, "top drive not x-dominant")
