"""M4 v0 Task 1 — compound_parallelogram flag-OFF baseline-lock regression test.

This test pins the **current** behavior of `_compile_compound_parallelogram`
when `physical_blade_spacing=False` (the flag-OFF default). The test serves as
a regression baseline so that M4 v0 Task 3 (the flag-ON branch) cannot
accidentally break flag-OFF semantics.

The six pins (contract):

1. +1 node (the auto-generated `__mid_carrier` at the midpoint of source↔target centroids).
2. +2 elements (`__stage_a` and `__stage_b`).
3. Element names match `f"{edge.name}__stage_a"` and `f"{edge.name}__stage_b"`.
4. Both elements have `length_mm == blade_length_mm / 2.0`.
5. Both elements have `family == "compound_parallelogram"` and `blade_count == int(round(n_blade_pairs))`.
6. Both elements use the same effective-blade-count section: `n_eff = n_blade_pairs * density_factor(edge)`;
   the elements' `area_mm2` and `inertia_mm4` are byte-identical to `_section_props(n_eff, blade_thickness_mm, plate_thickness_mm)`.

The test covers one compound_parallelogram edge with a minimal two-body spec.
"""
from __future__ import annotations

from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    _section_props,
    compile_nonlinear_model,
)
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    PassiveBodySpec,
    Region,
)


# ---------------------------------------------------------------------------
# Fixture helpers for minimal compound_parallelogram test
# ---------------------------------------------------------------------------

_BLADE_LENGTH_MM = 30.0
_BLADE_THICKNESS_MM = 1.0
_PLATE_THICKNESS_MM = 5.0
_N_BLADE_PAIRS = 2


