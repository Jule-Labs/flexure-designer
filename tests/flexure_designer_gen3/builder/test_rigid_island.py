"""Tests for the rigid_island primitive.

Pins:
1. Primitive is registered in MODULE_REGISTRY.
2. Exactly 4 ports with ids port_n, port_e, port_s, port_w.
3. No port is groundable.
4. All ports have role="output".
5. Port world positions at default params (width=30, height=20), world origin (0,0),
   rotation=0 match edge midpoints exactly: (0,10), (15,0), (0,-10), (-15,0).
6. Geometry outline is a single closed polygon (5 points: 4 corners + closing).
7. Kinematic returns output_displacement_mm=0; deformed_outline_local == rest outline.
8. Audit passes for default params; fails with an aspect-ratio issue for a sliver.
9. Compound-parallelogram composition (blade_lower + island + blade_upper) reaches
   preview-valid badge via the internal rigid-body connectivity edges that propagate
   input_set through the island.

Physical layout for test 9
---------------------------
All coords in mm, y-axis up.

  blade_lower: fixed_guided_blade at (15, 5), rotation_deg=90, length=20
    → fixed_end world = (15, 5)   [coincident with mount_anchor]
    → guided_end world = (15, 25) [coincident with island.port_s + input_anchor]

  rigid_island: centered at (15, 35), width=30, height=20
    → port_s world = (15, 25)   [coincident with blade_lower.guided_end]
    → port_n world = (15, 45)   [coincident with blade_upper.fixed_end]
    → port_e world = (30, 35)
    → port_w world = (0, 35)

  blade_upper: fixed_guided_blade at (15, 45), rotation_deg=90, length=20
    → fixed_end world = (15, 45)  [coincident with island.port_n]
    → guided_end world = (15, 65) [coincident with output_anchor]

Anchors:
  mount_anchor at (15, 5)   — blade_lower.fixed_end groundable here.
  input_anchor at (15, 25)  — coincident with blade_lower.guided_end AND island.port_s.
  output_anchor at (15, 65) — coincident with blade_upper.guided_end.

Internal rigid-body edges (added by build_connectivity_graph for is_connector=True
modules) propagate the input_set from island.port_s → island.port_n → blade_upper.
Result: all three modules have at least one port in input_set → no orphans → preview-valid.
"""
from __future__ import annotations

import math

import flexure_designer_gen3.builder as builder  # side-effect: registers all modules
from flexure_designer_gen3.builder import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.connectivity import build_connectivity_graph
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model


# ---------------------------------------------------------------------------
# 1. Registration
# ---------------------------------------------------------------------------

def test_rigid_island_registered():
    assert "rigid_island" in MODULE_REGISTRY


# ---------------------------------------------------------------------------
# 2. Port count and ids
# ---------------------------------------------------------------------------

def test_rigid_island_port_count_is_4():
    entry = MODULE_REGISTRY["rigid_island"]
    port_ids = sorted(p.id for p in entry.ports)
    assert len(entry.ports) == 4
    assert port_ids == ["port_e", "port_n", "port_s", "port_w"]


# ---------------------------------------------------------------------------
# 3. All ports are groundable (rigid_island can serve as a fixed frame)
# ---------------------------------------------------------------------------

def test_rigid_island_all_ports_groundable():
    """An island snapped to a mount anchor IS the frame. All ports are
    groundable so users can bolt the body to ground at any edge."""
    entry = MODULE_REGISTRY["rigid_island"]
    for port in entry.ports:
        assert port.groundable is True, (
            f"port {port.id!r} has groundable=False — rigid_island ports must "
            "be groundable so a user can bolt the frame to a mount anchor"
        )


# ---------------------------------------------------------------------------
# 4. All ports have role="output"
# ---------------------------------------------------------------------------

def test_rigid_island_all_ports_role_output():
    entry = MODULE_REGISTRY["rigid_island"]
    for port in entry.ports:
        assert port.role == "output", (
            f"port {port.id!r} has role={port.role!r}; expected 'output'"
        )


# ---------------------------------------------------------------------------
# 5. Port world positions at default params, world origin (0,0), rotation=0
# ---------------------------------------------------------------------------

