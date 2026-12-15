import math

import flexure_designer_gen3.builder  # noqa: F401 — ensures all modules are registered
from flexure_designer_gen3.builder import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.connectivity import build_connectivity_graph
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


def test_rigid_link_fragment_one_stub_two_terminals():
    analysis = resolve_model("rigid_link_straight.analysis")
    frag = analysis({"length_mm": 30.0, "link_width_mm": 4.0},
                    world_x_mm=10.0, world_y_mm=5.0, rotation_deg=0.0,
                    instance_id="L1")
    assert len(frag.elements) == 1
    assert frag.elements[0].family == "rigid_stub"
    assert len(frag.nodes) == 2
    terms = {t.port_id: t for t in frag.port_terminals}
    assert math.isclose(terms["in"].world_x_mm, 10.0)
    assert math.isclose(terms["in"].world_y_mm, 5.0)
    assert math.isclose(terms["out"].world_x_mm, 40.0)
    assert math.isclose(terms["out"].world_y_mm, 5.0)
    assert all(n.name.startswith("L1::") for n in frag.nodes)


def test_rigid_link_fragment_respects_rotation():
    analysis = resolve_model("rigid_link_straight.analysis")
    frag = analysis({"length_mm": 30.0, "link_width_mm": 4.0},
                    world_x_mm=0.0, world_y_mm=0.0, rotation_deg=90.0,
                    instance_id="L1")
    terms = {t.port_id: t for t in frag.port_terminals}
    assert abs(terms["out"].world_x_mm - 0.0) < 1e-9
    assert abs(terms["out"].world_y_mm - 30.0) < 1e-9


# ---------------------------------------------------------------------------
# Extra snap points — analysis model
# ---------------------------------------------------------------------------

def test_rigid_link_extra_snap_emits_spoke_and_terminal():
    """An extra snap point on a rigid_link_straight produces an additional
    rigid-stub spoke element and a PortTerminal with the snap id."""
    analysis = resolve_model("rigid_link_straight.analysis")
    # Link at world origin, rotation=0, length=20; snap at local (8, 0).
    frag = analysis(
        {"length_mm": 20.0, "link_width_mm": 4.0},
        world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0,
        instance_id="RL",
        extra_snap_points=({"id": "sp1", "local_x_mm": 8.0, "local_y_mm": 0.0},),
    )
    # 2 base nodes (in, out) + 1 snap node
    assert len(frag.nodes) == 3, f"Expected 3 nodes, got {len(frag.nodes)}"
    # 1 main link element + 1 spoke
    assert len(frag.elements) == 2, f"Expected 2 elements, got {len(frag.elements)}"
    spoke_names = [e.name for e in frag.elements if "spoke" in e.name]
    assert "RL::spoke_sp1" in spoke_names, f"Expected spoke_sp1, got {spoke_names}"
    # PortTerminal for sp1 at world (8, 0)
    terms = {t.port_id: t for t in frag.port_terminals}
    assert "sp1" in terms, f"Expected sp1 terminal; got {sorted(terms)}"
    assert abs(terms["sp1"].world_x_mm - 8.0) < 1e-9
    assert abs(terms["sp1"].world_y_mm - 0.0) < 1e-9


def test_rigid_link_extra_snap_at_in_binds_directly_no_spoke():
    """A snap point coincident with the 'in' node must NOT emit a zero-length spoke."""
    analysis = resolve_model("rigid_link_straight.analysis")
    frag = analysis(
        {"length_mm": 20.0, "link_width_mm": 4.0},
        world_x_mm=5.0, world_y_mm=3.0, rotation_deg=0.0,
        instance_id="RL",
        extra_snap_points=({"id": "at_in", "local_x_mm": 0.0, "local_y_mm": 0.0},),
    )
    # No extra node (snap bound directly to in node)
    assert len(frag.nodes) == 2, f"Expected 2 nodes, got {len(frag.nodes)}"
    # No spoke element
    spoke_names = [e.name for e in frag.elements if "spoke" in e.name]
    assert not spoke_names, f"Expected no spoke for at-in snap, got {spoke_names}"
    terms = {t.port_id: t for t in frag.port_terminals}
    assert "at_in" in terms
    # Terminal world position matches the 'in' port
    assert abs(terms["at_in"].world_x_mm - terms["in"].world_x_mm) < 1e-9
    assert abs(terms["at_in"].world_y_mm - terms["in"].world_y_mm) < 1e-9


