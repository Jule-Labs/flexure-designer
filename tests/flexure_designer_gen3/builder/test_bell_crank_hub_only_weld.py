"""Authoring-rule regression: bell_crank pivot blades weld to the HUB ONLY.

Background (2026-06-17): the default 4-blade bell_crank INTENDS every tangential
pivot blade to weld to the central hub only.  An earlier build placed redundant
``v_pivot`` / ``h_pivot`` snap points on arm_v / arm_h coincident with the
pivot0 / pivot3 guided ends AND let the arm geometry overlap those blades, so two
of the four blades fused into the arms — the "half the blades fused to the rigid
island" FDM-export symptom.  The fix pulls the arms back to abut the hub edge just
past the blade and drops the arm-side blade welds.

This test pins the hub-only contract GEOMETRICALLY (no FEA, cheap): each pivot
blade must overlap EXACTLY ONE rigid body — the hub — and have ZERO overlap with
either arm.  A future re-introduction of an arm-side blade weld (or an arm reshape
that re-covers a blade) re-creates the overlap and fails here.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.bell_crank import build_bell_crank
from flexure_designer_gen3.builder.render_members import render_members

# Solid-overlap epsilon (mm^2): below this is numerical touch, not a weld.
_OVERLAP_EPS_MM2 = 0.05


def _overlap_table():
    comp = build_bell_crank({})
    by = render_members(comp).by_id()
    blades = sorted(i for i in by if i.startswith("pivot"))
    rigids = ["hub", "arm_v", "arm_h"]
    table = {}
    for b in blades:
        bp = by[b].polygon
        table[b] = {r: bp.intersection(by[r].polygon).area for r in rigids}
    return table


def test_each_pivot_blade_welds_to_hub_only():
    table = _overlap_table()
    assert set(table) == {"pivot0", "pivot1", "pivot2", "pivot3"}, sorted(table)
    for blade, ov in table.items():
        # Welds to the hub (a real solid overlap).
        assert ov["hub"] > _OVERLAP_EPS_MM2, (
            f"{blade} must weld to the hub; hub overlap {ov['hub']:.4f} mm^2"
        )
        # Welds to NEITHER arm (the redundant-arm-weld regression).
        assert ov["arm_v"] <= _OVERLAP_EPS_MM2, (
            f"{blade} overlaps arm_v ({ov['arm_v']:.4f} mm^2) — blades must weld "
            f"to the HUB ONLY, not the arms (redundant-arm-weld regression)."
        )
        assert ov["arm_h"] <= _OVERLAP_EPS_MM2, (
            f"{blade} overlaps arm_h ({ov['arm_h']:.4f} mm^2) — blades must weld "
            f"to the HUB ONLY, not the arms (redundant-arm-weld regression)."
        )


def test_no_arm_side_blade_weld_snap_points():
    # The arm-side blade-weld snaps (v_pivot / h_pivot) must NOT exist in the
    # 4-blade build — their presence is what coincidentally double-welded the
    # blades to the arms.  (They remain LEGITIMATE only on the legacy 2-blade
    # path, which has no hub and welds the blades to the arms by design.)
    comp = build_bell_crank({})
    by_inst = {m.instance_id: m for m in comp.modules}
    for arm_id in ("arm_v", "arm_h"):
        snap_ids = {sp["id"] for sp in getattr(by_inst[arm_id], "extra_snap_points", ())}
        assert "v_pivot" not in snap_ids and "h_pivot" not in snap_ids, (
            f"{arm_id} still carries a redundant blade-weld snap {snap_ids} — "
            f"4-blade pivot blades must weld to the hub only."
        )
