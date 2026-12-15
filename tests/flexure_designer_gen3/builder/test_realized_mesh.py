"""Pins for the mesh-converged mode of the realized FEA (``verify_realized(flexure_mesh=...)``).

Since 2026-11-11 the converged mode is the DEFAULT (``flexure_mesh=None``); ``flexure_mesh=False`` is the
legacy CST / global-mesh path (docs/experiments/2026-11-11-realized-fea-converged-default.md).

Experiment log: docs/experiments/2026-11-10-realized-fea-mesh-convergence.md.

What is pinned:
* ``flexure_mesh=False`` is the unchanged legacy CST/global-mesh readout; ``None`` is the converged default;
* the element math (vectorised CST == the gen1 assembler; T6 does not lock where CST does);
* the converged lever / guide / reducer numbers and their convergence across refinement levels;
* the mesh-independent load (all force on the input host body).
"""
from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import Point, box

from flexure_designer.analysis import PlaneStressMaterial, _assemble_cst_sparse
from flexure_designer_gen3.builder import realized_fea as rf
from flexure_designer_gen3.builder import realized_mesh as rm
from flexure_designer_gen3.builder.recipes import build_lever


def _lever10():
    return build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.8})


# ------------------------------------------------------------------ spec / argument plumbing

def test_resolve_flexure_mesh_forms():
    assert rm.resolve_flexure_mesh(None) is None
    assert rm.resolve_flexure_mesh(False) is None
    assert rm.resolve_flexure_mesh(True) == rm.FlexureMeshSpec()
    assert rm.resolve_flexure_mesh(6).elements_across == 6.0
    assert rm.resolve_flexure_mesh({"elements_across": 3, "element_order": 1}).element_order == 1
    spec = rm.FlexureMeshSpec(elements_across=5.0)
    assert rm.resolve_flexure_mesh(spec) is spec
    with pytest.raises(TypeError):
        rm.resolve_flexure_mesh("fine")
    with pytest.raises(ValueError):
        rm.FlexureMeshSpec(elements_across=0.5)
    with pytest.raises(ValueError):
        rm.FlexureMeshSpec(element_order=3)


# ------------------------------------------------------------------ element math

def test_vectorised_cst_assembly_matches_gen1_assembler():
    rng = np.random.default_rng(0)
    pts = rng.random((40, 2)) * 3.0
    from scipy.spatial import Delaunay
    tri = Delaunay(pts).simplices
    mat = PlaneStressMaterial(200.0, 0.3, 3.0)
    ref = _assemble_cst_sparse(pts, tri, mat.D, mat.thickness)
    new = rm.assemble_stiffness(pts, tri, mat.D, mat.thickness)
    assert abs(ref - new).max() <= 1e-9 * abs(ref).max()


def _cantilever_tip(order, size_across, t=0.4, L=4.0):
    """Tip deflection of a clamped thin cantilever under unit tip load (plane stress, depth 3 mm)."""
    spec = rm.FlexureMeshSpec(elements_across=size_across, element_order=order, bulk_size_mm=t,
                              min_size_mm=t / 64)
    poly = box(0.0, 0.0, L, t)
    pts, conn = rm.graded_mesh(poly, spec)
    mat = PlaneStressMaterial(200.0, 0.3, 3.0)
    K = rm.assemble_stiffness(pts, conn, mat.D, mat.thickness)
    fixed = np.nonzero(pts[:, 0] < 1e-9)[0]
    loaded = np.nonzero(pts[:, 0] > L - 1e-9)[0]
    w = np.zeros(len(pts))
    w[loaded] = 1.0 / len(loaded)
    u = rm._Factor(K, fixed).solve(w, (0.0, 1.0))
    I = 3.0 * t ** 3 / 12.0
    E = 200e3
    exact = L ** 3 / (3 * E * I) + L / ((5 / 6) * (E / 2.6) * 3.0 * t)     # Timoshenko
    return float(u[2 * loaded + 1].mean()) / exact


def test_quadratic_elements_do_not_lock_where_linear_elements_do():
    """The locking hypothesis, measured: 2 elements across a 0.4 mm cantilever."""
    cst = _cantilever_tip(order=1, size_across=2.0)
    t6 = _cantilever_tip(order=2, size_across=2.0)
    # boundary-split fix 2026-11-11: the outline now follows the size field, so the 2-across CST beam has more
    # elements along its edges and reads 0.807 (was ~0.69, band < 0.80); still > 15 % too stiff
    assert cst < 0.85
    assert 0.98 < t6 < 1.02    # T6 within 2 % of Timoshenko


