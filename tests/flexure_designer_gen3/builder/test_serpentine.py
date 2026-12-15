"""Regression test for the serpentine folded-beam flexure template.

Tests (all marked slow — realized FEA):

(a) Gate passes with zero failures (wire_edm process).
(b) verify_realized ok=True + dof_ok=True (the pair articulates cleanly).
(c) Straight-travel invariant: straightness uy/ux > 50 under unit y-load.
(d) Symmetry benefit: the pair is far straighter than the lone strand (pair >> lone).
(e) Example registration: get_example("serpentine") returns the correct composition.

Evidence source: docs/experiments/2026-06-17-serpentine-folded-beam.md
FE-smoke (scripts/experiments/serpentine_smoke.py): pair straightness ~238,
lone strand ~2.1, verify_realized ok=True dof_ok=True, gate zero failures.
"""
from __future__ import annotations

import numpy as np
import pytest

import flexure_designer_gen3.builder  # trigger module registration

from flexure_designer.analysis import _solve_plane_stress_full
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.modal_realized import (
    _DEFAULT_MATERIAL,
    _DEFAULT_MESH_SIZE,
    _acquire_manufacturable_geometry,
    _mesh_solid,
    _resolve_patch,
)
from flexure_designer_gen3.builder.realized_fea import verify_realized
from flexure_designer_gen3.builder.serpentine import (
    build_serpentine,
    build_serpentine_lone_strand,
)