# ---------------------------------------------------------------------------
# Extra snap points — catalog: attachable_regions
# ---------------------------------------------------------------------------

def test_rigid_link_has_attachable_region_body():
    """rigid_link_straight catalog entry declares exactly one attachable region
    with id='body' and a resolvable region_geometry_model."""
    entry = MODULE_REGISTRY["rigid_link_straight"]
    assert entry.attachable_regions, "Expected at least one attachable region"
    region_ids = [r.id for r in entry.attachable_regions]
    assert "body" in region_ids, f"Expected 'body' region; got {region_ids}"
    body_region = next(r for r in entry.attachable_regions if r.id == "body")
    # Model key must resolve without error
    region_fn = resolve_model(body_region.region_geometry_model)
    assert callable(region_fn), "region_geometry_model must resolve to a callable"
    # connects_to_ports must include both catalog ports
    assert "in" in body_region.connects_to_ports
    assert "out" in body_region.connects_to_ports


def test_rigid_link_region_body_polygon_default_params():
    """The body region polygon covers the link rectangle in local coords.

    Local frame: origin at 'in' port (0, 0), +x toward 'out' port.
    Default params: length=30, width=4 → half_w=2.
    Polygon should be a closed ring spanning x ∈ [0, 30], y ∈ [-2, +2].
    """
    region_fn = resolve_model("rigid_link_straight.region.body")
    poly = region_fn({"length_mm": 30.0, "link_width_mm": 4.0})
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    assert abs(min(xs) - 0.0) < 1e-9, f"Expected min x=0, got {min(xs)}"
    assert abs(max(xs) - 30.0) < 1e-9, f"Expected max x=30, got {max(xs)}"
    assert abs(min(ys) - (-2.0)) < 1e-9, f"Expected min y=-2, got {min(ys)}"
    assert abs(max(ys) - 2.0) < 1e-9, f"Expected max y=+2, got {max(ys)}"
    # Closed ring: first == last
    assert abs(poly[0][0] - poly[-1][0]) < 1e-9
    assert abs(poly[0][1] - poly[-1][1]) < 1e-9


def test_rigid_link_region_body_respects_params():
    """Region polygon adapts to custom length and width."""
    region_fn = resolve_model("rigid_link_straight.region.body")
    poly = region_fn({"length_mm": 50.0, "link_width_mm": 6.0})
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    assert abs(max(xs) - 50.0) < 1e-9
    assert abs(min(ys) - (-3.0)) < 1e-9
    assert abs(max(ys) - 3.0) < 1e-9


# ---------------------------------------------------------------------------
# Extra snap points — connectivity graph edge
# ---------------------------------------------------------------------------

