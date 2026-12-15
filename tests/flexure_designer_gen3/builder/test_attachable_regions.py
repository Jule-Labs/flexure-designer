import flexure_designer_gen3.builder  # noqa: F401  (side-effect: registers modules)
from dataclasses import replace
from flexure_designer_gen3.builder.registry import AttachableRegionSpec, ModuleCatalogEntry
from flexure_designer_gen3.builder.composition import (
    Composition, EnvelopeRect, ModuleInstance, _module_to_dict, _module_from_dict,
)


def test_attachable_region_spec_constructs_with_defaults():
    r = AttachableRegionSpec(
        id="output_lug",
        display_name="Output lug",
        region_geometry_model="notch_hinge.region.output_lug",
        rigid_body_ref="lug_b",
        connects_to_ports=("port_b",),
    )
    assert r.id == "output_lug"
    assert r.role_hint == "generic"               # default
    assert r.allowed_attachment_roles == ("mount", "input", "output")  # default


def test_module_catalog_entry_attachable_regions_default_empty():
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
    # fixed_guided_blade declares no regions -> default empty tuple.
    assert MODULE_REGISTRY["fixed_guided_blade"].attachable_regions == ()


def test_snap_point_region_id_round_trips():
    inst = ModuleInstance(
        instance_id="hinge", module_id="notch_hinge", x_mm=10.0, y_mm=20.0,
        extra_snap_points=({"id": "user_1", "local_x_mm": 1.0, "local_y_mm": 2.0,
                            "region_id": "output_lug"},),
    )
    round_tripped = _module_from_dict(_module_to_dict(inst))
    sp = round_tripped.extra_snap_points[0]
    assert sp["region_id"] == "output_lug"
    assert sp["id"] == "user_1" and sp["local_x_mm"] == 1.0 and sp["local_y_mm"] == 2.0


def test_legacy_snap_point_without_region_id_round_trips():
    # Back-compat: a rigid_island-style point with no region_id must survive.
    inst = ModuleInstance(
        instance_id="isl", module_id="rigid_island", x_mm=0.0, y_mm=0.0,
        extra_snap_points=({"id": "user_1", "local_x_mm": 3.0, "local_y_mm": 4.0},),
    )
    sp = _module_from_dict(_module_to_dict(inst)).extra_snap_points[0]
    assert "region_id" not in sp or sp["region_id"] is None
    assert sp["id"] == "user_1"


from flexure_designer_gen3.builder.connectivity import build_connectivity_graph


def _hinge_with_snap(region_id, sp_id):
    inst = ModuleInstance(
        instance_id="hinge", module_id="notch_hinge", x_mm=40.0, y_mm=40.0,
        extra_snap_points=({"id": sp_id, "local_x_mm": 2.0, "local_y_mm": 0.0,
                            "region_id": region_id},),
    )
    return Composition(envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0),
                       modules=(inst,))


def test_notch_hinge_declares_lug_regions():
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
    regions = {r.id: r for r in MODULE_REGISTRY["notch_hinge"].attachable_regions}
    assert set(regions) == {"input_lug", "output_lug"}
    assert regions["input_lug"].connects_to_ports == ("port_a",)
    assert regions["output_lug"].connects_to_ports == ("port_b",)
    assert regions["input_lug"].rigid_body_ref == "lug_a"
    assert regions["output_lug"].rigid_body_ref == "lug_b"


def test_output_lug_snap_point_reachable_from_port_b():
    g = build_connectivity_graph(_hinge_with_snap("output_lug", "out_1"))
    assert "hinge.out_1" in g.reachable_from({"hinge.port_b"})
    assert "hinge.port_b" in g.neighbors("hinge.out_1")


def test_input_lug_snap_point_does_not_short_to_output_lug():
    inst = ModuleInstance(
        instance_id="hinge", module_id="notch_hinge", x_mm=40.0, y_mm=40.0,
        extra_snap_points=(
            {"id": "in_1", "local_x_mm": -2.0, "local_y_mm": 0.0, "region_id": "input_lug"},
            {"id": "out_1", "local_x_mm": 2.0, "local_y_mm": 0.0, "region_id": "output_lug"},
        ),
    )
    comp = Composition(envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0), modules=(inst,))
    g = build_connectivity_graph(comp)
    in_neighbors = set(g.neighbors("hinge.in_1"))
    assert in_neighbors == {"hinge.port_a"}, in_neighbors
    assert "hinge.out_1" not in in_neighbors
    assert "hinge.port_b" not in in_neighbors