def test_rigid_island_port_world_positions_default():
    """Default width=30, height=20; module origin at world (0,0), rotation=0.

    Local port positions (= world positions when no rotation/translation):
      port_n : (0,    +height/2) = (0,  10)
      port_e : (+width/2,  0)   = (15,  0)
      port_s : (0,    -height/2) = (0, -10)
      port_w : (-width/2,  0)   = (-15,  0)
    """
    params = {"width_mm": 30.0, "height_mm": 20.0}
    expected = {
        "port_n": (0.0, 10.0),
        "port_e": (15.0, 0.0),
        "port_s": (0.0, -10.0),
        "port_w": (-15.0, 0.0),
    }
    for port_id, (ex, ey) in expected.items():
        fn = resolve_model(f"rigid_island.port.{port_id[5:]}")  # strip "port_"
        lx, ly = fn(params)
        assert abs(lx - ex) < 1e-9, (
            f"port {port_id}: x={lx} expected {ex}"
        )
        assert abs(ly - ey) < 1e-9, (
            f"port {port_id}: y={ly} expected {ey}"
        )


# ---------------------------------------------------------------------------
# 6. Geometry outline
# ---------------------------------------------------------------------------

def test_rigid_island_geometry_outline():
    """Outline is a single closed polygon: 4 corners + 1 closing repeat = 5 points."""
    gfn = resolve_model("rigid_island.geometry")
    params = {"width_mm": 30.0, "height_mm": 20.0}
    result = gfn(params, world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0)

    assert "outline" in result
    assert "holes" in result
    assert result["holes"] == []
    assert len(result["outline"]) == 1, "Expected exactly one polygon ring"

    ring = result["outline"][0]
    assert len(ring) == 5, f"Expected 5 points (4 corners + close), got {len(ring)}"

    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    assert abs(min(xs) - (-15.0)) < 1e-9, f"Expected min x=-15, got {min(xs)}"
    assert abs(max(xs) - 15.0) < 1e-9, f"Expected max x=+15, got {max(xs)}"
    assert abs(min(ys) - (-10.0)) < 1e-9, f"Expected min y=-10, got {min(ys)}"
    assert abs(max(ys) - 10.0) < 1e-9, f"Expected max y=+10, got {max(ys)}"

    # Closing point matches first point.
    assert abs(ring[0][0] - ring[-1][0]) < 1e-9
    assert abs(ring[0][1] - ring[-1][1]) < 1e-9


# ---------------------------------------------------------------------------
# 7. Kinematic is rigid
# ---------------------------------------------------------------------------

def test_rigid_island_kinematic_is_rigid():
    """Kinematic returns output_displacement=0; deformed outline equals rest outline."""
    kfn = resolve_model("rigid_island.kinematic")
    params = {"width_mm": 30.0, "height_mm": 20.0}
    result = kfn(5.0, params)   # input_value=5 mm; should still be rigid

    assert result["output_displacement_mm"] == 0.0
    assert result["parasitic_x_mm"] == 0.0
    assert result["parasitic_y_mm"] == 0.0
    assert result["parasitic_tip_rad"] == 0.0

    deformed = result["deformed_outline_local"]
    assert len(deformed) == 1, "Expected one outline ring in deformed_outline_local"

    hw, hh = 15.0, 10.0
    rest_ring = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh)]
    for (dx, dy), (rx, ry) in zip(deformed[0], rest_ring):
        assert abs(dx - rx) < 1e-9
        assert abs(dy - ry) < 1e-9


# ---------------------------------------------------------------------------
# 8. Audit: passes for defaults, fails for slivers
# ---------------------------------------------------------------------------

def test_rigid_island_audit_passes_for_default_params():
    afn = resolve_model("rigid_island.audit")
    result = afn({"width_mm": 30.0, "height_mm": 20.0})
    assert result["available"] is True
    assert result["passed"] is True, f"Expected audit to pass, issues: {result['issues']}"
    assert result["issues"] == []


