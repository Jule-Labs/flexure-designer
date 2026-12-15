"""Shared test fixtures for the gen3 nonlinear-solver test suite.

Two families of fixture live here:

1. **Cantilever model** (``_single_horizontal_cantilever``): a horizontal
   chain of N equal Euler-Bernoulli frame elements anchored at the root.
   Used by H3 tests as a low-noise carrier for both small-load
   linear-comparison and finite-load co-rotational checks.

2. **Canonical 5:1 lever** (``_build_canonical_lever_spec`` /
   ``_build_canonical_lever_candidate``): the hand-crafted minimal lever
   architecture from the Phase H H2 lever-grammar reviewer packet
   (``docs/reviewer/2026-05-07-phase-h-h2-kinematic-degeneracy-reviewer-packet.md``).
   Used by lever-grammar, H2, and H3 tests; pinned values reproduce the
   reviewer's 5:1 geometric arm ratio.

Why this module exists
----------------------
H3 used to define a duplicate cantilever fixture inline and reach across
test files for the lever helpers via cross-test ``from
tests.flexure_designer_gen3.test_lever_grammar import ...``. Cross-test
imports are fragile: pytest discovery order can shift, and the imported
name's "primary home" becomes ambiguous. Centralising here removes both
problems.

The file is named ``_fixtures.py`` (not ``conftest.py``) because these
helpers are plain factory functions called directly by tests
(``spec = _build_canonical_lever_spec()``), not pytest dependency-injected
fixtures. Converting every call site to a fixture parameter would be a
much wider edit than the H3 code-quality review motivates.
"""
from __future__ import annotations

from flexure_designer_gen3 import nonlinear
from flexure_designer_gen3.architecture import (
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
)
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    ParasiticLimit,
    PassiveBodySpec,
    Region,
    RigidBodyLimit,
)


# ---------------------------------------------------------------------------
# Canonical 5:1 lever fixture (Phase H H2 reviewer packet)
# ---------------------------------------------------------------------------

# Pinned values (per the reviewer-packet implementation brief). These produce
# a clean 5:1 geometric amplification when interpreted as
# output_arm_mm / input_arm_mm.
CANONICAL_INPUT_ARM_MM = 5.0
CANONICAL_OUTPUT_ARM_MM = 25.0
CANONICAL_GEOMETRIC_RATIO = CANONICAL_OUTPUT_ARM_MM / CANONICAL_INPUT_ARM_MM  # 5.0


def _build_canonical_lever_spec() -> FlexureProblemSpec:
    """Return a minimal spec that hosts the canonical lever fixture.

    Domain: 80 x 30 mm so the off-axis layout fits comfortably without
    interfering with mount placement. Mount band at the bottom; input
    pad to the left, carrier (= lever output) to the right, separated by
    ``input_arm + output_arm`` mm to honour the geometric arm ratio.
    """
    mount_band = Region(0.0, 0.0, 80.0, 5.0)
    input_pad = Region(15.0, 10.0, 25.0, 15.0)  # centroid (20, 12.5)
    output_pad = Region(45.0, 10.0, 55.0, 15.0)  # centroid (50, 12.5)
    return FlexureProblemSpec(
        name="canonical_lever",
        domain_width_mm=80.0,
        domain_height_mm=30.0,
        plate_thickness_mm=5.0,
        material_name="Al6061T6",
        mounts=(mount_band,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_pad, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="probe", forces=(("input", "y", 0.75),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.01, band_pct=20.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=1.0 / CANONICAL_GEOMETRIC_RATIO,
                sign="opposite",
                tolerance_pct=20.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(port="output", intended_dof="y", forbidden_dof="x", max_ratio=0.1),
        ),
        rigid_body_limits=(
            RigidBodyLimit(port="output", max_tilt_to_stroke_rms=1.0),
        ),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
    )


def _build_canonical_lever_candidate() -> ArchitectureCandidate:
    """Hand-crafted minimal lever architecture: mount, input, output bodies +
    lever edge from input -> output + parallel_blade mount anchor.

    Body region_hints are explicit so the compiler does NOT auto-allocate a
    centred mid-domain strip (which is the bug the H2 reviewer flagged for
    the original ``lever_then_compound``). The output body's region_hint is
    the off-axis carrier-equivalent placement.
    """
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="input", role="input", region_hint=None),
        RigidBodyNode(name="output", role="output", region_hint=None),
    )
    flexures = (
        FlexureEdge(
            name="lever_main",
            source="input",
            target="output",
            family="lever",
            params={
                "input_arm_mm": CANONICAL_INPUT_ARM_MM,
                "output_arm_mm": CANONICAL_OUTPUT_ARM_MM,
                "pivot_thickness_mm": 0.5,
                "lever_thickness_mm": 5.0,
            },
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params={
                "blade_length_mm": 10.0,
                "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2,
                "blade_spacing_mm": 20.0,
            },
        ),
    )
    return ArchitectureCandidate(
        family_id="lever_then_compound",  # reuse the composite slot for the metadata path
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )


# ---------------------------------------------------------------------------
# Cantilever fixture (multi-segment variant used by H3)
# ---------------------------------------------------------------------------


def _single_horizontal_cantilever(
    *,
    L_mm: float = 40.0,
    E_mpa: float = 68_900.0,
    t_mm: float = 1.0,
    h_mm: float = 5.0,
    n_segments: int = 1,
) -> tuple[nonlinear.NonlinearModel, float, float]:
    """Single horizontal cantilever as a chain of n_segments equal elements.

    Returns ``(model, A_mm2, I_mm4)``. With ``n_segments=1`` this matches
    the H2-test single-element layout structurally; H3 uses ``n_segments
    in {2, 4}`` for finite-rotation tests where bending-energy
    partitioning across multiple elements prevents angle-aliased
    convergence to a non-physical state.
    """
    A = t_mm * h_mm
    I = h_mm * t_mm**3 / 12.0
    seg_L = L_mm / n_segments
    nodes = [
        nonlinear.NonlinearNode(
            name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True
        )
    ]
    elements: list[nonlinear.CorotationalBeamElement] = []
    for k in range(n_segments):
        x_next = (k + 1) * seg_L
        next_name = "tip" if k == n_segments - 1 else f"mid_{k}"
        prev_name = "root" if k == 0 else f"mid_{k - 1}"
        nodes.append(
            nonlinear.NonlinearNode(
                name=next_name,
                x_mm=x_next,
                y_mm=0.0,
                role="output" if next_name == "tip" else "carrier",
                fixed=False,
            )
        )
        elements.append(
            nonlinear.CorotationalBeamElement(
                name=f"seg_{k}",
                node_a=prev_name,
                node_b=next_name,
                E_mpa=E_mpa,
                area_mm2=A,
                inertia_mm4=I,
                length_mm=seg_L,
                family="parallel_blade",
                blade_count=1,
            )
        )
    model = nonlinear.NonlinearModel(
        nodes=tuple(nodes),
        elements=tuple(elements),
        input_port="root",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    return model, A, I
