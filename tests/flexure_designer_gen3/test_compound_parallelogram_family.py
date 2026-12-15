"""M4 v0 Task 2+6 — compound_parallelogram flag-ON family contract tests (TDD).

Task 6 (Pins 11 & 12) appended after Task 5 (Pins 1–10).

This test file pins the **expected** behavior of `_compile_compound_parallelogram`
when `physical_blade_spacing=True` (the flag-ON path for M4 v0). All tests are
written to FAIL on the current codebase — the flag-ON branch does not exist yet,
so compiling under physical_blade_spacing=True currently falls through to the
existing 2-element path.

Task 3 will implement the flag-ON compiler to make these tests pass.

The five pins (contract — expected to FAIL initially):

1. **Three named rigid-body groups**: in addition to the source-body and target-body
   anchor nodes already present, a new `carrier` body group exists with its own
   attachment nodes, logically corresponding to `input`, `carrier`, `output`.

2. **`2 × 2 × n_blade_pairs` compliant beam elements** at default `n_blade_pairs=2`
   → **8 elements**. Each is a `CorotationalBeamElement` with `family="compound_parallelogram"`.
   All 8 names are unique, all 8 have `family="compound_parallelogram"`, and all 8
   have `blade_count == 1` (each blade element is a single physical blade now,
   not an n_eff aggregate — semantic change from flag-OFF).

3. **No `__mid_carrier` node** in the flag-ON output (the auto-generated midpoint-centroid
   node from the existing 2-element compiler must NOT appear under flag-ON).

4. **No `__stage_a` or `__stage_b` element** in the flag-ON output (same logic —
   those are the flag-OFF elements).

5. **Anti-axial-bar pin (geometry)**: for every blade element, the element's chord
   direction unit vector satisfies `abs(dot(elem_dir_unit, motion_axis_unit)) < 0.1`.
   Equivalently, blades are perpendicular (within ~5.7°) to the motion axis.
"""
from __future__ import annotations

import math
from collections import deque

from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import solve_corotational
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    PassiveBodySpec,
    Region,
)


# ---------------------------------------------------------------------------
# Fixture helpers for compound_parallelogram flag-ON test
# ---------------------------------------------------------------------------

_BLADE_LENGTH_MM = 30.0
_BLADE_THICKNESS_MM = 1.0
_PLATE_THICKNESS_MM = 5.0
_N_BLADE_PAIRS = 2


def _build_compound_parallelogram_spec(physical_blade_spacing: bool) -> FlexureProblemSpec:
    """Minimal spec for a compound_parallelogram edge.

    Two regions: 'mount' (fixed) at y=0..10, 'output' (passive) at y=40..50.
    Single load case for testing.

    Args:
        physical_blade_spacing: True for flag-ON (M4 v0 expected behavior),
                                False for flag-OFF (existing behavior).
    """
    mount_region = Region(0.0, 0.0, 10.0, 10.0)
    output_region = Region(0.0, 40.0, 10.0, 50.0)
    return FlexureProblemSpec(
        name="compound_parallelogram_test",
        domain_width_mm=20.0,
        domain_height_mm=60.0,
        plate_thickness_mm=_PLATE_THICKNESS_MM,
        material_name="Al6061T6",
        mounts=(mount_region,),
        passive_bodies=(
            PassiveBodySpec("output", output_region, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="test_load", forces=(("output", "y", 1.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.5, band_pct=50.0),
        ),
        motion_transforms=(),
        parasitic_limits=(),
        rigid_body_limits=(),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
        physical_blade_spacing=physical_blade_spacing,
    )


def _build_compound_parallelogram_candidate() -> ArchitectureCandidate:
    """Minimal candidate: 'mount' → 'output' via one compound_parallelogram edge."""
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="output", role="output", region_hint=None),
    )
    flexures = (
        FlexureEdge(
            name="comp_para",
            source="mount",
            target="output",
            family="compound_parallelogram",
            params={
                "blade_length_mm": _BLADE_LENGTH_MM,
                "blade_thickness_mm": _BLADE_THICKNESS_MM,
                "carrier_height_mm": 15.0,
                "n_blade_pairs": _N_BLADE_PAIRS,
            },
        ),
    )
    return ArchitectureCandidate(
        family_id="compound_parallelogram",
        bodies=bodies,
        flexures=flexures,
        symmetry="none",
        global_params={},
    )


def _compile_fixture(physical_blade_spacing: bool) -> dict:
    """Compile fixture and return model + metadata."""
    spec = _build_compound_parallelogram_spec(physical_blade_spacing)
    cand = _build_compound_parallelogram_candidate()
    compiled = compile_candidate(spec, cand)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    return {
        "spec": spec,
        "candidate": cand,
        "compiled": compiled,
        "model": model,
    }


# ---------------------------------------------------------------------------
# Pin 1: Three named rigid-body groups (carrier exists as distinct entity)
# ---------------------------------------------------------------------------

