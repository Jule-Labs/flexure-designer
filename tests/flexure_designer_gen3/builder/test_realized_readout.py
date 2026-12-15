"""Regression pins for the realized-FEA anchor DISPLACEMENT READOUT (2026-11-10).

Defect: the readout averaged |u| over every mesh node in a 1.5 mm disc around the anchor, so on a
short lever arm it swallowed ground / near-pivot nodes and diluted the output (5:1 read 9.7, 10:1
read 20.2) and was unsigned. Fix: signed rigid-body fit over the anchor's OWN host body, evaluated at
the anchor point (``realized_fea._anchor_readouts``).

Companion fabrication defect, FIXED 2026-11-10 (mount-pad fix): the mount pad used to bury a lever's
hinge in the plate (designed 0.8 mm hinge -> ~3.5 mm solid neck), so the AS-BUILT lever was not the
designed lever. The unburied-via-monkeypatch tests below are the history of that; the as-built tests
(``test_as_built_lever_signed_ratio_matches_beam_after_mount_pad_fix``) now assert the plate itself
realizes the beam ratio.
"""
from __future__ import annotations

import numpy as np
import pytest

from flexure_designer_gen3.builder import fabrication as fab
from flexure_designer_gen3.builder import realized_fea as rf
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.recipes import build_lever
from flexure_designer_gen3.builder.render_members import render_members


def _lever(nom):
    return with_material(build_lever({"input_arm_mm": nom, "output_arm_mm": 1.0, "hinge_len_mm": 4.0,
                                      "hinge_t_mm": 0.8}), "pla")


def _solve(comp):
    poly, fr = rf._acquire_manufacturable_geometry(comp, "fdm")
    assert poly is not None, fr
    pts, tri = rf._mesh_solid(poly, rf._DEFAULT_MESH_SIZE)
    patches, pf = rf._anchor_patches(comp, pts)
    assert pf is None, pf
    res = rf._solve_realized(poly, patches, pts, tri, rf._DEFAULT_MATERIAL)
    return pts, patches, res


def _independent_arm_fit_ratio(comp, pts, u, window=1.5):
    """Independent check: per-anchor LOCAL rigid-body fit of the arm band (nodes within 0.4 mm of the
    arm centreline and ``window`` mm of the anchor along it), evaluated at that anchor. Local because
    the as-built arm is thin and itself flexes, so one global rigid motion is not the truth there."""
    anc = {a.role: a for a in comp.anchors}
    xi, xo, y0 = anc["input"].x_mm, anc["output"].x_mm, anc["input"].y_mm
    u2 = u.reshape(-1, 2)
    vals = []
    for xa in (xi, xo):
        m = (np.abs(pts[:, 1] - y0) < 0.4) & (np.abs(pts[:, 0] - xa) < window) \
            & (pts[:, 0] >= xi - 0.01) & (pts[:, 0] <= xo + 0.01)
        P, U = pts[m], u2[m]
        assert len(P) >= 8
        A = np.zeros((2 * len(P), 3)); b = np.zeros(2 * len(P))
        A[0::2, 0] = 1; A[0::2, 2] = -P[:, 1]; A[1::2, 1] = 1; A[1::2, 2] = P[:, 0]
        b[0::2] = U[:, 0]; b[1::2] = U[:, 1]
        (tx, ty, th), *_ = np.linalg.lstsq(A, b, rcond=None)
        vals.append(ty + th * xa)
    return vals[0] / vals[1]


@pytest.mark.parametrize("nom", [5.0, 10.0])
def test_unburied_lever_signed_ratio_matches_beam_and_inverts(nom, monkeypatch):
    orig = fab._build_mount_keeps
    monkeypatch.setattr(fab, "_build_mount_keeps", lambda comp, mounts, radius: orig(comp, mounts, 1.0))
    comp = _lever(nom)
    _pts, _patches, res = _solve(comp)
    from flexure_designer_gen3.builder.audit import audit_composition
    beam = audit_composition(comp).coupled_signed_ratio
    assert beam < 0 and abs(abs(beam) - nom) / nom < 0.05          # beam: inverting, ~nominal
    signed = res["signed_ratio_directed"]
    assert signed < 0, "levers invert; the realized ratio must carry the sign"
    assert abs(signed) == pytest.approx(abs(beam), rel=0.10)
    assert res["signed_ratio"] == pytest.approx(abs(signed))        # magnitude field kept
    assert res["readout"]["method"] == rf.READOUT_METHOD_RIGID_HOST
    assert not res["readout"]["flags"]


@pytest.mark.parametrize("nom", [5.0, 10.0])
def test_as_built_lever_signed_ratio_matches_beam_after_mount_pad_fix(nom):
    """AS BUILT, no monkeypatch: the lever hinge is not buried (D1) so the realized signed ratio is the
    beam ratio within 10 % (2026-11-10: -5.18 vs -5.02 and -10.44 vs -10.02)."""
    comp = _lever(nom)
    poly, _fr = rf._acquire_manufacturable_geometry(comp, "fdm")
    burial = fab.blade_root_burial_mm(poly, comp)
    assert [b["kind"] for b in burial] == ["lever_hinge"] and burial[0]["buried_mm"] <= 0.05
    _pts, _patches, res = _solve(comp)
    from flexure_designer_gen3.builder.audit import audit_composition
    beam = audit_composition(comp).coupled_signed_ratio
    signed = res["signed_ratio_directed"]
    assert signed < 0 and beam < 0
    assert abs(signed) == pytest.approx(abs(beam), rel=0.10)
    assert not res["readout"]["flags"]