# ------------------------------------------------------------------ load is mesh independent

def test_area_load_weights_are_uniform_over_the_region_and_sum_to_one():
    spec = rm.FlexureMeshSpec(elements_across=2.0, bulk_size_mm=0.5, min_size_mm=0.1)
    poly = box(0.0, 0.0, 6.0, 2.0)
    pts, conn = rm.graded_mesh(poly, spec)
    region = box(1.0, 0.0, 3.0, 2.0)
    w = rm._area_load_weights(pts, conn, 2, region)
    assert abs(w.sum() - 1.0) < 1e-12
    assert np.all(pts[w > 0, 0] >= 1.0 - 0.5) and np.all(pts[w > 0, 0] <= 3.0 + 0.5)
    # centroid of the load is the region centroid (not skewed by node density)
    assert abs(float((w * pts[:, 0]).sum()) - 2.0) < 0.05


# ------------------------------------------------------------------ verify_realized: legacy path + default flip

def test_legacy_path_is_unchanged_by_flexure_mesh_false():
    v = rf.verify_realized(_lever10(), "wire_edm", mesh_size=0.6, flexure_mesh=False)
    assert v.realized_readout_method == rf.READOUT_METHOD_RIGID_HOST        # legacy readout, not ours
    assert "mesh" not in (v.realized_readout_detail or {})
    assert v.realized_ratio_in_over_out_signed == pytest.approx(-10.439, abs=2e-3)   # reviewer table, mesh 0.6


def test_default_is_the_converged_mode_at_eight_across():
    """2026-11-11 flip: no ``flexure_mesh`` argument -> converged mode at FlexureMeshSpec() (8 across)."""
    v = rf.verify_realized(_lever10(), "wire_edm")
    d = v.realized_readout_detail
    assert d["method"] == "rigid_fit_host_window_fixed_radius"
    assert d["mesh"]["nodes_per_element"] == 6 and d["mesh"]["spec"]["elements_across"] == 8.0
    # Ground-clamp fix 2026-11-11: -10.4 +- 0.1 became -10.19 (the mount disc no longer clamps the hinge root).
    assert v.realized_ratio_in_over_out_signed == pytest.approx(-10.19, abs=0.1)


def test_mesh_size_with_the_converged_default_warns_and_is_ignored():
    with pytest.warns(UserWarning, match="mesh_size is ignored"):
        v = rf.verify_realized(_lever10(), "wire_edm", mesh_size=0.6)
    assert "mesh" in v.realized_readout_detail


def test_graded_mesh_retries_a_level_gmsh_cannot_mesh(monkeypatch):
    """gmsh fails at single levels on some plates (Scott-Russell straddle at 8 and 16 across); the converged
    default must not turn that into realized_geometry_failed. The level actually used is reported."""
    calls = []
    real = rm.graded_mesh

    def flaky(polygon, spec, anchor_xy=()):
        calls.append(spec.elements_across)
        if len(calls) == 1:
            raise RuntimeError(rf.REASON_GEOMETRY_FAILED)
        return real(polygon, spec, anchor_xy)

    monkeypatch.setattr(rm, "graded_mesh", flaky)
    v = rf.verify_realized(_lever10(), "wire_edm")
    assert calls == [8.0, pytest.approx(8.0 * rm._MESH_RETRY_SCALES[0])]
    d = v.realized_readout_detail["mesh"]
    assert d["elements_across_requested"] == 8.0
    assert d["spec"]["elements_across"] == pytest.approx(8.0 * rm._MESH_RETRY_SCALES[0])
    assert v.realized_ratio_in_over_out_signed == pytest.approx(-10.19, abs=0.1)   # was -10.4 (ground-clamp fix)

    # every retry failing re-raises the original reason -> fails closed
    def always(polygon, spec, anchor_xy=()):
        raise RuntimeError(rf.REASON_GEOMETRY_FAILED)

    monkeypatch.setattr(rm, "graded_mesh", always)
    bad = rf.verify_realized(_lever10(), "wire_edm")
    assert bad.ok is False and bad.reason == rf.REASON_GEOMETRY_FAILED


# ------------------------------------------------------------------ verify_realized: converged mode, explicit levels