def test_rigid_island_audit_fails_for_sliver():
    """Aspect ratio > 20 should fail."""
    afn = resolve_model("rigid_island.audit")
    # width=100, height=4 → aspect = 25 > 20 → fail
    result = afn({"width_mm": 100.0, "height_mm": 4.0})
    assert result["available"] is True
    assert result["passed"] is False
    assert any("aspect" in issue.lower() or "ratio" in issue.lower()
               for issue in result["issues"]), (
        f"Expected aspect-ratio issue, got: {result['issues']}"
    )


# ---------------------------------------------------------------------------
# 9. Compound-parallelogram composition reaches preview-valid
# ---------------------------------------------------------------------------

def test_compound_parallelogram_composition_preview_valid():
    """A simple compound-parallelogram (blade + island + blade) reaches preview-valid.

    See module docstring for the full layout rationale.

    Internal rigid-body edges (step 1.5 in build_connectivity_graph) allow the
    connectivity BFS to propagate from island.port_s (coincident with input anchor)
    through the island's internal edges to island.port_n, and from there to
    blade_upper.fixed_end (coincident with island.port_n).

    Without those internal edges, blade_upper would be an orphan and the badge
    would demote to placement-only.
    """
    # Layout constants.
    BLADE_LEN = 20.0       # mm; blade length
    ISLAND_W = 30.0        # mm; island width
    ISLAND_H = 20.0        # mm; island height

    # World positions derived from layout (see module docstring).
    MOUNT_X, MOUNT_Y = 15.0, 5.0             # blade_lower fixed_end
    INPUT_X, INPUT_Y = 15.0, 25.0            # blade_lower guided_end = island.port_s
    ISLAND_X, ISLAND_Y = 15.0, 35.0          # island centre
    UPPER_FIXED_X, UPPER_FIXED_Y = 15.0, 45.0  # island.port_n = blade_upper fixed_end
    OUTPUT_X, OUTPUT_Y = 15.0, 65.0          # blade_upper guided_end

    # Verify port positions analytically before building the composition.
    island_params = {"width_mm": ISLAND_W, "height_mm": ISLAND_H}
    port_s_fn = resolve_model("rigid_island.port.s")
    port_n_fn = resolve_model("rigid_island.port.n")
    ls_x, ls_y = port_s_fn(island_params)
    ln_x, ln_y = port_n_fn(island_params)

    # At rotation=0, island centred at (ISLAND_X, ISLAND_Y):
    # port_s world = (ISLAND_X + ls_x, ISLAND_Y + ls_y)
    port_s_world = (ISLAND_X + ls_x, ISLAND_Y + ls_y)
    port_n_world = (ISLAND_X + ln_x, ISLAND_Y + ln_y)
    assert abs(port_s_world[0] - INPUT_X) < 1e-9, f"port_s x mismatch: {port_s_world}"
    assert abs(port_s_world[1] - INPUT_Y) < 1e-9, f"port_s y mismatch: {port_s_world}"
    assert abs(port_n_world[0] - UPPER_FIXED_X) < 1e-9, f"port_n x mismatch: {port_n_world}"
    assert abs(port_n_world[1] - UPPER_FIXED_Y) < 1e-9, f"port_n y mismatch: {port_n_world}"

    # Verify blade_lower guided_end world position (rotation=90, placed at MOUNT):
    # local guided_end = (BLADE_LEN, 0); after rotation=90: world = (MOUNT_X + 0, MOUNT_Y + BLADE_LEN)
    blade_guided_world = (MOUNT_X + math.cos(math.pi / 2) * BLADE_LEN,
                          MOUNT_Y + math.sin(math.pi / 2) * BLADE_LEN)
    assert abs(blade_guided_world[0] - INPUT_X) < 1e-6, f"guided_end x mismatch: {blade_guided_world}"
    assert abs(blade_guided_world[1] - INPUT_Y) < 1e-6, f"guided_end y mismatch: {blade_guided_world}"

    # Build the composition.
    blade_params = {
        "length_mm": BLADE_LEN,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 16,
    }
    comp = Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
        anchors=(
            Anchor(id="mount", role="mount", x_mm=MOUNT_X, y_mm=MOUNT_Y),
            Anchor(id="input", role="input",
                   x_mm=INPUT_X, y_mm=INPUT_Y,
                   force_n=1.0, max_stroke_mm=1.0),
            Anchor(id="output", role="output",
                   x_mm=OUTPUT_X, y_mm=OUTPUT_Y),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade_lower",
                module_id="fixed_guided_blade",
                x_mm=MOUNT_X, y_mm=MOUNT_Y,
                rotation_deg=90.0,
                parameters=blade_params,
            ),
            ModuleInstance(
                instance_id="island",
                module_id="rigid_island",
                x_mm=ISLAND_X, y_mm=ISLAND_Y,
                rotation_deg=0.0,
                parameters={"width_mm": ISLAND_W, "height_mm": ISLAND_H},
            ),
            ModuleInstance(
                instance_id="blade_upper",
                module_id="fixed_guided_blade",
                x_mm=UPPER_FIXED_X, y_mm=UPPER_FIXED_Y,
                rotation_deg=90.0,
                parameters=blade_params,
            ),
        ),
    )

    result = audit_composition(comp)
    # After the coupled solve lands, a fully connected composition reaches
    # "audit-valid" or "audit-failed" — not "preview-valid".
    # The key invariant here is that connectivity passed (no "placement-only"
    # or "failed" badge), confirming internal rigid-body edges allowed the BFS
    # to propagate through the island to blade_upper.
    assert result.badge in ("audit-valid", "audit-failed"), (
        f"Expected audit-valid or audit-failed (not placement-only/failed) for "
        f"compound-parallelogram composition — connectivity must be satisfied. "
        f"got badge={result.badge!r}\n"
        f"  composition_issues: {list(result.composition_issues)}\n"
        f"  composition_warnings: {list(result.composition_warnings)}\n"
        f"  per_module statuses: "
        + str([(m.instance_id, m.status, list(m.issues)) for m in result.per_module])
    )