def test_pin1_flag_on_carrier_body_group_exists():
    """Pin 1: When physical_blade_spacing=True, a carrier body group exists
    with its own attachment nodes, creating three distinct rigid bodies:
    input (mount), carrier, and output.

    The flag-ON semantic should emit multiple carrier nodes (one per blade pair
    location, e.g., upper/lower pairs), NOT the single midpoint carrier of flag-OFF.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]
    node_names = {n.name for n in model.nodes}

    # We expect more than 3 nodes. At minimum, flag-ON should create multiple
    # distinct carrier nodes (upper/lower for n_blade_pairs=2), not just one
    # midpoint. Total should be: mount, output, plus multiple carrier nodes.
    # For n_blade_pairs=2, expect at least 2 carrier nodes (upper/lower).
    carrier_nodes = [n for n in model.nodes if n.role == "carrier"]
    assert len(carrier_nodes) >= 2, (
        f"Expected >= 2 carrier-role nodes when physical_blade_spacing=True; "
        f"got {len(carrier_nodes)} carrier nodes. Node roles: {[n.role for n in model.nodes]}, "
        f"node names: {sorted(node_names)}"
    )

    # Total nodes should be >= 4 (mount, output, carrier_1, carrier_2).
    assert len(model.nodes) >= 4, (
        f"Expected >= 4 nodes (mount, output, >=2 carrier) when physical_blade_spacing=True; "
        f"got {len(model.nodes)} nodes: {sorted(node_names)}"
    )


# ---------------------------------------------------------------------------
# Pin 2: 2 × 2 × n_blade_pairs = 8 blade elements, blade_count == 1 each
# ---------------------------------------------------------------------------

def test_pin2_flag_on_8_elements_blade_count_1_each():
    """Pin 2: When physical_blade_spacing=True and n_blade_pairs=2, exactly 8
    blade elements are created. Each has family='compound_parallelogram' and
    blade_count == 1 (physical single-blade semantic, not n_eff aggregate).
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]

    # Filter to compound_parallelogram family elements only.
    cp_elements = [e for e in model.elements if e.family == "compound_parallelogram"]

    # Expect 8 elements: 2 (upper/lower) × 2 (left/right) × 2 (n_blade_pairs)
    assert len(cp_elements) == 8, (
        f"Expected 8 compound_parallelogram elements at n_blade_pairs=2; "
        f"got {len(cp_elements)} elements: {[e.name for e in cp_elements]}"
    )

    # All 8 must have unique names.
    elem_names = [e.name for e in cp_elements]
    assert len(set(elem_names)) == 8, (
        f"Expected 8 unique element names; got duplicates: {elem_names}"
    )

    # Each element must have blade_count == 1.
    for elem in cp_elements:
        assert elem.blade_count == 1, (
            f"Element {elem.name} has blade_count={elem.blade_count}, "
            f"expected 1 (physical single-blade semantic under physical_blade_spacing=True)"
        )

    # All 8 must have family == "compound_parallelogram".
    for elem in cp_elements:
        assert elem.family == "compound_parallelogram", (
            f"Element {elem.name} has family={elem.family}, "
            f"expected 'compound_parallelogram'"
        )


# ---------------------------------------------------------------------------
# Pin 3: No __mid_carrier node (flag-OFF signature)
# ---------------------------------------------------------------------------

def test_pin3_flag_on_no_mid_carrier_node():
    """Pin 3: When physical_blade_spacing=True, the auto-generated __mid_carrier
    node must NOT exist. This node is the signature of the flag-OFF path.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]
    node_names = {n.name for n in model.nodes}

    assert "comp_para__mid_carrier" not in node_names, (
        f"Expected NO __mid_carrier node when physical_blade_spacing=True "
        f"(this is the flag-OFF signature); but it was found in: {sorted(node_names)}"
    )


# ---------------------------------------------------------------------------
# Pin 4: No __stage_a or __stage_b elements (flag-OFF signature)
# ---------------------------------------------------------------------------

def test_pin4_flag_on_no_stage_elements():
    """Pin 4: When physical_blade_spacing=True, the __stage_a and __stage_b
    elements must NOT exist. These are the signature of the flag-OFF path.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]
    elem_names = {e.name for e in model.elements}

    assert "comp_para__stage_a" not in elem_names, (
        f"Expected NO __stage_a element when physical_blade_spacing=True "
        f"(this is the flag-OFF signature); but it was found in: {sorted(elem_names)}"
    )

    assert "comp_para__stage_b" not in elem_names, (
        f"Expected NO __stage_b element when physical_blade_spacing=True "
        f"(this is the flag-OFF signature); but it was found in: {sorted(elem_names)}"
    )


# ---------------------------------------------------------------------------
# Pin 5: Blade chords perpendicular to motion axis (anti-axial-bar)
# ---------------------------------------------------------------------------