def test_rigid_link_extra_snap_connectivity_edge():
    """A rigid_link_straight with one extra snap point + a fixed_guided_blade
    whose fixed_end coincides with that snap point produces a connectivity-graph
    edge between the snap-point ref and the blade fixed_end ref.

    Layout (all coords in mm):
      link: placed at (0, 20), length=20, rotation=0
        in-port  world = (0,  20)   [coincident with mount anchor]
        out-port world = (20, 20)
        snap sp1 at local (10, 0) → world (10, 20)
      blade: placed at (10, 20), rotation=90, length=10
        fixed_end world = (10, 20)   [coincident with link.sp1]
        guided_end world = (10, 30)  [coincident with output anchor]
      Anchors:
        mount at (0, 20) — grounding the link's 'in' port
        input at (0, 20) — drive anchor (same location for simplicity)
        output at (10, 30)
    """
    link = ModuleInstance(
        instance_id="lnk",
        module_id="rigid_link_straight",
        x_mm=0.0, y_mm=20.0,
        rotation_deg=0.0,
        parameters={"length_mm": 20.0, "link_width_mm": 4.0},
        extra_snap_points=({"id": "sp1", "local_x_mm": 10.0, "local_y_mm": 0.0},),
    )
    blade = ModuleInstance(
        instance_id="blade",
        module_id="fixed_guided_blade",
        x_mm=10.0, y_mm=20.0,
        rotation_deg=90.0,
        parameters={
            "length_mm": 10.0,
            "thickness_mm": 0.5,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 8,
        },
    )
    comp = Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
        anchors=(
            Anchor("mount", "mount", x_mm=0.0, y_mm=20.0),
            Anchor("input", "input", x_mm=0.0, y_mm=20.0,
                   force_n=1.0, max_stroke_mm=0.1, force_axis="y"),
            Anchor("output", "output", x_mm=10.0, y_mm=30.0, motion_axis="y"),
        ),
        modules=(link, blade),
    )
    graph = build_connectivity_graph(comp)

    sp_ref = "lnk.sp1"
    fe_ref = "blade.fixed_end"

    assert sp_ref in graph.nodes, (
        f"Extra snap point ref {sp_ref!r} not in graph.nodes; "
        f"keys={sorted(graph.nodes)}"
    )
    assert fe_ref in graph.nodes, (
        f"blade fixed_end ref {fe_ref!r} not in graph.nodes; "
        f"keys={sorted(graph.nodes)}"
    )

    # The snap point and the blade's fixed_end are coincident → geometric edge.
    pairs = {(min(a, b), max(a, b)) for a, b in graph.edges}
    expected_pair = (min(sp_ref, fe_ref), max(sp_ref, fe_ref))
    assert expected_pair in pairs, (
        f"Expected coincidence edge between {sp_ref!r} and {fe_ref!r}; "
        f"edges involving sp_ref: "
        f"{[e for e in graph.edges if sp_ref in e]}"
    )


# ---------------------------------------------------------------------------
# Extra snap points — lower + solve without errors
# ---------------------------------------------------------------------------

def test_rigid_link_snap_point_lower_and_solve():
    """A rigid_link_straight with an extra snap point + a blade attached there
    lowers cleanly and the solver converges, with the blade root riding on the link.

    This mirrors test_rigid_link_hosts_a_snap_point in test_nesting.py but is
    self-contained in this file to pin the rigid_link_straight contract directly.

    Layout:
      drv blade: drives the link's 'in' port upward (y-axis)
      link: length=10, snap at local (5, 0)
      inner blade: root at the snap point, hangs perpendicular
    """
    drv = ModuleInstance(
        instance_id="drv", module_id="fixed_guided_blade",
        x_mm=0.0, y_mm=20.0, rotation_deg=0.0,
        parameters={"length_mm": 20.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    link = ModuleInstance(
        instance_id="lnk", module_id="rigid_link_straight",
        x_mm=20.0, y_mm=20.0, rotation_deg=0.0,
        parameters={"length_mm": 10.0, "link_width_mm": 4.0},
        extra_snap_points=({"id": "sp1", "local_x_mm": 5.0, "local_y_mm": 0.0},),
    )
    inner = ModuleInstance(
        instance_id="inner", module_id="fixed_guided_blade",
        x_mm=25.0, y_mm=20.0, rotation_deg=90.0,
        parameters={"length_mm": 8.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    comp = Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(
            Anchor("base", "mount", 0.0, 20.0),
            Anchor("drive", "input", 20.0, 20.0,
                   force_n=1.0, max_stroke_mm=0.1, force_axis="y"),
            Anchor("readout", "output", 25.0, 20.0, motion_axis="y"),
        ),
        modules=(drv, link, inner),
    )
    lo = lower_composition_to_model(comp)
    # The spoke must be present in the lowered model.
    assert "lnk::spoke_sp1" in [e.name for e in lo.model.elements], (
        "Expected lnk::spoke_sp1 in lowered model elements"
    )
    # Solve must not raise.
    res = solve_linear_frame(
        lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    # The inner blade's root should have moved (riding on the link).
    root_y = res.displacements_mm[res.dof_map["inner::n0"][1]]
    assert abs(root_y) > 1e-9, (
        f"Inner blade root should move with the link; got root_y={root_y}"
    )