# ---------------------------------------------------------------------------
# 10. Extra snap point round-trip through composition serialization
# ---------------------------------------------------------------------------

def test_extra_snap_points_round_trip_through_composition():
    """Extra snap points survive dict → composition_from_dict → composition_to_dict → back."""
    extra_sp = [
        {"id": "user_1", "local_x_mm": 5.0, "local_y_mm": -10.0},
        {"id": "user_2", "local_x_mm": -15.0, "local_y_mm": 3.5},
    ]
    inst = ModuleInstance(
        instance_id="island_1",
        module_id="rigid_island",
        x_mm=50.0,
        y_mm=60.0,
        parameters={"width_mm": 30.0, "height_mm": 20.0},
        extra_snap_points=tuple(dict(sp) for sp in extra_sp),
    )
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0),
        modules=(inst,),
    )

    # Round-trip: composition → dict → composition → dict.
    d = composition_to_dict(comp)
    comp2 = composition_from_dict(d)
    d2 = composition_to_dict(comp2)

    # Verify round-tripped extra_snap_points on the module.
    assert len(comp2.modules) == 1
    inst2 = comp2.modules[0]
    assert len(inst2.extra_snap_points) == 2, (
        f"Expected 2 extra snap points after round-trip, got {len(inst2.extra_snap_points)}"
    )
    for orig, rt in zip(extra_sp, inst2.extra_snap_points):
        assert rt["id"] == orig["id"], f"id mismatch: {rt['id']} vs {orig['id']}"
        assert abs(rt["local_x_mm"] - orig["local_x_mm"]) < 1e-9
        assert abs(rt["local_y_mm"] - orig["local_y_mm"]) < 1e-9

    # Also verify in the re-serialized dict.
    module_dicts = d2["modules"]
    assert len(module_dicts) == 1
    esp_dicts = module_dicts[0]["extra_snap_points"]
    assert len(esp_dicts) == 2
    assert esp_dicts[0]["id"] == "user_1"
    assert abs(esp_dicts[0]["local_x_mm"] - 5.0) < 1e-9
    assert esp_dicts[1]["id"] == "user_2"
    assert abs(esp_dicts[1]["local_y_mm"] - 3.5) < 1e-9


# ---------------------------------------------------------------------------
# 11. Extra snap points appear in connectivity graph with correct world coords
# ---------------------------------------------------------------------------