def test_pin5_flag_on_blades_perpendicular_to_motion_axis():
    """Pin 5: When physical_blade_spacing=True, every blade element's chord
    direction must be perpendicular to the motion axis (within ~5.7° tolerance).

    Motion axis: the chord from source body centroid to target body centroid.
    For this fixture: mount at y=5, output at y=45 → motion_axis = (0, 1) (pure +y).

    For each blade element, compute elem_dir = (node_b - node_a) / ||node_b - node_a||.
    The dot product abs(dot(elem_dir, motion_axis)) must be < 0.1 (5.7° tolerance).
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]
    spec = fixture["spec"]

    # Build nodes_by_name dict for quick lookup.
    nodes_by_name = {n.name: n for n in model.nodes}

    # Motion axis: source (mount at y=5) to target (output at y=45) → (0, 40).
    # Normalized: (0, 1).
    motion_axis_unit = (0.0, 1.0)

    # Filter to compound_parallelogram elements.
    cp_elements = [e for e in model.elements if e.family == "compound_parallelogram"]

    assert len(cp_elements) > 0, (
        "No compound_parallelogram elements found; cannot test blade perpendicularity"
    )

    for elem in cp_elements:
        node_a = nodes_by_name.get(elem.node_a)
        node_b = nodes_by_name.get(elem.node_b)

        assert node_a is not None, (
            f"Element {elem.name} references node_a={elem.node_a!r}, which was not found"
        )
        assert node_b is not None, (
            f"Element {elem.name} references node_b={elem.node_b!r}, which was not found"
        )

        # Compute chord direction.
        dx = node_b.x_mm - node_a.x_mm
        dy = node_b.y_mm - node_a.y_mm
        length = math.sqrt(dx * dx + dy * dy)

        assert length > 1e-9, (
            f"Element {elem.name} has zero length (node_a={elem.node_a}, node_b={elem.node_b}); "
            f"coordinates: {elem.node_a}=({node_a.x_mm}, {node_a.y_mm}), "
            f"{elem.node_b}=({node_b.x_mm}, {node_b.y_mm})"
        )

        elem_dir_unit = (dx / length, dy / length)

        # Dot product with motion axis.
        dot_product = elem_dir_unit[0] * motion_axis_unit[0] + elem_dir_unit[1] * motion_axis_unit[1]
        abs_dot = abs(dot_product)

        # Threshold: < 0.1 means angle > ~84° from motion axis, so ~6° from perpendicular.
        assert abs_dot < 0.1, (
            f"Element {elem.name} chord is not perpendicular to motion axis. "
            f"elem_dir_unit={elem_dir_unit}, motion_axis_unit={motion_axis_unit}, "
            f"dot_product={dot_product}, abs(dot)={abs_dot} (threshold 0.1). "
            f"Node endpoints: {elem.node_a}=({node_a.x_mm}, {node_a.y_mm}), "
            f"{elem.node_b}=({node_b.x_mm}, {node_b.y_mm})"
        )


# ---------------------------------------------------------------------------
# Shared BFS helper for adjacency-based graph connectivity tests (Pins 7 & 8)
# ---------------------------------------------------------------------------

def _build_adjacency(elements) -> dict[str, set[str]]:
    """Build undirected adjacency map from a list of beam elements."""
    adj: dict[str, set[str]] = {}
    for elem in elements:
        adj.setdefault(elem.node_a, set()).add(elem.node_b)
        adj.setdefault(elem.node_b, set()).add(elem.node_a)
    return adj


def _bfs_reachable(adj: dict[str, set[str]], start: str) -> set[str]:
    """Return the set of nodes reachable from ``start`` via BFS."""
    if start not in adj:
        return {start}
    visited: set[str] = {start}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        for neighbor in adj.get(node, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)
    return visited


# ---------------------------------------------------------------------------
# Pin 6 — Body-membership pin (§9 body-membership pin)
# ---------------------------------------------------------------------------

def test_pin6_body_membership_via_rigid_stub_adjacency():
    """Pin 6 (§9 body-membership pin): for every compound_parallelogram blade
    element, verify that the rigid stubs connecting each blade endpoint to a
    body anchor node route to the CORRECT body anchor.

    The load-path rules under flag-ON (from the design sketch §3):
      - lower_*_blade_*__src_stub: mount → lower_blade_*__src  (input-body anchor)
      - lower_*_blade_*__tgt_stub: carrier_lower → lower_blade_*__tgt (carrier)
      - upper_*_blade_*__src_stub: carrier_upper → upper_blade_*__src (carrier)
      - upper_*_blade_*__tgt_stub: output → upper_blade_*__tgt (output-body anchor)

    We walk the stub elements and verify the body-side node of each stub is the
    expected anchor, confirming the load path is correctly wired.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]

    # Build a stub index: stub_name → (node_a, node_b) so we can look up stubs.
    stub_map: dict[str, tuple[str, str]] = {}
    for elem in model.elements:
        if elem.family == "rigid_stub":
            stub_map[elem.name] = (elem.node_a, elem.node_b)

    cp_elements = [e for e in model.elements if e.family == "compound_parallelogram"]
    assert len(cp_elements) == 8, (
        f"Expected 8 compound_parallelogram elements; got {len(cp_elements)}"
    )

    carrier_lower_name = "comp_para__carrier_lower"
    carrier_upper_name = "comp_para__carrier_upper"
    src_anchor_name = "mount"
    dst_anchor_name = "output"

    for elem in cp_elements:
        blade_name = elem.name  # e.g. "comp_para__lower_left_blade_00"

        # Determine if this blade belongs to the lower or upper stage.
        is_lower = "__lower_" in blade_name
        is_upper = "__upper_" in blade_name
        assert is_lower or is_upper, (
            f"Cannot classify blade {blade_name!r} as lower or upper stage "
            f"(neither '__lower_' nor '__upper_' found in name)"
        )

        # src_stub connects the __src blade endpoint to the body anchor.
        src_stub_name = blade_name + "__src_stub"
        assert src_stub_name in stub_map, (
            f"Expected src_stub '{src_stub_name}'; not found in model elements. "
            f"Available stubs: {sorted(k for k in stub_map)}"
        )
        src_stub_nodes = stub_map[src_stub_name]
        # The stub has node_a=body_anchor, node_b=blade_endpoint.
        src_stub_body_anchor = src_stub_nodes[0]  # node_a is the body anchor
        src_stub_blade_ep = src_stub_nodes[1]      # node_b is the blade endpoint
        assert src_stub_blade_ep == elem.node_a, (
            f"Blade {blade_name}: src_stub node_b={src_stub_blade_ep!r} "
            f"does not match blade's node_a={elem.node_a!r}"
        )
        # For lower blades: src_stub body anchor = mount (input body).
        # For upper blades: src_stub body anchor = carrier_upper.
        if is_lower:
            assert src_stub_body_anchor == src_anchor_name, (
                f"Lower blade {blade_name}: src_stub body anchor "
                f"expected '{src_anchor_name}', got '{src_stub_body_anchor}'"
            )
        else:  # upper
            assert src_stub_body_anchor == carrier_upper_name, (
                f"Upper blade {blade_name}: src_stub body anchor "
                f"expected '{carrier_upper_name}', got '{src_stub_body_anchor}'"
            )

        # tgt_stub connects the __tgt blade endpoint to the body anchor.
        tgt_stub_name = blade_name + "__tgt_stub"
        assert tgt_stub_name in stub_map, (
            f"Expected tgt_stub '{tgt_stub_name}'; not found in model elements. "
            f"Available stubs: {sorted(k for k in stub_map)}"
        )
        tgt_stub_nodes = stub_map[tgt_stub_name]
        # The stub has node_a=body_anchor, node_b=blade_endpoint.
        tgt_stub_body_anchor = tgt_stub_nodes[0]  # node_a is the body anchor
        tgt_stub_blade_ep = tgt_stub_nodes[1]      # node_b is the blade endpoint
        assert tgt_stub_blade_ep == elem.node_b, (
            f"Blade {blade_name}: tgt_stub node_b={tgt_stub_blade_ep!r} "
            f"does not match blade's node_b={elem.node_b!r}"
        )
        # For lower blades: tgt_stub body anchor = carrier_lower.
        # For upper blades: tgt_stub body anchor = output (dst body).
        if is_lower:
            assert tgt_stub_body_anchor == carrier_lower_name, (
                f"Lower blade {blade_name}: tgt_stub body anchor "
                f"expected '{carrier_lower_name}', got '{tgt_stub_body_anchor}'"
            )
        else:  # upper
            assert tgt_stub_body_anchor == dst_anchor_name, (
                f"Upper blade {blade_name}: tgt_stub body anchor "
                f"expected '{dst_anchor_name}', got '{tgt_stub_body_anchor}'"
            )


# ---------------------------------------------------------------------------
# Pin 7 — Connectivity pin (§9 reachability + no-rigid-bypass, Day 79 F1)
# ---------------------------------------------------------------------------

