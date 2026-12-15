"""Optional ground mode ``verify_realized(ground="frame_held")`` (converged mode only).

Run 11 (docs/experiments/artifacts/2026-11-10-design-agent-v0/pilot_runs/run11_S6_opus_s2) is the reference
case: the default mount discs fix the frame at the blade roots (ratio 113.7), holding the outer rim of the
frame instead reads 104.4.
"""
from __future__ import annotations

import importlib.util
import warnings
from pathlib import Path

import numpy as np
import pytest
import shapely

from flexure_designer_gen3.builder import realized_fea as rf
from flexure_designer_gen3.builder import realized_mesh as rm
from flexure_designer_gen3.builder import recipes

_REPO = Path(__file__).resolve().parents[3]
_RUN11 = _REPO / "docs/experiments/artifacts/2026-11-10-design-agent-v0/pilot_runs/run11_S6_opus_s2"


def _run11():
    f = _RUN11 / "submitted_design.py"
    if not f.exists():
        f = _RUN11 / "design.py"
    if not f.exists():
        pytest.skip("run11 artifact not available")
    spec = importlib.util.spec_from_file_location("d_run11_frame_held", f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.build()


def _lever():
    return recipes.build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5})


@pytest.fixture(scope="module")
def run11_pair():
    warnings.filterwarnings("ignore")
    comp = _run11()
    spec = rm.FlexureMeshSpec(elements_across=8.0)
    d = rf.verify_realized(comp, "wire_edm", flexure_mesh=spec)
    h = rf.verify_realized(comp, "wire_edm", flexure_mesh=spec, ground="frame_held")
    return comp, d, h


def test_default_ground_is_mount_discs_bit_identical():
    warnings.filterwarnings("ignore")
    spec = rm.FlexureMeshSpec(elements_across=4.0)
    a = rf.verify_realized(_lever(), "wire_edm", flexure_mesh=spec)
    b = rf.verify_realized(_lever(), "wire_edm", flexure_mesh=spec, ground="mount_discs")
    assert a.realized_ratio_in_over_out_signed == b.realized_ratio_in_over_out_signed
    assert a.reason == b.reason and a.ok == b.ok
    g = a.realized_readout_detail["ground"]
    assert g["mode"] == "mount_discs" and g["n_nodes"] > 0
    assert a.realized_readout_detail["ground_nodes"]            # existing detail still present


def test_unknown_ground_mode_raises():
    with pytest.raises(ValueError):
        rf.verify_realized(_lever(), "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=4.0), ground="nope")


@pytest.mark.slow
def test_run11_frame_held_ratio_is_lower_by_4_to_12_percent(run11_pair):
    _comp, d, h = run11_pair
    assert d.realized_ratio_in_over_out_signed and h.realized_ratio_in_over_out_signed, (d.reason, h.reason)
    drop = 1.0 - h.realized_ratio_in_over_out_signed / d.realized_ratio_in_over_out_signed
    assert 0.04 <= drop <= 0.12, drop
    gd = h.realized_readout_detail["ground"]
    assert gd["mode"] == "frame_held" and gd["n_nodes"] >= rf.MIN_GROUND_NODES
    assert gd["rim_mm"] == rm.FRAME_HELD_RIM_MM and gd["root_clearance_mm"] == rm.FRAME_HELD_ROOT_CLEARANCE_MM


@pytest.mark.slow
def test_run11_clamped_set_is_on_the_rim_and_clear_of_flexures(run11_pair):
    comp, _d, _h = run11_pair
    poly, _ = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    pts, conn, _s = rm._graded_mesh_with_retry(poly, rm.FlexureMeshSpec(elements_across=8.0),
                                               [(a.x_mm, a.y_mm) for a in comp.anchors])
    mounts = [a for a in comp.anchors if a.role == "mount"]
    idx, info = rm.frame_held_ground_nodes(pts, conn, comp, mounts, poly)
    assert len(idx) >= rf.MIN_GROUND_NODES, info
    F = rf._flexure_region(comp)
    P = shapely.points(pts[idx, 0], pts[idx, 1])
    assert not np.any(shapely.contains_xy(F, pts[idx, 0], pts[idx, 1]))          # no flexure node
    assert shapely.distance(F, P).min() >= rm.FRAME_HELD_ROOT_CLEARANCE_MM - 1e-9
    assert shapely.distance(poly.exterior, P).max() <= rm.FRAME_HELD_RIM_MM + 1e-9
    for a in comp.anchors:                                                         # never the input / output bodies
        if a.role in ("input", "output"):
            assert np.hypot(pts[idx, 0] - a.x_mm, pts[idx, 1] - a.y_mm).min() > 1.0


def test_frame_held_fails_closed_without_flexure_region(monkeypatch):
    monkeypatch.setattr(rf, "_flexure_region", lambda comp: None)
    comp = _lever()
    poly, _ = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    pts, conn, _s = rm._graded_mesh_with_retry(poly, rm.FlexureMeshSpec(elements_across=4.0),
                                               [(a.x_mm, a.y_mm) for a in comp.anchors])
    idx, info = rm.frame_held_ground_nodes(pts, conn, comp, [a for a in comp.anchors if a.role == "mount"], poly)
    assert len(idx) == 0 and info["unavailable"]
    v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=4.0),
                           ground="frame_held")
    assert v.ok is False and v.reason == rm.REASON_FRAME_HELD_UNAVAILABLE
    assert v.realized_ratio_in_over_out_signed is None
    assert v.realized_readout_detail["ground"]["unavailable"]


def test_frame_held_in_legacy_mode_fails_closed():
    v = rf.verify_realized(_lever(), "wire_edm", flexure_mesh=False, ground="frame_held")
    assert v.ok is False and v.reason == "frame_held_ground_unavailable"