def test_extra_snap_points_appear_in_connectivity_graph():
    """Extra snap points on a rigid_island appear in graph.nodes with correct world coords.

    Layout: island centred at (50, 60), rotation=0.
      user_1 at local (5, -10) → world (55, 50)
      user_2 at local (-15, 3.5) → world (35, 63.5)
    """
    inst = ModuleInstance(
        instance_id="island_1",
        module_id="rigid_island",
        x_mm=50.0,
        y_mm=60.0,
        rotation_deg=0.0,
        parameters={"width_mm": 30.0, "height_mm": 20.0},
        extra_snap_points=(
            {"id": "user_1", "local_x_mm": 5.0, "local_y_mm": -10.0},
            {"id": "user_2", "local_x_mm": -15.0, "local_y_mm": 3.5},
        ),
    )
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0),
        modules=(inst,),
    )
    graph = build_connectivity_graph(comp)

    ref1 = "island_1.user_1"
    ref2 = "island_1.user_2"

    assert ref1 in graph.nodes, f"Expected {ref1!r} in graph.nodes; keys={sorted(graph.nodes)}"
    assert ref2 in graph.nodes, f"Expected {ref2!r} in graph.nodes; keys={sorted(graph.nodes)}"

    wx1, wy1 = graph.nodes[ref1]
    assert abs(wx1 - 55.0) < 1e-9, f"user_1 world_x expected 55.0, got {wx1}"
    assert abs(wy1 - 50.0) < 1e-9, f"user_1 world_y expected 50.0, got {wy1}"

    wx2, wy2 = graph.nodes[ref2]
    assert abs(wx2 - 35.0) < 1e-9, f"user_2 world_x expected 35.0, got {wx2}"
    assert abs(wy2 - 63.5) < 1e-9, f"user_2 world_y expected 63.5, got {wy2}"

    # The extra refs must be internally connected to the island's catalog ports
    # (is_connector=True rigid-body edges).
    # So ref1 and ref2 should both be reachable from any catalog port via edges.
    catalog_ref = "island_1.port_n"
    assert catalog_ref in graph.nodes
    # Check that there is an edge between catalog_ref and ref1.
    pairs = {(min(a, b), max(a, b)) for a, b in graph.edges}
    assert (min(catalog_ref, ref1), max(catalog_ref, ref1)) in pairs, (
        f"Expected an internal rigid-body edge between {catalog_ref!r} and {ref1!r}"
    )


# ---------------------------------------------------------------------------
# 12. Extra snap point is groundable via mount anchor
# ---------------------------------------------------------------------------

def test_extra_snap_point_groundable():
    """A blade's fixed_end snapped to an extra snap point on a grounded rigid_island
    makes the blade part of the groundable set.

    Layout:
      mount_anchor at (55, 50) — will coincide with island_1.user_1
      island_1: centred at (50, 60), user_1 at local (5, -10) → world (55, 50)
      blade_1: fixed_guided_blade at (55, 50), rotation=90, length=20
        fixed_end at (55, 50) — coincident with mount_anchor AND island_1.user_1
        guided_end at (55, 70)
      input_anchor at (55, 70) — coincident with blade_1.guided_end
      output_anchor at (55, 70) — same position (simplest possible composition)
    """
    island_inst = ModuleInstance(
        instance_id="island_1",
        module_id="rigid_island",
        x_mm=50.0,
        y_mm=60.0,
        rotation_deg=0.0,
        parameters={"width_mm": 30.0, "height_mm": 20.0},
        extra_snap_points=(
            {"id": "user_1", "local_x_mm": 5.0, "local_y_mm": -10.0},  # world (55,50)
        ),
    )
    blade_params = {
        "length_mm": 20.0,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 16,
    }
    blade_inst = ModuleInstance(
        instance_id="blade_1",
        module_id="fixed_guided_blade",
        x_mm=55.0,
        y_mm=50.0,
        rotation_deg=90.0,
        parameters=blade_params,
    )
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0),
        anchors=(
            Anchor(id="mount", role="mount", x_mm=55.0, y_mm=50.0),
            Anchor(id="input", role="input", x_mm=55.0, y_mm=70.0,
                   force_n=1.0, max_stroke_mm=1.0),
            Anchor(id="output", role="output", x_mm=55.0, y_mm=70.0),
        ),
        modules=(island_inst, blade_inst),
    )
    graph = build_connectivity_graph(comp)

    # The extra snap point ref must be in the groundable_set (reachable from mount).
    esp_ref = "island_1.user_1"
    assert esp_ref in graph.groundable_set, (
        f"Expected {esp_ref!r} in groundable_set. "
        f"groundable_set={sorted(graph.groundable_set)}"
    )
    # The blade's fixed_end must also be groundable (coincident with mount + user_1).
    fe_ref = "blade_1.fixed_end"
    assert fe_ref in graph.groundable_set, (
        f"Expected blade_1.fixed_end in groundable_set. "
        f"groundable_set={sorted(graph.groundable_set)}"
    )