def test_rigid_island_legacy_snap_points_unchanged():
    inst = ModuleInstance(
        instance_id="isl", module_id="rigid_island", x_mm=40.0, y_mm=40.0,
        extra_snap_points=({"id": "u1", "local_x_mm": 5.0, "local_y_mm": 0.0},),
    )
    comp = Composition(envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0), modules=(inst,))
    g = build_connectivity_graph(comp)
    reach = g.reachable_from({"isl.u1"})
    for pid in ("port_n", "port_e", "port_s", "port_w"):
        assert f"isl.{pid}" in reach, pid


from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.registry import resolve_model


def _lower_hinge_with_snap(region_id, sp_id, lx, ly):
    inst = ModuleInstance(
        instance_id="hinge", module_id="notch_hinge", x_mm=40.0, y_mm=40.0,
        extra_snap_points=({"id": sp_id, "local_x_mm": lx, "local_y_mm": ly,
                            "region_id": region_id},),
    )
    comp = Composition(envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0), modules=(inst,))
    return lower_composition_to_model(comp)


def test_output_lug_snap_point_materializes_fe_node_on_lug_b():
    lowered = _lower_hinge_with_snap("output_lug", "out_1", 2.0, 0.0)
    model = lowered.model
    node_names = {n.name for n in model.nodes}
    assert "hinge::out_1" in node_names
    stubs = [e for e in model.elements if e.name == "hinge::spoke_out_1"]
    assert len(stubs) == 1, [e.name for e in model.elements]
    stub = stubs[0]
    assert {stub.node_a, stub.node_b} == {"hinge::b", "hinge::out_1"}, (stub.node_a, stub.node_b)
    assert stub.family == "rigid_stub"


def test_input_lug_snap_point_ties_to_lug_a_reference():
    lowered = _lower_hinge_with_snap("input_lug", "in_1", -2.0, 0.0)
    stub = next(e for e in lowered.model.elements if e.name == "hinge::spoke_in_1")
    assert {stub.node_a, stub.node_b} == {"hinge::a", "hinge::in_1"}


def test_same_region_binding_single_source_of_truth():
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
    region = next(r for r in MODULE_REGISTRY["notch_hinge"].attachable_regions
                  if r.id == "output_lug")
    poly = resolve_model(region.region_geometry_model)({})
    assert len(poly) >= 4
    assert region.connects_to_ports == ("port_b",)
    lowered = _lower_hinge_with_snap("output_lug", "out_1", 2.0, 0.0)
    stub = next(e for e in lowered.model.elements if e.name == "hinge::spoke_out_1")
    assert "hinge::b" in {stub.node_a, stub.node_b}


def test_unknown_region_id_is_rejected_not_silently_dropped():
    import pytest
    with pytest.raises((ValueError, KeyError)):
        _lower_hinge_with_snap("nonexistent_region", "bad_1", 2.0, 0.0)


# --- Task 4: rigid-stub V1 approximation guard (port <-> snap-point equivalence) ---
import math
from flexure_designer_gen3.builder import examples as ex
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.builder.modules import notch_hinge as _nh


def test_coincident_snap_point_reduces_to_port_b():
    # A snap point AT port_b's location must not change the FE model (coincidence
    # special-case binds the terminal directly to node "b") -> identical audit.
    base = ex.get_example("flexure_pivot")
    hinge = next(m for m in base.modules if m.instance_id == "hinge")
    _n0, _n1, _n2, n3 = _nh._key_points(hinge.parameters)         # port_b == n3 (local)
    hinge_b = replace(hinge, extra_snap_points=(
        {"id": "ulug", "local_x_mm": n3[0], "local_y_mm": n3[1], "region_id": "output_lug"},))
    comp_b = replace(base, modules=tuple(
        hinge_b if m.instance_id == "hinge" else m for m in base.modules))

    a_port, a_snap = audit_composition(base), audit_composition(comp_b)
    assert a_port.badge == a_snap.badge == "audit-valid", (a_port.badge, a_snap.badge)
    assert abs(a_port.coupled_signed_ratio - a_snap.coupled_signed_ratio) < 1e-9
    assert abs(a_port.max_combined_stress_mpa - a_snap.max_combined_stress_mpa) < 1e-6


