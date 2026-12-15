"""Nesting foundation: an inner module grounds to another module's moving BODY
(not world) by binding its root to a rigid_island extra_snap_point.

"Ground to a body" needs no new physics — the lowering merge is purely
geometric and a node is pinned only by a mount anchor. The one enabler is that
rigid_island now turns each user-defined extra_snap_point into a real FE attach
node (a hub spoke), so a port can bind anywhere on the body. This is the basis
for the NEST operator (compound parallelogram = a parallelogram nested in a
parallelogram).
"""
from dataclasses import replace

import flexure_designer_gen3.builder  # noqa: F401 — registration
from flexure_designer_gen3.builder.composition import ModuleInstance
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


def _x(res, node):
    return res.displacements_mm[res.dof_map[node][0]]


def test_blade_bound_to_island_snap_point_rides_on_the_body():
    """A blade whose root binds to a rigid_island extra_snap_point (no mount
    there) rides on the moving island — proving the snap point is a real FE
    attach node and that grounding-to-a-body works through the coupled solve."""
    comp = get_example("parallel_guide")
    # Give the moving_stage a snap point at world (15,30) = local (-5,5) from its
    # centre (20,25), then bind an inner blade's root there with NO mount.
    mods = tuple(
        replace(m, extra_snap_points=({"id": "sp1", "local_x_mm": -5.0, "local_y_mm": 5.0},))
        if m.instance_id == "moving_stage" else m
        for m in comp.modules
    )
    inner = ModuleInstance(
        instance_id="inner", module_id="fixed_guided_blade",
        x_mm=15.0, y_mm=30.0, rotation_deg=90.0,
        parameters={"length_mm": 10.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    nested = replace(comp, modules=mods + (inner,))

    # Lowering raises if the model is disconnected — so a clean lower already
    # proves the snap point created a node the inner root could merge with.
    lo = lower_composition_to_model(nested)
    elem_names = [e.name for e in lo.model.elements]
    assert "moving_stage::spoke_sp1" in elem_names, (
        f"snap point should emit a rigid hub spoke; elements={elem_names}"
    )

    res = solve_linear_frame(
        lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    stage = _x(res, "moving_stage::hub")
    root = _x(res, "inner::n0")  # merged survivor of inner::n0 + moving_stage::sp1
    assert abs(stage) > 1e-9, "stage should move under the input load"
    assert abs(root / stage - 1.0) < 0.02, (
        f"inner root should ride on the moving body, ratio={root / stage:.4f}"
    )


def test_extra_snap_points_are_opt_in():
    """A rigid_island with no snap points emits no extra attach nodes — the
    feature is purely additive (regression guard for the 4-port baseline)."""
    comp = get_example("parallel_guide")
    lo = lower_composition_to_model(comp)
    spoke_elems = [e.name for e in lo.model.elements if e.name.startswith("moving_stage::spoke_")]
    # Exactly the 4 built-in port spokes, no user spokes.
    assert sorted(spoke_elems) == [
        "moving_stage::spoke_port_e", "moving_stage::spoke_port_n",
        "moving_stage::spoke_port_s", "moving_stage::spoke_port_w",
    ], spoke_elems


def test_lever_hosts_a_snap_point():
    """A blade root bound to a lever extra_snap_point rides on the (moving) lever arm."""
    from flexure_designer_gen3.builder.recipes import build_lever
    comp = build_lever({"input_arm_mm": 8.0, "output_arm_mm": 24.0,
                        "hinge_len_mm": 4.0, "hinge_t_mm": 0.5})
    # snap on the output arm: local (12,4) at lever (px=20,py=10) -> world (32,14)
    mods = tuple(replace(m, extra_snap_points=({"id": "sp1", "local_x_mm": 12.0, "local_y_mm": 4.0},))
                 if m.instance_id == "lever" else m for m in comp.modules)
    inner = ModuleInstance(instance_id="inner", module_id="fixed_guided_blade",
                           x_mm=32.0, y_mm=14.0, rotation_deg=90.0,
                           parameters={"length_mm": 10.0, "thickness_mm": 0.5,
                                       "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    nested = replace(comp, modules=mods + (inner,))
    lo = lower_composition_to_model(nested)
    assert "lever::spoke_sp1" in [e.name for e in lo.model.elements]
    res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                             moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
    root = res.displacements_mm[res.dof_map["inner::n0"][1]]  # y
    assert abs(root) > 1e-9, "inner root should ride on the moving lever arm"


def test_rigid_link_hosts_a_snap_point():
    """A blade root bound to a rigid_link extra_snap_point rides on the moving link."""
    from flexure_designer_gen3.builder.composition import Anchor, Composition, EnvelopeRect
    drv = ModuleInstance("drv", "fixed_guided_blade", 0.0, 20.0, 0.0,
                         {"length_mm": 20.0, "thickness_mm": 0.5,
                          "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    link = ModuleInstance("lnk", "rigid_link_straight", 20.0, 20.0, 0.0,
                          {"length_mm": 10.0, "link_width_mm": 4.0},
                          extra_snap_points=({"id": "sp1", "local_x_mm": 5.0, "local_y_mm": 0.0},))
    inner = ModuleInstance("inner", "fixed_guided_blade", 25.0, 20.0, 90.0,
                           {"length_mm": 8.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    comp = Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(Anchor("base", "mount", 0.0, 20.0),
                 Anchor("drive", "input", 20.0, 20.0, force_n=1.0, max_stroke_mm=0.1, force_axis="y"),
                 Anchor("readout", "output", 25.0, 20.0, motion_axis="y")),
        modules=(drv, link, inner))
    lo = lower_composition_to_model(comp)
    assert "lnk::spoke_sp1" in [e.name for e in lo.model.elements]
    res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                             moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
    root = res.displacements_mm[res.dof_map["inner::n0"][1]]
    assert abs(root) > 1e-9, "inner root should ride on the moving link"


def test_snap_point_at_hub_binds_without_zero_length_spoke():
    """A snap point coincident with a rigid_island's hub binds the port directly to the
    hub (no separate node + zero-length spoke). Regression: a single-mount inner (e.g. a
    lever) auto-placed onto the body centre used to crash the solver with 'zero geometric
    length'."""
    comp = get_example("parallel_guide")
    mods = tuple(
        replace(m, extra_snap_points=({"id": "ctr", "local_x_mm": 0.0, "local_y_mm": 0.0},))
        if m.instance_id == "moving_stage" else m
        for m in comp.modules
    )
    inner = ModuleInstance(
        instance_id="inner", module_id="fixed_guided_blade",
        x_mm=20.0, y_mm=25.0, rotation_deg=90.0,  # world = the moving_stage centre = the hub
        parameters={"length_mm": 10.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    nested = replace(comp, modules=mods + (inner,))
    lo = lower_composition_to_model(nested)  # raised LinearSolveError before the fix
    # No zero-length spoke was emitted; the port bound straight to the hub.
    assert "moving_stage::spoke_ctr" not in [e.name for e in lo.model.elements]