def test_opt_in_lever_ratio_stable_across_levels_and_matches_known_value():
    comp = _lever10()
    vals = []
    for n in (2, 4):
        v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
        d = v.realized_readout_detail
        assert d["method"] == "rigid_fit_host_window_fixed_radius"
        assert d["mesh"]["nodes_per_element"] == 6 and d["mesh"]["spec"]["elements_across"] == n
        assert d["input_stiffness_n_per_mm"] > 0
        assert v.realized_readout_flags == ()
        vals.append(v.realized_ratio_in_over_out_signed)
    # ground-clamp fix 2026-11-11: -10.178 / -10.185 at n = 2 / 4 (old band -10.5..-10.3 around -10.4)
    assert all(-10.3 < x < -10.1 for x in vals)               # within 1 % of -10.19, inverting
    assert abs(vals[1] / vals[0] - 1.0) < 0.01


def test_parasitic_is_the_window_rigid_fit_cross_over_along_not_the_disc_node_mean():
    """Lever 10:1: beam parasitic 2.00, rigid-fit point readout ~2.2; the old disc node mean read 5-7."""
    v = rf.verify_realized(_lever10(), "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=4))
    d = v.realized_readout_detail
    assert d["parasitic_method"].startswith("rigid_fit_host_window")
    # ground-clamp fix 2026-11-11: 2.876 at n = 4 (old band 1.8..2.6, was ~2.2); beam is 2.00
    assert 2.6 < v.realized_parasitic_ratio < 3.2
    assert d["parasitic_node_mean_legacy"] > 1.5 * v.realized_parasitic_ratio


def test_opt_in_true_flag_and_guide_target_band():
    from flexure_designer_gen3.builder.examples import get_example
    comp = get_example("parallel_guide")
    v = rf.verify_realized(comp, "wire_edm", flexure_mesh=True, target_ratio=1.0)
    assert v.ok and v.dof_ok
    assert v.realized_signed_ratio_input_over_output == pytest.approx(1.0, abs=0.08)
    off = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=2),
                             target_ratio=5.0)
    assert off.ok is False and off.reason == rf.REASON_OFF_RATIO


def test_opt_in_fails_closed_when_the_plate_drops_the_mechanism():
    from flexure_designer_gen3.builder import materials
    comp = materials.with_material(
        build_lever({"input_arm_mm": 5.0, "output_arm_mm": 1.0, "hinge_len_mm": 1.0, "hinge_t_mm": 0.8}), "pla")
    v = rf.verify_realized(comp, "wire_edm", flexure_mesh=True)
    assert v.ok is False and v.reason == rf.REASON_MECHANISM_DROPPED
    assert v.realized_ratio_in_over_out_signed is None


def test_opt_in_stiffness_of_compound_parallelogram_is_converged_and_below_default_locking():
    """Default CST at 0.30 mm reads this guide ~2x too stiff (locking); the opt-in mode is level-stable."""
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP, build_compound
    from flexure_designer_gen3.builder.stiffness_map import stiffness_map
    comp = build_compound(CP, "y")
    k_beam = stiffness_map(comp, reference="input", travel_axis="y").k["y"]
    ks = []
    for n in (2, 4):
        v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
        assert v.ok
        ks.append(v.realized_readout_detail["input_stiffness_n_per_mm"])
    assert abs(ks[1] / ks[0] - 1.0) < 0.03
    # ground-clamp fix 2026-11-11: realized / beam 0.789 (was ~0.93, band 0.85..1.0; the mount disc used to
    # clamp 1.5 mm of each root blade and shorten it)
    assert 0.74 < ks[1] / k_beam < 0.84


def test_opt_in_compact_reducer_converges_across_three_levels():
    from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS, build_compact_reducer
    comp = build_compact_reducer(dict(DEFAULT_PARAMS))
    r = []
    for n in (2, 4, 8):
        v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
        r.append(v.realized_ratio_in_over_out_signed)
    # ground-clamp fix 2026-11-11: 208.8 / 206.3 / 211.7 at n = 2 / 4 / 8 (old band 215..235, converged ~221)
    # boundary-split fix 2026-11-11: 213.1 / 201.0 / 206.9 at n = 2 / 4 / 8 (the 2-across level is not a convergence
    # claim any more: 2 -> 4 moves 5.7 %; 4 -> 8 moves 2.9 %)
    assert all(195.0 < x < 220.0 for x in r)
    assert abs(r[1] / r[0] - 1.0) < 0.07 and abs(r[2] / r[1] - 1.0) < 0.05


# ------------------------------------------------------------------ ground clamp (2026-11-11)