pytestmark = pytest.mark.slow


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tip_compliance(comp, process: str = "wire_edm") -> dict:
    """Realized-FEA tip compliance under 1 N unit y-load.

    Returns dict with ok, tip_uy (mm/N), tip_ux (mm/N), straightness,
    and n_nodes.  Mirrors the smoke script's realized_tip_compliance().
    """
    mat = _DEFAULT_MATERIAL
    polygon, fail = _acquire_manufacturable_geometry(comp, process)
    if fail is not None or polygon is None:
        return {"ok": False, "reason": fail}
    points, triangles = _mesh_solid(polygon, _DEFAULT_MESH_SIZE)
    points = np.asarray(points, dtype=float)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(
        np.concatenate([_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts])
    )
    tip = next(a for a in comp.anchors if a.role == "output")
    tip_idx = _resolve_patch(points, tip.x_mm, tip.y_mm)
    res = _solve_plane_stress_full(
        polygon, mat,
        fixed_indices=mount_idx,
        loaded_indices=tip_idx,
        load_direction=(0.0, 1.0),
        load_total_n=1.0,
        points=points,
        triangles=triangles,
    )
    uy = float(np.mean(res["u"][2 * tip_idx + 1]))
    ux = float(np.mean(res["u"][2 * tip_idx]))
    return {
        "ok": True,
        "tip_uy": uy,
        "tip_ux": ux,
        "straightness": abs(uy) / (abs(ux) + 1e-12),
        "n_nodes": len(points),
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_serpentine_gate_passes():
    """(a) gate_manufacturability passes with zero failures for wire_edm."""
    comp = build_serpentine()
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert g.passed, (
        f"gate FAILED with {len(g.failures)} failure(s):\n"
        + "\n".join(f"  [{f.check_id}] {f.message}" for f in g.failures)
    )
    assert len(g.failures) == 0, f"Unexpected failures: {g.failures}"


def test_serpentine_verify_realized_articulates():
    """(b) verify_realized ok=True and dof_ok=True (articulating, not floppy)."""
    comp = build_serpentine()
    v = verify_realized(comp, "wire_edm")
    assert v.ok, f"verify_realized failed: {v.reason}"
    assert v.dof_ok, (
        "verify_realized dof_ok=False — pair is not articulating. "
        "This is the same failure the lone strand has; check shuttle connectivity."
    )


def test_serpentine_straight_travel():
    """(c) Straight-travel invariant: realized straightness uy/ux > 50.

    The threshold is a loose order-of-magnitude bound — the smoke measured
    ~238 and ~346 at different noise levels.  We pin >50 to avoid a brittle
    exact-value regression while still catching a regression to the lone-strand
    regime (~2.1).
    """
    comp = build_serpentine()
    c = _tip_compliance(comp)
    assert c["ok"], f"compliance solve failed: {c.get('reason')}"
    assert c["straightness"] > 50.0, (
        f"Straightness {c['straightness']:.1f} < 50 — pair is not straight-traveling. "
        f"tip_uy={c['tip_uy']:.3e}  tip_ux={c['tip_ux']:.3e}"
    )


def test_serpentine_pair_beats_lone_strand():
    """(d) Symmetric pair straightness >> lone strand straightness.

    The lone strand is a 1-DOF meander that moves diagonally (both x and y)
    under y-load — straightness ~2.  The symmetric pair cancels the parasitic x,
    yielding straightness ~238.  The pair must be at least 20× straighter.
    """
    pair = build_serpentine()
    lone = build_serpentine_lone_strand()

    c_pair = _tip_compliance(pair)
    c_lone = _tip_compliance(lone)

    assert c_pair["ok"], f"pair compliance failed: {c_pair.get('reason')}"
    assert c_lone["ok"], f"lone compliance failed: {c_lone.get('reason')}"

    ratio = c_pair["straightness"] / max(c_lone["straightness"], 1e-9)
    assert ratio > 20.0, (
        f"Pair/lone straightness ratio {ratio:.1f}× < 20× — symmetry benefit not evident. "
        f"pair={c_pair['straightness']:.1f}  lone={c_lone['straightness']:.1f}"
    )


def test_serpentine_lone_strand_does_not_articulate():
    """(f) Negative control (P2a): the LONE strand fails verify_realized with
    reason=not_articulating (dof_ok=False). This is the durable pin for the
    symmetry story — symmetry is what makes the pair articulate, and without it
    the meander is floppy in both axes."""
    lone = build_serpentine_lone_strand()
    v = verify_realized(lone, "wire_edm")
    assert not v.dof_ok, "lone strand unexpectedly articulates — symmetry story broken"
    assert v.reason == "not_articulating", f"expected not_articulating, got {v.reason}"


def test_serpentine_even_n_folds_raises():
    """(g) Contract (P1): even n_folds is structurally unsupported (tips point
    outward, shuttle would bury the strands) and MUST raise ValueError — never
    silently return an un-gate-able composition."""
    for nf in (2, 4):
        with pytest.raises(ValueError, match="ODD"):
            build_serpentine({"n_folds": nf})
    with pytest.raises(ValueError):
        build_serpentine({"n_folds": 0})


def test_serpentine_inverts_to_single_wire_edm_part():
    """(h) The default serpentine inverts to ONE connected wire-EDM Polygon (not a
    MultiPolygon with isolated frame slivers). pitch>=11 / the pitch=10+sep=18
    default keep the slot inversion connected — this pins the fabrication fix."""
    from flexure_designer_gen3.builder.fabrication import refine_for_wire_edm
    part = refine_for_wire_edm(build_serpentine())
    assert part.geom_type == "Polygon", (
        f"wire-EDM inversion produced {part.geom_type} (isolated frame slivers) — "
        "the meander pitch is too tight; the part is not one connected piece."
    )


def test_serpentine_example_registration():
    """(e) get_example('serpentine') returns the registered composition."""
    comp = get_example("serpentine")
    assert comp.label == "serpentine_pair_3fold"
    # Expect the 3 strands × 3 folds = 6 blades + 4 links + 1 shuttle = 11 modules.
    assert len(comp.modules) == 11, f"Expected 11 modules, got {len(comp.modules)}"
    ids = {m.instance_id for m in comp.modules}
    assert "shuttle" in ids
    # Both strand tip-blade last blades are in the module list.
    assert "ab2" in ids   # strand A last blade (3rd, index 2)
    assert "bb2" in ids   # strand B last blade
    # Mount anchors for both strand bases.
    mount_ids = {a.id for a in comp.anchors if a.role == "mount"}
    assert "baseA" in mount_ids
    assert "baseB" in mount_ids