def test_distinct_snap_point_rides_lug_b_rigidly():
    # A snap point partway out on Lug B (distinct from port_b, off the lug axis) must
    # move as a RIGID point on Lug B: same rotation as node "b", separation preserved.
    # This exercises the rigid-stub tie (the F3 concern).
    base = ex.get_example("flexure_pivot")
    hinge = next(m for m in base.modules if m.instance_id == "hinge")
    _n0, _n1, n2, n3 = _nh._key_points(hinge.parameters)
    lx, ly = (n2[0] + n3[0]) / 2.0, (n2[1] + n3[1]) / 2.0 + 1.0   # midway out + 1 mm off-axis
    hinge2 = replace(hinge, extra_snap_points=(
        {"id": "ulug", "local_x_mm": lx, "local_y_mm": ly, "region_id": "output_lug"},))
    comp = replace(base, modules=tuple(
        hinge2 if m.instance_id == "hinge" else m for m in base.modules))

    lowered = lower_composition_to_model(comp)
    res = solve_linear_frame(lowered.model, loads=lowered.base_loads,
                             fixed_dofs=lowered.fixed_dofs)
    disp, dm = res.displacements_mm, res.dof_map
    th_b = disp[dm["hinge::b"][2]]
    th_s = disp[dm["hinge::ulug"][2]]
    assert abs(th_b) > 1e-6, "mechanism did not move — test would be vacuous"
    assert abs(th_b - th_s) < 1e-4 * max(1.0, abs(th_b)), (th_b, th_s)   # rigid -> same rotation

    nb = next(n for n in lowered.model.nodes if n.name == "hinge::b")
    ns = next(n for n in lowered.model.nodes if n.name == "hinge::ulug")
    rest = math.hypot(nb.x_mm - ns.x_mm, nb.y_mm - ns.y_mm)
    bx, by = nb.x_mm + disp[dm["hinge::b"][0]], nb.y_mm + disp[dm["hinge::b"][1]]
    sx, sy = ns.x_mm + disp[dm["hinge::ulug"][0]], ns.y_mm + disp[dm["hinge::ulug"][1]]
    deformed = math.hypot(bx - sx, by - sy)
    assert abs(deformed - rest) < 1e-3 * max(1.0, rest), (rest, deformed)   # rigid -> preserved


def test_snap_point_spoke_is_intrinsically_rigid():
    # Reviewer F2: the displacement-based ride-rigidly test above is INSENSITIVE to spoke
    # softness — the 0.5mm notch dominates series compliance, so the spoke is barely loaded
    # and the test passes even with a 1000x-softer stub. Guard rigidity INTRINSICALLY: the
    # snap point's spoke must be built with the SAME rigid-stub section as the lug it ties
    # to. THIS would catch a regression to a compliant strut (the displacement test would not).
    lowered = _lower_hinge_with_snap("output_lug", "out_1", 2.0, 0.0)
    spoke = next(e for e in lowered.model.elements if e.name == "hinge::spoke_out_1")
    lugB = next(e for e in lowered.model.elements if e.name == "hinge::lugB")
    assert spoke.family == "rigid_stub"
    assert abs(spoke.area_mm2 - lugB.area_mm2) < 1e-9, (spoke.area_mm2, lugB.area_mm2)
    assert abs(spoke.inertia_mm4 - lugB.inertia_mm4) < 1e-9, (spoke.inertia_mm4, lugB.inertia_mm4)


def test_rigid_body_ref_drives_the_fe_binding():
    # Reviewer F1: rigid_body_ref must be load-bearing, not dead metadata. The region
    # declaration's rigid_body_ref AND the analysis attach handler both read the same
    # _REGION_BINDING map, so they cannot drift apart. Assert the link: output_lug's
    # rigid_body_ref is "lug_b" and a snap point on it lowers onto Lug B's node (::b).
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
    from flexure_designer_gen3.builder.modules.notch_hinge import _REGION_BINDING
    region = next(r for r in MODULE_REGISTRY["notch_hinge"].attachable_regions
                  if r.id == "output_lug")
    rbr, node_suffix = _REGION_BINDING["output_lug"]
    assert region.rigid_body_ref == rbr == "lug_b"            # declaration derives from the map
    lowered = _lower_hinge_with_snap("output_lug", "out_1", 2.0, 0.0)
    stub = next(e for e in lowered.model.elements if e.name == "hinge::spoke_out_1")
    assert f"hinge::{node_suffix}" in {stub.node_a, stub.node_b}   # handler binds via the same map


def test_rigid_island_connectivity_and_lowering_unchanged_with_region_declared():
    # rigid_island stays is_connector=True -> §1.5 owns its connectivity; declaring a
    # region must NOT change the graph or the lowered model for a legacy snap point.
    inst = ModuleInstance(
        instance_id="isl", module_id="rigid_island", x_mm=40.0, y_mm=40.0,
        extra_snap_points=({"id": "u1", "local_x_mm": 5.0, "local_y_mm": 0.0},),
    )
    comp = Composition(envelope=EnvelopeRect(width_mm=200.0, height_mm=200.0), modules=(inst,))
    g = build_connectivity_graph(comp)
    reach = g.reachable_from({"isl.u1"})
    assert all(f"isl.{p}" in reach for p in ("port_n", "port_e", "port_s", "port_w"))
    lowered = lower_composition_to_model(comp)
    assert "isl::u1" in {n.name for n in lowered.model.nodes}
    assert "isl::spoke_u1" in {e.name for e in lowered.model.elements}