def test_ground_nodes_exclude_flexure_material_at_a_hinge_root():
    """The lever's mount anchor sits at its hinge root; the plain 1.5 mm disc clamped most of the hinge
    (a hinge 0.8 mm wide, meshed finely). The ground set must hold no node strictly inside the hinge."""
    import shapely
    comp = _lever10()
    polygon, _ = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    mounts = [a for a in comp.anchors if a.role == "mount"]
    points, _conn, _ = rm._graded_mesh_with_retry(polygon, rm.FlexureMeshSpec(), [(a.x_mm, a.y_mm) for a in comp.anchors])
    idx, info = rf.ground_nodes(points, comp, mounts, polygon)
    F = rf._flexure_region(comp)
    assert F is not None
    assert not shapely.contains_xy(F, points[idx, 0], points[idx, 1]).any()
    assert any(v["flexure_excluded"] > 0 for v in info.values())
    assert all(v["ground"] >= rf.MIN_GROUND_NODES for v in info.values())


def test_ground_nodes_extend_to_nearest_non_flexure_nodes_when_the_disc_is_all_flexure(monkeypatch):
    comp = _lever10()
    polygon, _ = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    mounts = [a for a in comp.anchors if a.role == "mount"]
    points, _conn, _ = rm._graded_mesh_with_retry(polygon, rm.FlexureMeshSpec(), [(a.x_mm, a.y_mm) for a in comp.anchors])
    monkeypatch.setattr(rf, "_PATCH_RADIUS_MM", 0.05)          # a disc so small it holds almost no ground
    idx, info = rf.ground_nodes(points, comp, mounts, polygon)
    assert all(v["ground"] >= rf.MIN_GROUND_NODES for v in info.values())
    assert idx.size >= rf.MIN_GROUND_NODES


def test_converged_readout_reports_ground_node_counts():
    v = rf.verify_realized(_lever10(), "wire_edm", target_ratio=10.0)
    g = v.realized_readout_detail["ground_nodes"]
    assert g and all(k in next(iter(g.values())) for k in ("disc", "flexure_excluded", "ground", "extended"))


# ------------------------------------------------------------------ boundary discretisation (2026-11-11)

_THIN_GUIDE_PLATE_NOTE = """Defect (2026-11-11): gmsh meshed the long straight outline segments of some blades as ONE boundary
edge and ignored the size field there (6 of 8 blades of the run-11 S6 design got ~1 element across at
EVERY requested level, so the 8-vs-16 convergence check compared identical coarse meshes). The fix splits
the outline to the local target size before handing it to gmsh."""


def _guide_with_blades_that_reproduce_the_defect():
    """A long thin guide: 7.3 x 0.36 blades between a frame and a stage (the run-11 guide-blade geometry)."""
    from flexure_designer_gen3.builder.recipes import build_guide
    return build_guide({"blade_len_mm": 7.3, "blade_t_mm": 0.36, "span_mm": 20.0}, "y")


def test_every_flexure_gets_the_requested_elements_across_and_levels_differ():
    from flexure_designer_gen3.builder.fabrication import _root_features
    comp = _guide_with_blades_that_reproduce_the_defect()
    poly, reason = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None
    anchors = [(a.x_mm, a.y_mm) for a in comp.anchors]
    n_flexures = len(_root_features(comp))
    counts = {}
    for n in (8, 16):
        spec = rm.FlexureMeshSpec(elements_across=n)
        pts, conn, _ = rm._graded_mesh_with_retry(poly, spec, anchors)
        across = rm.flexure_elements_across(pts, conn, comp, poly)
        assert len(across) == n_flexures and all(x["elements_across"] is not None for x in across)
        t = min(x["thickness_mm"] for x in across)
        want = min(n, t / spec.min_size_mm)
        for x in across:
            assert x["elements_across"] >= rm.MESH_ACROSS_MIN_FRACTION * want, (n, x)
        counts[n] = len(pts)
    assert counts[8] != counts[16] and counts[16] > 1.5 * counts[8]


def test_converged_mode_reports_the_achieved_elements_across_and_fails_closed_when_short(monkeypatch):
    comp = _lever10()
    v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=4))
    m = v.realized_readout_detail["mesh"]
    assert m["min_flexure_elements_across"] >= rm.MESH_ACROSS_MIN_FRACTION * 4
    assert m["flexure_elements_across"]
    real = rm.flexure_elements_across

    def starved(points, conn, comp, polygon):
        out = real(points, conn, comp, polygon)
        for x in out:
            x["elements_across"] = 1.0
        return out

    monkeypatch.setattr(rm, "flexure_elements_across", starved)
    bad = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=4))
    assert bad.ok is False and bad.reason == rf.REASON_MESH_UNDER_RESOLVED
    assert bad.realized_readout_detail["mesh_under_resolved"]