@pytest.mark.parametrize("nom", [5.0, 10.0])
def test_as_built_lever_readout_agrees_with_independent_arm_fit(nom):
    comp = _lever(nom)
    pts, _patches, res = _solve(comp)
    ref = _independent_arm_fit_ratio(comp, pts, res["u"])
    assert ref < 0
    assert res["signed_ratio_directed"] == pytest.approx(ref, rel=0.15)
    # the old disc readout read ~2x the truth (9.7 / 20.2); the new one must not
    rf._FORCE_LEGACY_READOUT = True
    try:
        vi, vo, _ = rf._read_in_out_signed(res["u"], pts, _patches)
    finally:
        rf._FORCE_LEGACY_READOUT = False
    assert abs(res["signed_ratio_directed"]) < 0.8 * (vi / vo)



def test_host_patch_never_contains_nodes_outside_host_body():
    comp = _lever(5.0)
    poly, _fr = rf._acquire_manufacturable_geometry(comp, "fdm")
    pts, _tri = rf._mesh_solid(poly, rf._DEFAULT_MESH_SIZE)
    patches, pf = rf._anchor_patches(comp, pts)
    assert pf is None
    members = render_members(comp).members
    assert len(members) == 1
    host_poly = members[0].polygon.buffer(rf._HOST_NODE_TOL_MM + 1e-9)
    from shapely.geometry import Point
    for which in ("input", "output"):
        idx = patches[f"{which}_host_idx"]
        assert idx is not None and len(idx) >= rf.MIN_PATCH_NODES
        assert all(host_poly.covers(Point(*pts[i])) for i in idx[::25])
        # the host set is far smaller than the plate: ground/frame nodes are excluded
        assert len(idx) < 0.5 * len(pts)


def test_readout_ignores_non_host_nodes_even_inside_the_seed_disc():
    # rigid body (translation 2, rotation 0.1 about origin) on host; wild values on non-host
    # nodes that sit INSIDE the anchor's disc. The fit must evaluate the host's rigid motion.
    rng = np.random.default_rng(0)
    host_pts = np.column_stack([rng.uniform(0, 5, 200), rng.uniform(-0.4, 0.4, 200)])
    other_pts = np.column_stack([rng.uniform(4.0, 5.5, 200), rng.uniform(-1.0, 1.0, 200) + 1.0])
    pts = np.vstack([host_pts, other_pts])
    th, ty = 0.1, 2.0
    u = np.zeros((len(pts), 2))
    u[:200, 0] = -th * host_pts[:, 1]
    u[:200, 1] = ty + th * host_pts[:, 0]
    u[200:] = 1e3                                   # garbage "ground across the cut"
    host_idx = np.arange(200)
    seed = np.arange(len(pts))                       # a disc that swallows EVERYTHING
    (v,), info = rf._anchor_readouts(u.reshape(-1), pts, [((5.0, 0.0), "y", seed)], host_idx)
    assert v == pytest.approx(ty + th * 5.0, rel=1e-6)
    assert info["method"] == rf.READOUT_METHOD_RIGID_HOST and not info["flags"]


def test_signed_readout_keeps_sign():
    pts = np.column_stack([np.linspace(0, 4, 50), np.zeros(50)])
    u = np.zeros((50, 2)); u[:, 1] = -0.5 * pts[:, 0]
    (v,), _ = rf._anchor_readouts(u.reshape(-1), pts, [((4.0, 0.0), "y", np.arange(5))], np.arange(50))
    assert v == pytest.approx(-2.0, rel=1e-9)


def test_unresolved_host_falls_back_to_nearest_nodes_and_sets_flag():
    pts = np.column_stack([np.linspace(0, 4, 50), np.zeros(50)])
    u = np.zeros((50, 2)); u[:, 1] = 0.5 * pts[:, 0]
    (v,), info = rf._anchor_readouts(u.reshape(-1), pts, [((4.0, 0.0), "y", np.arange(50))], None)
    assert rf.FLAG_HOST_UNRESOLVED in info["flags"]
    assert info["method"] == rf.READOUT_METHOD_RIGID_NEAREST
    assert v == pytest.approx(2.0, rel=1e-6)


def test_verdict_exposes_signed_ratio_and_flags_back_compatibly():
    v = rf.RealizedVerdict(process="fdm", ok=True, reason=None,
                           realized_signed_ratio_input_over_output=5.0,
                           realized_ratio_in_over_out_signed=-5.0,
                           realized_readout_method=rf.READOUT_METHOD_RIGID_HOST,
                           realized_readout_flags=("x",))
    d = v.to_dict()
    assert d["realized_signed_ratio_input_over_output"] == 5.0      # magnitude field unchanged
    assert d["realized_ratio_in_over_out_signed"] == -5.0
    assert d["realized_readout_method"] == rf.READOUT_METHOD_RIGID_HOST
    assert d["realized_readout_flags"] == ["x"]
    # defaults keep older constructors valid
    assert rf.RealizedVerdict(process="fdm", ok=False, reason="r").realized_ratio_in_over_out_signed is None