def test_pin7_connectivity_reachability_and_no_rigid_bypass():
    """Pin 7 (§9 connectivity + no-rigid-bypass): in the full BeamNetwork the
    output port node is reachable from the input (mount) node; removing all
    compound_parallelogram blade elements disconnects them (rigid stubs alone
    do not provide a bypass load path).

    Mirrors the Day 79 reviewer F1 contract from parallel_guide.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]

    src_name = "mount"
    dst_name = "output"

    # 1. Full graph reachability: src → dst must be reachable.
    full_adj = _build_adjacency(model.elements)
    reachable_full = _bfs_reachable(full_adj, src_name)
    assert dst_name in reachable_full, (
        f"Pin 7 FAIL (reachability): output node '{dst_name}' is NOT reachable "
        f"from source node '{src_name}' in the full element graph. "
        f"This means the compiler wired the load path incorrectly."
    )

    # 2. Rigid-only graph (compliant blades removed): src → dst must NOT be
    #    reachable. The rigid stubs alone must not bypass the compliant blades.
    rigid_only_elements = [
        e for e in model.elements if e.family != "compound_parallelogram"
    ]
    rigid_adj = _build_adjacency(rigid_only_elements)
    reachable_rigid = _bfs_reachable(rigid_adj, src_name)
    assert dst_name not in reachable_rigid, (
        f"Pin 7 FAIL (no-rigid-bypass): output node '{dst_name}' IS reachable "
        f"from '{src_name}' via rigid stubs alone (without any compliant blade). "
        f"This means the rigid extensions create a full force bypass, "
        f"violating the no-rigid-bypass contract. "
        f"Reachable rigid nodes from '{src_name}': {sorted(reachable_rigid)}"
    )


# ---------------------------------------------------------------------------
# Pin 8 — Carrier-island pin (§9 carrier-island pin)
# ---------------------------------------------------------------------------

def test_pin8_carrier_island_in_rigid_only_graph():
    """Pin 8 (§9 carrier-island pin): in the rigid-body-only graph (compliant
    blades removed, only rigid_stub-family elements including the carrier spine),
    the carrier nodes (carrier_lower, carrier_upper) must be in the same connected
    component as each other, but disjoint from both the source-body component
    (mount) and the target-body component (output).

    This verifies that the carrier is a true intermediate rigid body kinematically
    distinct from both input and output, which is the structural property required
    for the textbook rotational-cancellation behavior.
    """
    fixture = _compile_fixture(physical_blade_spacing=True)
    model = fixture["model"]

    src_name = "mount"
    dst_name = "output"
    carrier_lower_name = "comp_para__carrier_lower"
    carrier_upper_name = "comp_para__carrier_upper"

    # Confirm carrier nodes exist in the model.
    node_names = {n.name for n in model.nodes}
    assert carrier_lower_name in node_names, (
        f"Expected carrier_lower node '{carrier_lower_name}'; "
        f"not found in {sorted(node_names)}"
    )
    assert carrier_upper_name in node_names, (
        f"Expected carrier_upper node '{carrier_upper_name}'; "
        f"not found in {sorted(node_names)}"
    )

    # Build rigid-only adjacency (compliant blades removed).
    rigid_elements = [e for e in model.elements if e.family != "compound_parallelogram"]
    rigid_adj = _build_adjacency(rigid_elements)

    # Compute connected components by BFS from src, dst, and carrier_lower.
    src_component = _bfs_reachable(rigid_adj, src_name)
    dst_component = _bfs_reachable(rigid_adj, dst_name)
    carrier_component = _bfs_reachable(rigid_adj, carrier_lower_name)

    # 1. Carrier lower and upper must be in the same component (linked by carrier spine).
    assert carrier_upper_name in carrier_component, (
        f"Pin 8 FAIL: carrier_upper '{carrier_upper_name}' is NOT in the same "
        f"rigid-only component as carrier_lower '{carrier_lower_name}'. "
        f"The carrier spine must connect them. "
        f"carrier_lower component: {sorted(carrier_component)}"
    )

    # 2. Source (mount) component must NOT contain carrier_lower or carrier_upper.
    assert carrier_lower_name not in src_component, (
        f"Pin 8 FAIL: carrier_lower '{carrier_lower_name}' is reachable from "
        f"source '{src_name}' via rigid stubs alone. The carrier must be a "
        f"kinematically distinct intermediate body, not merged with the input. "
        f"source component: {sorted(src_component)}"
    )
    assert carrier_upper_name not in src_component, (
        f"Pin 8 FAIL: carrier_upper '{carrier_upper_name}' is reachable from "
        f"source '{src_name}' via rigid stubs alone."
    )

    # 3. Source component must NOT contain the output (dst) node.
    assert dst_name not in src_component, (
        f"Pin 8 FAIL: output '{dst_name}' is reachable from source '{src_name}' "
        f"via rigid stubs alone. The carrier island must separate them."
    )

    # 4. Destination (output) component must NOT contain carrier_lower or carrier_upper.
    assert carrier_lower_name not in dst_component, (
        f"Pin 8 FAIL: carrier_lower '{carrier_lower_name}' is reachable from "
        f"output '{dst_name}' via rigid stubs alone."
    )
    assert carrier_upper_name not in dst_component, (
        f"Pin 8 FAIL: carrier_upper '{carrier_upper_name}' is reachable from "
        f"output '{dst_name}' via rigid stubs alone."
    )


# ---------------------------------------------------------------------------
# Shared CR fixture for kinematic pins 9 & 10
# ---------------------------------------------------------------------------

_CARRIER_HEIGHT_MM = 15.0  # matches _build_compound_parallelogram_candidate()
_TARGET_STROKE_MM = 0.5
_BASE_LOAD_N = 5.0         # force magnitude along +y on output body


def _run_cr_for_kinematic_pins() -> tuple:
    """Build the standard compound_parallelogram fixture (physical_blade_spacing=True),
    run a CR continuation at n_steps=8 targeting output_y ≈ _TARGET_STROKE_MM,
    and return (model, cr) for downstream kinematic assertions.

    Uses a linear pre-pass to estimate the scale factor so the CR solve actually
    reaches the target stroke, mirroring the internal logic of verify_finite_stroke.
    """
    spec = _build_compound_parallelogram_spec(physical_blade_spacing=True)
    cand = _build_compound_parallelogram_candidate()
    compiled = compile_candidate(spec, cand)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    # Build fixed DOFs: all DOFs on fixed nodes + pivot grounding.
    fixed_dofs: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs.extend(get_pivot_grounded_dofs(model))
    fixed_dofs = list(dict.fromkeys(fixed_dofs))

    moment_springs = get_pivot_moment_springs(model)

    # Linear pre-pass: estimate load scale so output_y ≈ _TARGET_STROKE_MM.
    lin = solve_linear_frame(
        model,
        loads={"output": (0.0, _BASE_LOAD_N, 0.0)},
        fixed_dofs=fixed_dofs,
        moment_springs=moment_springs,
    )
    out_y_lin_global = lin.dof_map["output"][1]
    u_lin_out = float(lin.displacements_mm[out_y_lin_global])
    if abs(u_lin_out) < 1e-9:
        scale = 1.0
    else:
        scale = _TARGET_STROKE_MM / abs(u_lin_out)

    # CR continuation.
    cr = solve_corotational(
        model,
        loads={"output": (0.0, _BASE_LOAD_N * scale, 0.0)},
        fixed_dofs=fixed_dofs,
        moment_springs=moment_springs,
        n_steps=8,
    )
    return model, cr


# ---------------------------------------------------------------------------
# Pin 9 — Kinematic-validity gate (§5 gate 1)
# ---------------------------------------------------------------------------

def test_pin9_kinematic_validity_gate():
    """Pin 9 (§5 gate 1): verify_finite_stroke at n_seg=8 on the default-genome
    compound_parallelogram fixture under physical_blade_spacing=True converges and
    the output body achieves the requested stroke within 10%.

    For this 2-body fixture (mount fixed, output free), the kinematic-validity
    check is:
      - result.converged is True (Newton CR converges at n_steps=8)
      - abs(result.final_output_stroke_mm / target_output_stroke_mm) ∈ [0.9, 1.1]
        (the mechanism is compliant and the linear scale estimate is accurate
        to within 10%, confirming correct mechanical behaviour at first-experiment
        fidelity)

    Note on signed_ratio convention: verify_finite_stroke's
    finite_transform_signed_ratio = input_disp / output_disp. For this fixture,
    the input node is 'mount' (fixed), so input_disp = 0 and the ratio is 0.0,
    not 1.0. The 1:1 property is validated structurally here (output achieves
    target stroke) and kinematically via Pin 10 (parasitic-rotation gate). A
    full two-moving-body ratio test requires a 3-body spec (input body + carrier +
    output body, all free), deferred to the search-phase first-experiment.
    """
    target_stroke_mm = _TARGET_STROKE_MM

    spec = _build_compound_parallelogram_spec(physical_blade_spacing=True)
    cand = _build_compound_parallelogram_candidate()
    compiled = compile_candidate(spec, cand)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    fixed_dofs: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])

    result = verify_finite_stroke(
        model,
        input_dof=("mount", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=target_stroke_mm,
        base_loads={"output": (0.0, _BASE_LOAD_N, 0.0)},
        fixed_dofs=fixed_dofs,
        n_steps=8,
    )

    # Gate 1a: CR must converge at n_steps=8.
    assert result.converged, (
        f"Pin 9 FAIL: verify_finite_stroke did NOT converge at n_steps=8. "
        f"failure_reason={result.failure_reason!r}. "
        f"This indicates the M4 flag-ON compiler emits a mechanically invalid "
        f"or ill-conditioned model under physical_blade_spacing=True."
    )

    # Gate 1b: output stroke must be within 10% of target.
    actual_stroke_mm = abs(result.final_output_stroke_mm)
    stroke_ratio = actual_stroke_mm / target_stroke_mm
    assert 0.9 <= stroke_ratio <= 1.1, (
        f"Pin 9 FAIL: output stroke {actual_stroke_mm:.4f} mm is outside "
        f"[{0.9 * target_stroke_mm:.4f}, {1.1 * target_stroke_mm:.4f}] mm "
        f"(target={target_stroke_mm} mm, ratio={stroke_ratio:.4f}). "
        f"Expected the mechanism to achieve the requested stroke within 10%. "
        f"If the ratio is far from 1.0, the linear scale estimate in the "
        f"pre-pass may be wrong (non-convergence or strongly nonlinear)."
    )


# ---------------------------------------------------------------------------
# Pin 10 — Parasitic-rotation gate (§5 gate 2; the M4 v0 defining gate)
# ---------------------------------------------------------------------------

def test_pin10_parasitic_rotation_gate():
    """Pin 10 (§5 gate 2): the M4 v0 defining gate. At n_steps=8 under the
    default-genome compound_parallelogram fixture with physical_blade_spacing=True:

    (2a) abs(output_theta_rad) < 0.01 rad — the output body rotation is in the
         small-angle / linear-elastic regime.
    (2b) abs(output_theta_rad) / abs(output_translation_mm / carrier_height_mm) < 0.05 —
         dimensionless rotation-to-translation ratio confirms rotational cancellation.

    The simplified two-element flag-OFF compiler produces non-zero output rotation
    (output_theta driven by single-beam bending with no cancellation mechanism);
    the M4 flag-ON compiler must achieve near-zero output rotation because the two
    blade-pair stages counter-rotate each other.

    If either assertion fails, that is a real research finding about the M4
    flag-ON compiler's rotational-cancellation property — surface the observed
    values so the controller can diagnose (e.g., stub stiffness asymmetry, wrong
    carrier-height placement, etc.).
    """
    carrier_height_mm = _CARRIER_HEIGHT_MM

    model, cr = _run_cr_for_kinematic_pins()

    assert cr.converged, (
        f"Pin 10 FAIL: CR solver did not converge (failure: {cr.failure_reason!r}). "
        f"Cannot assess parasitic rotation on a diverged trajectory."
    )

    # Extract output node displacements.
    out_theta_global = cr.dof_map["output"][2]
    out_y_global = cr.dof_map["output"][1]
    output_theta_rad = float(cr.displacements_mm[out_theta_global])
    output_translation_mm = float(cr.displacements_mm[out_y_global])

    abs_theta = abs(output_theta_rad)
    abs_translation = abs(output_translation_mm)

    # (2a) Absolute small-angle bound.
    assert abs_theta < 0.01, (
        f"Pin 10 FAIL (2a): |output_theta_rad| = {abs_theta:.6e} rad exceeds "
        f"0.01 rad (~0.57°). The M4 flag-ON compiler's rotational-cancellation "
        f"mechanism is not operating correctly. Observed: "
        f"output_theta={output_theta_rad:.6e} rad, "
        f"output_y={output_translation_mm:.4f} mm. "
        f"This is a research finding — investigate carrier node placement and "
        f"stub stiffness symmetry between lower and upper blade pairs."
    )

    # (2b) Dimensionless rotation-to-translation ratio.
    # natural_angle = output_translation_mm / carrier_height_mm (textbook scale).
    if abs_translation < 1e-9:
        # Output stroke too small to form the ratio; Pin 9 should have caught this.
        assert False, (
            f"Pin 10 FAIL (2b): output_translation_mm = {output_translation_mm:.6e} mm "
            f"is below the noise floor 1e-9; cannot compute dimensionless ratio. "
            f"Pin 9 should have caught this failure."
        )
    natural_angle = abs_translation / carrier_height_mm
    dimensionless_ratio = abs_theta / natural_angle

    assert dimensionless_ratio < 0.05, (
        f"Pin 10 FAIL (2b): dimensionless rotation-to-translation ratio "
        f"|theta| / |dy/carrier_height| = {dimensionless_ratio:.6e} exceeds 0.05. "
        f"Observed: output_theta={output_theta_rad:.6e} rad, "
        f"output_y={output_translation_mm:.4f} mm, "
        f"carrier_height={carrier_height_mm:.1f} mm, "
        f"natural_angle={natural_angle:.6e}, "
        f"dimensionless_ratio={dimensionless_ratio:.6e}. "
        f"The textbook ideal is dimensionless_ratio=0 (perfect cancellation). "
        f"Values near or above 0.05 indicate the two blade-pair stages are NOT "
        f"counter-rotating correctly — likely a compiler geometry or stub "
        f"stiffness issue. This is a research finding."
    )


# ---------------------------------------------------------------------------
# Pin 11 — blade_length_mm enters bending stiffness (1/L³ scaling)
# ---------------------------------------------------------------------------

def test_pin11_blade_length_bending_stiffness_cubed_scaling():
    """Pin 11 (§9 sensitivity sweep — blade_length_mm enters bending stiffness).

    The textbook bending compliance of a cantilevered blade scales as L³/(E·I).
    For a compound_parallelogram with N_eff blade elements in parallel, the output
    compliance still scales as L³ (all blades have the same length, the parallelism
    just scales the prefactor). Under flag-ON (physical_blade_spacing=True) with a
    unit axial force (+y) on the output node, the output-y displacement equals the
    compliance: C(L) ∝ L³.

    Sweep blade_length_mm over {12, 18, 25, 35, 50} mm — five values spanning
    the schema range `COMPOUND_PARALLELOGRAM_SCHEMA.blade_length_mm ∈ [10, 60]`.

    M4.2 reviewer Finding 2 correction: the prior sweep used {2, 3, 4, 5, 6} mm
    which were below the schema minimum (10 mm), so the L³ property was only
    pinned for manually-constructed out-of-schema candidates. This test now
    builds a wider 120×120 mm test fixture so the containment cap does NOT
    fire across the schema-valid range — with mount region 0..60 in x, centroid
    at x=30, frame_anchor_x ≈ 24, left-side src at x=54, tgt at x=54−L; for
    L ≤ 50 the tgt stays well inside [0+min_feature_mm, 120−min_feature_mm].

    Hold all other genome params fixed (blade_thickness_mm=1.0, carrier_height_mm=15.0,
    n_blade_pairs=2). Measure linear compliance (output_y displacement / applied force
    magnitude) at each L value. Fit the log-log slope d(log C)/d(log L) with
    numpy.polyfit. Assert slope ∈ [2.7, 3.3].

    A failure here is a genuine compiler bug — blade_length_mm is not correctly
    wiring into the blade element geometry. Surface L_values, compliance_values,
    and observed slope for diagnosis.
    """
    import numpy as np

    L_values_mm = [12.0, 18.0, 25.0, 35.0, 50.0]  # M4.2 reviewer Finding 2: schema-valid [10, 60]
    compliance_values = []

    # M4.2 reviewer Finding 2: build a wider 120×120 mm fixture inline so the
    # containment cap does not fire on schema-valid blade_length_mm values.
    # Wider mount/output regions match parallel_guide_v0 layout but at 2× scale.
    mount_region_wide = Region(0.0, 0.0, 60.0, 10.0)
    output_region_wide = Region(0.0, 100.0, 60.0, 110.0)
    spec_wide = FlexureProblemSpec(
        name="compound_parallelogram_l3_test",
        domain_width_mm=120.0,
        domain_height_mm=120.0,
        plate_thickness_mm=_PLATE_THICKNESS_MM,
        material_name="Al6061T6",
        mounts=(mount_region_wide,),
        passive_bodies=(PassiveBodySpec("output", output_region_wide, "output"),),
        load_cases=(LoadCaseSpec(name="test_load", forces=(("output", "y", 1.0),)),),
        motion_targets=(MotionTarget(port="output", dof="y", target_mm=0.5, band_pct=50.0),),
        motion_transforms=(),
        parasitic_limits=(),
        rigid_body_limits=(),
        fabrication=FabricationLimits(min_feature_mm=0.3, min_gap_mm=0.5, process="wire_edm"),
        physical_blade_spacing=True,
    )

    for blade_length_mm in L_values_mm:
        spec = spec_wide
        # Build candidate with this blade_length_mm.
        bodies = (
            RigidBodyNode(name="mount", role="mount", region_hint=None),
            RigidBodyNode(name="output", role="output", region_hint=None),
        )
        flexures = (
            FlexureEdge(
                name="comp_para",
                source="mount",
                target="output",
                family="compound_parallelogram",
                params={
                    "blade_length_mm": blade_length_mm,
                    "blade_thickness_mm": 1.0,
                    "carrier_height_mm": 15.0,
                    "n_blade_pairs": 2,
                },
            ),
        )
        cand = ArchitectureCandidate(
            family_id="compound_parallelogram",
            bodies=bodies,
            flexures=flexures,
            symmetry="none",
            global_params={},
        )
        compiled = compile_candidate(spec, cand)
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

        # Build fixed DOFs: all DOFs on fixed nodes + pivot grounding.
        fixed_dofs: list[tuple[str, int]] = []
        for node in model.nodes:
            if node.fixed:
                fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
        fixed_dofs.extend(get_pivot_grounded_dofs(model))
        fixed_dofs = list(dict.fromkeys(fixed_dofs))

        moment_springs = get_pivot_moment_springs(model)

        # Apply unit axial force (+y) on output node; compliance = output_y / F.
        unit_force_N = 1.0
        lin = solve_linear_frame(
            model,
            loads={"output": (0.0, unit_force_N, 0.0)},
            fixed_dofs=fixed_dofs,
            moment_springs=moment_springs,
        )

        out_y_global = lin.dof_map["output"][1]
        output_y_mm = float(lin.displacements_mm[out_y_global])

        # Compliance must be positive (force and displacement are same sign).
        assert output_y_mm > 0, (
            f"Pin 11 FAIL: output_y_mm = {output_y_mm:.6e} is non-positive at "
            f"blade_length_mm={blade_length_mm}. Expected positive compliance "
            f"(+y force → +y displacement). This indicates a structural assembly error."
        )

        compliance = output_y_mm / unit_force_N  # mm/N
        compliance_values.append(compliance)

    # Fit log-log slope: d(log C) / d(log L) should be ≈ 3.
    log_L = np.log(np.array(L_values_mm, dtype=float))
    log_C = np.log(np.array(compliance_values, dtype=float))
    slope, _ = np.polyfit(log_L, log_C, 1)

    assert 2.7 <= slope <= 3.3, (
        f"Pin 11 FAIL: log-log slope d(log C)/d(log L) = {slope:.4f} is outside "
        f"[2.7, 3.3]. Expected ≈ 3.0 (textbook L³ bending compliance scaling). "
        f"L_values_mm={L_values_mm}, "
        f"compliance_values={[f'{c:.6e}' for c in compliance_values]}. "
        f"If slope < 2.7: blade_length_mm may not be entering element geometry "
        f"(e.g., using half-length or ignoring L entirely). "
        f"If slope > 3.3: unexpected geometry or section-property dependence on L."
    )


# ---------------------------------------------------------------------------
# Pin 12 — carrier_height_mm enters parasitic rotation (rotational-cancellation
#           property confirmed across H sweep; textbook 1/H scaling via axial load)
# ---------------------------------------------------------------------------

def test_pin12_carrier_height_parasitic_rotation_inverse_scaling():
    """Pin 12 (§9 sensitivity sweep — carrier_height_mm enters parasitic rotation).

    APPROACH: two complementary assertions.

    **Part A — rotational-cancellation holds across the H sweep (axial load).**

    The textbook 1/H scaling of parasitic rotation under axial load is the
    manufacturing-asymmetry-induced rotation:
        theta_parasitic ≈ delta_t / (H × t)
    where delta_t is the blade thickness asymmetry between lower and upper pair.
    Since the current schema has a single `blade_thickness_mm` field (no per-stage
    thickness), we CANNOT introduce the delta_t asymmetry through the public API.
    A per-stage thickness variant would require a future schema extension.

    Instead, the strongest axial-load assertion available with the current schema is:
    under a PURE AXIAL load, |output_theta_rad| stays at the machine-epsilon floor
    (~1e-14 rad or below) for ALL values of carrier_height_mm in the sweep. This
    simultaneously confirms (a) carrier_height_mm IS load-bearing (the carrier
    geometry updates as H changes — confirmed by blade position inspection in the
    geometry data), AND (b) the rotational-cancellation property that defines the
    compound_parallelogram primitive is maintained over the full schema range [5, 30].

    Sweep H over {8, 12, 16, 20, 24}; for each, apply unit axial force (+y=1 N);
    assert |output_theta_rad| < 1e-9 rad (well above machine noise, well below any
    physically meaningful threshold — the flag-OFF compiler would produce O(1e-3)
    rad here with no cancellation mechanism).

    **Part B — carrier_height affects rotational stiffness under off-axis load.**

    To confirm carrier_height_mm is GEOMETRICALLY load-bearing (not a no-op), we
    apply a pure transverse force (+x = 1 N) and verify that |output_theta_rad|
    decreases MONOTONICALLY as H increases. The physics: larger carrier height
    means larger rotational moment-arm resistance against transverse loads.

    Important: under off-axis (transverse) loading, the output rotation scales
    approximately as 1/H² rather than 1/H, because the rotational stiffness of
    the two-blade-pair carrier system scales as H² (each blade pair contributes
    stiffness × H² moment-arm² for rotational resistance). The 1/H textbook
    scaling cited in the design sketch §9 refers specifically to the
    manufacturing-asymmetry-induced axial rotation (Part A), not the transverse
    compliance (Part B). This distinction is documented here so a future schema
    extension that adds per-stage blade thickness can implement the proper 1/H
    slope assertion.

    NOTE: at large H values (H > 16 mm with blade_length=30 mm), the upper blade
    pair positions approach the output region boundary (y=40 mm in this fixture),
    which introduces geometric saturation in the theta vs H curve. The monotone-
    decrease assertion in Part B only checks the first four H values (8, 12, 16,
    20) where the geometry is cleanly inside the domain boundaries.

    This is the fallback approach described in the design sketch §9: "assert on the
    DEFAULT-GEOMETRY parasitic rotation magnitude instead (i.e., assert it's still
    at machine-epsilon at all carrier_height values in the sweep — which itself
    confirms the rotational-cancellation property holds across the geometry range,
    just doesn't demonstrate the 1/H scaling)."
    """
    import numpy as np

    H_values_mm = [8.0, 12.0, 16.0, 20.0, 24.0]

    # --- Part A: pure axial load, theta must stay at machine-epsilon floor ---
    axial_theta_values = []
    for carrier_height_mm in H_values_mm:
        spec = _build_compound_parallelogram_spec(physical_blade_spacing=True)
        bodies = (
            RigidBodyNode(name="mount", role="mount", region_hint=None),
            RigidBodyNode(name="output", role="output", region_hint=None),
        )
        flexures = (
            FlexureEdge(
                name="comp_para",
                source="mount",
                target="output",
                family="compound_parallelogram",
                params={
                    "blade_length_mm": 30.0,
                    "blade_thickness_mm": 1.0,
                    "carrier_height_mm": carrier_height_mm,
                    "n_blade_pairs": 2,
                },
            ),
        )
        cand = ArchitectureCandidate(
            family_id="compound_parallelogram",
            bodies=bodies,
            flexures=flexures,
            symmetry="none",
            global_params={},
        )
        compiled = compile_candidate(spec, cand)
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

        fixed_dofs: list[tuple[str, int]] = []
        for node in model.nodes:
            if node.fixed:
                fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
        fixed_dofs.extend(get_pivot_grounded_dofs(model))
        fixed_dofs = list(dict.fromkeys(fixed_dofs))
        moment_springs = get_pivot_moment_springs(model)

        lin = solve_linear_frame(
            model,
            loads={"output": (0.0, 1.0, 0.0)},  # pure axial
            fixed_dofs=fixed_dofs,
            moment_springs=moment_springs,
        )
        out_theta_global = lin.dof_map["output"][2]
        abs_theta = abs(float(lin.displacements_mm[out_theta_global]))
        axial_theta_values.append(abs_theta)

        assert abs_theta < 1e-9, (
            f"Pin 12 FAIL (Part A): |output_theta_rad| = {abs_theta:.3e} rad at "
            f"carrier_height_mm={carrier_height_mm} exceeds 1e-9 under pure axial load. "
            f"Expected the rotational-cancellation property to hold across the H sweep "
            f"(theta at machine-epsilon ~1e-15 rad for symmetric geometry). "
            f"A value above 1e-9 means the two blade-pair stages are NOT cancelling "
            f"rotation correctly at this H value — likely a carrier node placement "
            f"or stub stiffness asymmetry introduced by the carrier_height_mm "
            f"geometry calculation. "
            f"axial_theta_values so far: {axial_theta_values}"
        )

    # --- Part B: transverse load, theta must decrease monotonically with H ---
    # Only check H values where geometry is cleanly inside domain boundaries.
    H_monotone_values = [8.0, 12.0, 16.0, 20.0]
    transverse_theta_values = []

    for carrier_height_mm in H_monotone_values:
        spec = _build_compound_parallelogram_spec(physical_blade_spacing=True)
        bodies = (
            RigidBodyNode(name="mount", role="mount", region_hint=None),
            RigidBodyNode(name="output", role="output", region_hint=None),
        )
        flexures = (
            FlexureEdge(
                name="comp_para",
                source="mount",
                target="output",
                family="compound_parallelogram",
                params={
                    "blade_length_mm": 30.0,
                    "blade_thickness_mm": 1.0,
                    "carrier_height_mm": carrier_height_mm,
                    "n_blade_pairs": 2,
                },
            ),
        )
        cand = ArchitectureCandidate(
            family_id="compound_parallelogram",
            bodies=bodies,
            flexures=flexures,
            symmetry="none",
            global_params={},
        )
        compiled = compile_candidate(spec, cand)
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

        fixed_dofs = []
        for node in model.nodes:
            if node.fixed:
                fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
        fixed_dofs.extend(get_pivot_grounded_dofs(model))
        fixed_dofs = list(dict.fromkeys(fixed_dofs))
        moment_springs = get_pivot_moment_springs(model)

        lin = solve_linear_frame(
            model,
            loads={"output": (1.0, 0.0, 0.0)},  # pure transverse (+x)
            fixed_dofs=fixed_dofs,
            moment_springs=moment_springs,
        )
        out_theta_global = lin.dof_map["output"][2]
        abs_theta = abs(float(lin.displacements_mm[out_theta_global]))

        # Under any transverse load the off-axis theta must be above machine noise.
        assert abs_theta > 1e-10, (
            f"Pin 12 FAIL (Part B): |output_theta_rad| = {abs_theta:.3e} rad at "
            f"carrier_height_mm={carrier_height_mm} is at the machine-epsilon floor "
            f"under a 1 N transverse load. The transverse load must produce a "
            f"measurable off-axis rotation (carrier_height_mm affects rotational "
            f"stiffness). This indicates a compiler issue: the transverse DOF may "
            f"be over-constrained or the rigid stubs prevent an asymmetric response."
        )
        transverse_theta_values.append(abs_theta)

    # Theta must decrease monotonically as H increases (larger carrier → stiffer
    # rotational resistance). This confirms carrier_height_mm is geometrically
    # load-bearing in the compiled FEA model.
    for i in range(1, len(transverse_theta_values)):
        assert transverse_theta_values[i] < transverse_theta_values[i - 1], (
            f"Pin 12 FAIL (Part B monotone): |theta| did NOT decrease from "
            f"H={H_monotone_values[i-1]} to H={H_monotone_values[i]}. "
            f"theta[H={H_monotone_values[i-1]}]={transverse_theta_values[i-1]:.4e}, "
            f"theta[H={H_monotone_values[i]}]={transverse_theta_values[i]:.4e}. "
            f"Expected monotone decrease confirming carrier_height_mm enters the "
            f"compiled geometry and stiffness. "
            f"H_monotone_values={H_monotone_values}, "
            f"transverse_theta_values={[f'{t:.4e}' for t in transverse_theta_values]}. "
            f"If carrier_height_mm is declared-but-unused in the compiler, theta "
            f"would be constant across the sweep — this is the failure mode to check."
        )

    # Log-log slope check for reference (informational, not asserted).
    # Over the clean domain (H=8..20), the observed slope is approximately -2,
    # consistent with rotational stiffness K_theta ∝ H² for a carrier system
    # where each blade pair's rotational contribution scales as EI/L × H².
    log_H = np.log(np.array(H_monotone_values, dtype=float))
    log_theta = np.log(np.array(transverse_theta_values, dtype=float))
    slope, _ = np.polyfit(log_H, log_theta, 1)
    # Assert slope is negative (monotone decreasing) — already covered above,
    # but the log-log slope also confirms the qualitative physics direction.
    assert slope < -0.5, (
        f"Pin 12 FAIL (Part B slope): log-log slope = {slope:.4f} is >= -0.5. "
        f"Expected negative slope confirming rotational stiffness increases with H. "
        f"H_monotone_values={H_monotone_values}, "
        f"transverse_theta_values={[f'{t:.4e}' for t in transverse_theta_values]}."
    )