def _build_compound_parallelogram_spec() -> FlexureProblemSpec:
    """Minimal spec for a compound_parallelogram edge.

    Two regions: 'mount' (fixed) at y=0..10, 'output' (passive) at y=40..50.
    Single load case for testing. physical_blade_spacing=False (flag-OFF).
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
        physical_blade_spacing=False,  # explicit flag-OFF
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
                "carrier_height_mm": 15.0,  # ignored by current compiler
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


def _compile_fixture() -> dict:
    """Compile fixture and return model + metadata."""
    spec = _build_compound_parallelogram_spec()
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
# Pin 1: +1 node (mid_carrier)
# ---------------------------------------------------------------------------

def test_pin1_mid_carrier_node_created():
    """Pin 1: Exactly one auto-generated __mid_carrier node is created."""
    fixture = _compile_fixture()
    model = fixture["model"]

    # Before compilation, we have 2 body nodes (mount, output).
    # After compilation of one compound_parallelogram edge, we expect +1
    # mid_carrier node → total 3 nodes.
    node_names = {n.name for n in model.nodes}
    assert "comp_para__mid_carrier" in node_names, (
        f"Expected 'comp_para__mid_carrier' node; got: {sorted(node_names)}"
    )

    # Count total nodes: should be exactly 3 (mount, output, mid_carrier).
    assert len(model.nodes) == 3, (
        f"Expected 3 nodes total; got {len(model.nodes)}: {sorted(node_names)}"
    )


# ---------------------------------------------------------------------------
# Pin 2: +2 elements (stage_a, stage_b)
# ---------------------------------------------------------------------------

def test_pin2_two_elements_created():
    """Pin 2: Exactly two frame elements are created (__stage_a, __stage_b)."""
    fixture = _compile_fixture()
    model = fixture["model"]

    elem_names = {e.name for e in model.elements}
    assert "comp_para__stage_a" in elem_names, (
        f"Expected 'comp_para__stage_a' element; got: {sorted(elem_names)}"
    )
    assert "comp_para__stage_b" in elem_names, (
        f"Expected 'comp_para__stage_b' element; got: {sorted(elem_names)}"
    )

    # Count elements: should be exactly 2 (no stubs, no other elements).
    assert len(model.elements) == 2, (
        f"Expected 2 elements total; got {len(model.elements)}: {sorted(elem_names)}"
    )


# ---------------------------------------------------------------------------
# Pin 3: Element names match the edge name + stage suffix
# ---------------------------------------------------------------------------

def test_pin3_element_names_match_edge_plus_stage():
    """Pin 3: Element names are '{edge.name}__stage_a' and '{edge.name}__stage_b'."""
    fixture = _compile_fixture()
    model = fixture["model"]

    edge_name = "comp_para"
    expected_names = {f"{edge_name}__stage_a", f"{edge_name}__stage_b"}
    elem_names = {e.name for e in model.elements}

    assert elem_names == expected_names, (
        f"Element names do not match expected pattern. "
        f"Expected: {expected_names}, got: {elem_names}"
    )


# ---------------------------------------------------------------------------
# Pin 4: Both elements have length_mm == blade_length_mm / 2.0
# ---------------------------------------------------------------------------

def test_pin4_element_lengths_are_half_blade_length():
    """Pin 4: Both stage elements have length_mm == blade_length_mm / 2.0."""
    fixture = _compile_fixture()
    model = fixture["model"]

    expected_length = _BLADE_LENGTH_MM / 2.0
    for elem in model.elements:
        assert elem.length_mm == expected_length, (
            f"Element {elem.name} has length_mm={elem.length_mm}, "
            f"expected {expected_length}"
        )


# ---------------------------------------------------------------------------
# Pin 5: family and blade_count
# ---------------------------------------------------------------------------

def test_pin5_family_and_blade_count():
    """Pin 5: Both elements have family='compound_parallelogram' and
    blade_count == int(round(n_blade_pairs)).
    """
    fixture = _compile_fixture()
    model = fixture["model"]

    expected_blade_count = int(round(_N_BLADE_PAIRS))
    for elem in model.elements:
        assert elem.family == "compound_parallelogram", (
            f"Element {elem.name} has family={elem.family}, "
            f"expected 'compound_parallelogram'"
        )
        assert elem.blade_count == expected_blade_count, (
            f"Element {elem.name} has blade_count={elem.blade_count}, "
            f"expected {expected_blade_count}"
        )


# ---------------------------------------------------------------------------
# Pin 6: Section properties (area, inertia) computed correctly
# ---------------------------------------------------------------------------

def test_pin6_section_properties_correct():
    """Pin 6: Both elements have area_mm2 and inertia_mm4 matching
    _section_props(n_eff, blade_thickness_mm, plate_thickness_mm) where
    n_eff = n_blade_pairs * density_factor(edge).

    For PARAMETRIC mode (the default in this test), density_factor=1.0,
    so n_eff = n_blade_pairs = 2.
    """
    fixture = _compile_fixture()
    model = fixture["model"]
    spec = fixture["spec"]

    # In PARAMETRIC mode, density_factor is always 1.0.
    n_eff = _N_BLADE_PAIRS * 1.0  # density_factor = 1.0 in PARAMETRIC mode
    expected_A, expected_I_z = _section_props(
        n_eff, _BLADE_THICKNESS_MM, _PLATE_THICKNESS_MM
    )

    for elem in model.elements:
        assert elem.area_mm2 == expected_A, (
            f"Element {elem.name}: area_mm2={elem.area_mm2}, "
            f"expected {expected_A} "
            f"(n_eff={n_eff}, blade_thickness={_BLADE_THICKNESS_MM}, "
            f"plate_thickness={_PLATE_THICKNESS_MM})"
        )
        assert elem.inertia_mm4 == expected_I_z, (
            f"Element {elem.name}: inertia_mm4={elem.inertia_mm4}, "
            f"expected {expected_I_z} "
            f"(n_eff={n_eff}, blade_thickness={_BLADE_THICKNESS_MM}, "
            f"plate_thickness={_PLATE_THICKNESS_MM})"
        )


# ---------------------------------------------------------------------------
# Pin connectivity: stage_a connects mount → mid_carrier, stage_b connects mid_carrier → output
# ---------------------------------------------------------------------------

def test_pin_connectivity():
    """Connectivity: __stage_a connects mount → mid_carrier;
    __stage_b connects mid_carrier → output.
    """
    fixture = _compile_fixture()
    model = fixture["model"]

    elems_by_name = {e.name: e for e in model.elements}
    stage_a = elems_by_name["comp_para__stage_a"]
    stage_b = elems_by_name["comp_para__stage_b"]

    assert stage_a.node_a == "mount" and stage_a.node_b == "comp_para__mid_carrier", (
        f"__stage_a connectivity: expected mount → comp_para__mid_carrier, "
        f"got {stage_a.node_a} → {stage_a.node_b}"
    )
    assert stage_b.node_a == "comp_para__mid_carrier" and stage_b.node_b == "output", (
        f"__stage_b connectivity: expected comp_para__mid_carrier → output, "
        f"got {stage_b.node_a} → {stage_b.node_b}"
    )


# ---------------------------------------------------------------------------
# Pin mid_carrier position: midpoint of source and target body centroids
# ---------------------------------------------------------------------------

def test_pin_mid_carrier_position():
    """The __mid_carrier node position is the midpoint between source and
    target body centroids.

    Mount centroid: (5, 5) [from Region(0,0,10,10)].
    Output centroid: (5, 45) [from Region(0,40,10,50)].
    Expected mid_carrier: (5, 25) [midpoint].
    """
    fixture = _compile_fixture()
    model = fixture["model"]

    # Source (mount) and target (output) centroids.
    sx, sy = 5.0, 5.0     # mount centroid
    dx, dy = 5.0, 45.0    # output centroid
    expected_cx, expected_cy = 0.5 * (sx + dx), 0.5 * (sy + dy)

    nodes_by_name = {n.name: n for n in model.nodes}
    mid_carrier = nodes_by_name["comp_para__mid_carrier"]

    assert abs(mid_carrier.x_mm - expected_cx) < 1e-9, (
        f"mid_carrier x: expected {expected_cx}, got {mid_carrier.x_mm}"
    )
    assert abs(mid_carrier.y_mm - expected_cy) < 1e-9, (
        f"mid_carrier y: expected {expected_cy}, got {mid_carrier.y_mm}"
    )


# ---------------------------------------------------------------------------
# Smoke test: non-zero Young's modulus (material property)
# ---------------------------------------------------------------------------

def test_elements_have_nonzero_E():
    """Both elements must have E_mpa > 0 (material stiffness)."""
    fixture = _compile_fixture()
    model = fixture["model"]

    for elem in model.elements:
        assert elem.E_mpa > 0, (
            f"Element {elem.name} has E_mpa={elem.E_mpa}, expected > 0"
        )