# ---------------------------------------------------------------------------
# 13. Extra snap point appears in prbm /api/builder/prbm port_positions
# ---------------------------------------------------------------------------

def test_extra_snap_point_serializes_to_prbm_port_positions():
    """POST to /api/builder/prbm returns extra snap point in per_module port_positions.

    We invoke the server endpoint via FastAPI's TestClient.
    """
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        import pytest
        pytest.skip("fastapi[testclient] not installed; skipping HTTP test")

    # Import server lazily (heavy imports).
    import flexure_designer_gen3.server as srv

    client = TestClient(srv.app)

    composition = {
        "envelope": {"width_mm": 200.0, "height_mm": 200.0},
        "anchors": [
            {"id": "mount", "role": "mount", "x_mm": 0.0, "y_mm": 0.0,
             "force_n": 0.0, "force_axis": "y", "max_stroke_mm": 0.0,
             "motion_axis": "y", "parasitic_budget_mm": 0.0, "pin_dofs": ["x","y","rz"]},
            {"id": "input", "role": "input", "x_mm": 0.0, "y_mm": 0.0,
             "force_n": 1.0, "force_axis": "y", "max_stroke_mm": 1.0,
             "motion_axis": "y", "parasitic_budget_mm": 0.0, "pin_dofs": []},
            {"id": "output", "role": "output", "x_mm": 50.0, "y_mm": 0.0,
             "force_n": 0.0, "force_axis": "y", "max_stroke_mm": 0.0,
             "motion_axis": "y", "parasitic_budget_mm": 0.05, "pin_dofs": []},
        ],
        "modules": [
            {
                "instance_id": "island_1",
                "module_id": "rigid_island",
                "x_mm": 50.0,
                "y_mm": 60.0,
                "rotation_deg": 0.0,
                "parameters": {"width_mm": 30.0, "height_mm": 20.0},
                "sign_flip": False,
                "label": None,
                "extra_snap_points": [
                    {"id": "user_1", "local_x_mm": 5.0, "local_y_mm": -10.0},
                ],
            }
        ],
        "connections": [],
        "label": "",
        "snap_tolerance_mm": 0.5,
        "input_stroke_tolerance_frac": 0.05,
    }

    resp = client.post("/api/builder/prbm", json={
        "composition": composition,
        "input_stroke_mm": 0.0,
    })
    assert resp.status_code == 200, f"PRBM returned {resp.status_code}: {resp.text}"
    data = resp.json()

    # Find the per_module entry for island_1.
    island_entry = next(
        (pm for pm in data.get("per_module", []) if pm["instance_id"] == "island_1"),
        None,
    )
    assert island_entry is not None, "island_1 not found in per_module"

    port_positions = island_entry.get("port_positions", [])
    extra_ports = [pp for pp in port_positions if pp.get("is_extra") is True]
    assert len(extra_ports) == 1, (
        f"Expected 1 extra port in port_positions, got {len(extra_ports)}. "
        f"All port_ids: {[pp['port_id'] for pp in port_positions]}"
    )
    ep = extra_ports[0]
    assert ep["port_id"] == "user_1"
    # world coords: island at (50, 60), rotation=0, local (5, -10) → world (55, 50)
    assert abs(ep["world_x_mm"] - 55.0) < 1e-6, f"world_x expected 55.0, got {ep['world_x_mm']}"
    assert abs(ep["world_y_mm"] - 50.0) < 1e-6, f"world_y expected 50.0, got {ep['world_y_mm']}"
