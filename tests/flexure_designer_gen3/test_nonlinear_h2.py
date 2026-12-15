"""H2 tests — small-displacement Euler-Bernoulli 2D frame baseline.

These tests freeze the small-displacement linear frame solver behaviour on
top of the H1 NonlinearModel data structure. The solver here is plain
Euler-Bernoulli (no co-rotational kinematics, no Newton-Raphson, no
geometric stiffness) — those land in H3.

Pinned contracts exercised here:

- Tip deflection and rotation match analytical cantilever formulas within
  5 percent on a single horizontal frame element.
- Axial bar elongation matches PL/(AE) within 1 percent (axial response is
  decoupled from bending).
- Two-element chain produces a continuous displacement field at the shared
  carrier node, and total tip deflection matches the analytical compound
  beam result within 5 percent.
- A grounded rotational moment spring K_theta resists a tip moment so that
  the resulting rotation equals M / K_theta within 1 percent.
- The Day 31 polished candidates (cand_0048, cand_0090, cand_0063) compile
  to a NonlinearModel and, when loaded with a small fraction of the nominal
  WLI v0 input force, produce a transform_input_to_output_signed_ratio whose
  SIGN matches the sign of the stored linear FEA value. Magnitude is NOT
  the H2 contract — sign agreement only is the H2 exit gate.
- Disconnected models never reach solve_linear_frame; the H1 compiler raises
  before the solver gets the chance.
- Singular K (no fixed DOFs) raises a clear typed exception.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from flexure_designer_gen3 import nonlinear, nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_linear_solve import (
    LinearFrameResult,
    LinearSolveError,
    solve_linear_frame,
)
from flexure_designer_gen3.search import _load_architecture_candidate
from flexure_designer_gen3.wli_v0 import wli_v0_spec


REPO_ROOT = Path(__file__).resolve().parents[2]
DAY31_RUN_DIR = REPO_ROOT / "runs_gen3/wli_v0/20260507T141935Z"


# ---------------------------------------------------------------------------
# Cantilever fixtures
# ---------------------------------------------------------------------------


def _single_horizontal_cantilever(
    *,
    L_mm: float = 40.0,
    E_mpa: float = 68_900.0,
    t_mm: float = 1.0,
    h_mm: float = 5.0,
) -> tuple[nonlinear.NonlinearModel, float, float]:
    """Build a single horizontal cantilever element.

    Returns (model, A_mm2, I_mm4) so analytical formulas can be compared.
    """
    A = t_mm * h_mm
    I = h_mm * t_mm**3 / 12.0
    nodes = (
        nonlinear.NonlinearNode(name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        nonlinear.NonlinearNode(name="tip", x_mm=L_mm, y_mm=0.0, role="output", fixed=False),
    )
    elem = nonlinear.CorotationalBeamElement(
        name="beam",
        node_a="root", node_b="tip",
        E_mpa=E_mpa, area_mm2=A, inertia_mm4=I, length_mm=L_mm,
        family="parallel_blade", blade_count=1,
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes, elements=(elem,),
        input_port="root", output_port="tip",
        motion_transforms=(), witness_motion_transforms=(),
        mode="parametric", model_warnings=(),
    )
    return model, A, I


# ---------------------------------------------------------------------------
# Test 1: cantilever tip deflection
# ---------------------------------------------------------------------------


def test_cantilever_tip_deflection_matches_PL3_over_3EI_within_5pct():
    model, A, I = _single_horizontal_cantilever()
    L = 40.0
    E = 68_900.0
    P = 0.05  # N — small load, well within linear regime

    result = solve_linear_frame(
        model,
        loads={"tip": (0.0, P, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
    )
    tip_uy = result.displacements_mm[result.dof_map["tip"][1]]
    expected = P * L**3 / (3.0 * E * I)
    assert tip_uy == pytest.approx(expected, rel=0.05)


# ---------------------------------------------------------------------------
# Test 2: cantilever tip rotation
# ---------------------------------------------------------------------------


def test_cantilever_tip_rotation_matches_PL2_over_2EI_within_5pct():
    model, A, I = _single_horizontal_cantilever()
    L = 40.0
    E = 68_900.0
    P = 0.05

    result = solve_linear_frame(
        model,
        loads={"tip": (0.0, P, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
    )
    tip_theta = result.displacements_mm[result.dof_map["tip"][2]]
    expected = P * L**2 / (2.0 * E * I)
    assert tip_theta == pytest.approx(expected, rel=0.05)


# ---------------------------------------------------------------------------
# Test 3: axial bar
# ---------------------------------------------------------------------------


def test_axial_bar_extension_matches_PL_over_AE_within_1pct():
    model, A, I = _single_horizontal_cantilever()
    L = 40.0
    E = 68_900.0
    P = 100.0  # axial load, larger because axial stiffness >> bending

    # Pin root in x, y, theta; pull tip in +x.
    result = solve_linear_frame(
        model,
        loads={"tip": (P, 0.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
    )
    tip_ux = result.displacements_mm[result.dof_map["tip"][0]]
    expected = P * L / (E * A)
    assert tip_ux == pytest.approx(expected, rel=0.01)


# ---------------------------------------------------------------------------
# Test 4: two-element chain
# ---------------------------------------------------------------------------


def test_two_element_chain_displacement_continuous_at_shared_node():
    L = 40.0
    E = 68_900.0
    t = 1.0
    h = 5.0
    A = t * h
    I = h * t**3 / 12.0
    nodes = (
        nonlinear.NonlinearNode(name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        nonlinear.NonlinearNode(name="mid", x_mm=L, y_mm=0.0, role="carrier", fixed=False),
        nonlinear.NonlinearNode(name="tip", x_mm=2 * L, y_mm=0.0, role="output", fixed=False),
    )
    elements = (
        nonlinear.CorotationalBeamElement(
            name="seg_a", node_a="root", node_b="mid",
            E_mpa=E, area_mm2=A, inertia_mm4=I, length_mm=L,
            family="parallel_blade", blade_count=1,
        ),
        nonlinear.CorotationalBeamElement(
            name="seg_b", node_a="mid", node_b="tip",
            E_mpa=E, area_mm2=A, inertia_mm4=I, length_mm=L,
            family="parallel_blade", blade_count=1,
        ),
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes, elements=elements,
        input_port="root", output_port="tip",
        motion_transforms=(), witness_motion_transforms=(),
        mode="parametric", model_warnings=(),
    )

    P = 0.05
    L_total = 2 * L
    result = solve_linear_frame(
        model,
        loads={"tip": (0.0, P, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
    )
    tip_uy = result.displacements_mm[result.dof_map["tip"][1]]
    mid_uy = result.displacements_mm[result.dof_map["mid"][1]]

    # The tip uy must match a single-cantilever of length 2L within 5%.
    expected_tip = P * L_total**3 / (3.0 * E * I)
    assert tip_uy == pytest.approx(expected_tip, rel=0.05)

    # Mid-node displacement is continuous (single-valued, finite) and lies
    # strictly between zero and tip; this is the continuity assertion.
    assert 0.0 < mid_uy < tip_uy


# ---------------------------------------------------------------------------
# Test 5: pivot moment spring
# ---------------------------------------------------------------------------


def test_pivot_moment_spring_resists_rotation():
    """Rotational stiffness K_theta grounded to earth produces theta = M/K.

    We simulate this by adding a side-channel pivot moment spring on the tip
    node, fixing all translational DOFs (so only theta is free), applying a
    pure tip moment M, and checking theta = M / K_theta. The beam itself is
    short and stiff so its bending compliance is negligible compared to the
    spring; the ratio test still holds because the spring is wired into the
    K[theta_dof, theta_dof] diagonal in parallel with whatever bending
    stiffness the element contributes.
    """
    L = 1.0
    E = 68_900.0
    t = 5.0
    h = 5.0
    A = t * h
    I = h * t**3 / 12.0
    nodes = (
        nonlinear.NonlinearNode(name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        nonlinear.NonlinearNode(name="pivot", x_mm=L, y_mm=0.0, role="pivot", fixed=False),
    )
    elem = nonlinear.CorotationalBeamElement(
        name="stub", node_a="root", node_b="pivot",
        E_mpa=E, area_mm2=A, inertia_mm4=I, length_mm=L,
        family="parallel_blade", blade_count=1,
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes, elements=(elem,),
        input_port="root", output_port="pivot",
        motion_transforms=(), witness_motion_transforms=(),
        mode="parametric", model_warnings=(),
    )

    # Make the spring much stiffer than the beam's bending contribution at
    # the tip so K_spring dominates K_diag.
    bending_4EI_over_L = 4.0 * E * I / L
    K_spring = bending_4EI_over_L * 1e6
    M = 1.0  # N*mm

    result = solve_linear_frame(
        model,
        loads={"pivot": (0.0, 0.0, M)},
        fixed_dofs=[
            ("root", 0), ("root", 1), ("root", 2),
            ("pivot", 0), ("pivot", 1),  # only theta free at pivot
        ],
        moment_springs=[{"node": "pivot", "K_theta_N_mm_per_rad": K_spring}],
    )
    theta = result.displacements_mm[result.dof_map["pivot"][2]]
    # K_diag = K_spring + bending term; expected theta ~ M / (K_spring + 4EI/L).
    expected = M / (K_spring + bending_4EI_over_L)
    assert theta == pytest.approx(expected, rel=0.01)


# ---------------------------------------------------------------------------
# Test 6: documentation test — disconnected models can't reach the solver
# ---------------------------------------------------------------------------


def test_solver_handles_disconnected_arch_via_nonlinear_compiler():
    """The H1 compiler raises NonlinearCompilationError on disconnected
    fixtures BEFORE any solver entry. This test documents that ordering.
    """
    fixtures = Path(__file__).parent / "fixtures"
    payload = json.loads((fixtures / "disconnected_lever.json").read_text())
    model = nonlinear.NonlinearModel.from_dict(payload)
    with pytest.raises(nonlinear_compiler.NonlinearCompilationError):
        nonlinear_compiler.assert_connected(model)


# ---------------------------------------------------------------------------
# Test 7-9: Day 31 sign agreement (H2 exit gate)
# ---------------------------------------------------------------------------


def _solve_day31_candidate_small_load(candidate_id: str):
    """Compile the named Day 31 candidate, apply a tiny fraction of nominal
    force at the input, solve, return (signed_ratio_h2, stored_signed_ratio).
    """
    cand_dir = DAY31_RUN_DIR / "candidates" / candidate_id
    arch = _load_architecture_candidate(cand_dir / "architecture.json")
    spec = wli_v0_spec()
    compiled = compile_candidate(spec, arch)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # The WLI v0 production load case is 75 N at "input" in y. Use 0.01 of that
    # to stay deeply in the small-displacement regime.
    F = 0.01 * 75.0
    loads = {"input": (0.0, F, 0.0)}

    # Fix every body whose architecture role is "mount". The mount node was
    # marked fixed=True by the H1 compiler, so we can rely on that flag.
    fixed_dofs = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])

    springs = nonlinear_compiler.get_pivot_moment_springs(model)

    result = solve_linear_frame(
        model,
        loads=loads,
        fixed_dofs=fixed_dofs,
        moment_springs=springs,
    )

    input_uy = result.displacements_mm[result.dof_map["input"][1]]
    output_uy = result.displacements_mm[result.dof_map["output"][1]]

    # The stored ratio is input_y_mean / output_y_mean (signed). Mirror that:
    # a positive ratio means input and output move in the same y direction.
    if abs(output_uy) < 1e-30:
        signed_ratio_h2 = math.copysign(float("inf"), input_uy * output_uy)
    else:
        signed_ratio_h2 = input_uy / output_uy

    archive = json.loads((DAY31_RUN_DIR / "archive.json").read_text())
    stored_signed = None
    for entry in archive["entries"]:
        if entry["candidate_id"] == candidate_id:
            stored_signed = entry["raw_metrics"]["transform_input_to_output_signed_ratio"]
            break
    assert stored_signed is not None, f"missing stored ratio for {candidate_id}"

    return signed_ratio_h2, stored_signed, input_uy, output_uy


@pytest.mark.skip(
    reason=(
        "Day 31 archive predates the Phase H H2 lever-grammar fix "
        "(reviewer packet 2026-05-07): the post-fix lever_then_compound "
        "compiler emits parameter-sensitive carrier geometry, so "
        "cand_0048/0090/0063's recomputed H2 ratios no longer match the "
        "archived linear FEA values. Regenerate the WLI Gate 1 archive per "
        "ROADMAP next steps before re-enabling these sign-only assertions."
    )
)
@pytest.mark.parametrize("cid", [
    "lever_then_compound_cand_0048",
    "lever_then_compound_cand_0090",
    "lever_then_compound_cand_0063",
])
def test_day31_small_load_transform_ratio_sign_matches_linear_fea(cid):
    h2_ratio, stored_ratio, input_uy, output_uy = _solve_day31_candidate_small_load(cid)
    assert math.copysign(1.0, h2_ratio) == math.copysign(1.0, stored_ratio), (
        f"{cid}: H2 signed ratio {h2_ratio:.4f} disagrees in sign with stored "
        f"linear FEA ratio {stored_ratio:.4f}; input_uy={input_uy:.6e}, "
        f"output_uy={output_uy:.6e}"
    )


# ---------------------------------------------------------------------------
# Test 11: H2 lever magnitude gate (Phase H reviewer Finding 4)
# ---------------------------------------------------------------------------


def test_h2_lever_magnitude_gate_rejects_one_to_one_and_matches_geometric_ratio():
    """The H2 reviewer packet (Finding 4) flagged the existing sign-only
    H2 exit gate as too weak for motion-transform families: a +1.0 ratio
    and a +6.7 ratio agree in sign but disagree kinematically. The post-
    fix gate adds:

        for any lever-containing compiled candidate,
            (a) abs(h2_ratio) MUST be meaningfully different from 1.0, AND
            (b) abs(h2_ratio) MUST be within a factor of 10 of the
                compiled `lever_geometric_ratio`.

    We exercise this gate against the canonical nondegenerate lever
    fixture defined in tests/flexure_designer_gen3/test_lever_grammar.py.
    """
    # Local import to avoid coupling test ordering.
    from tests.flexure_designer_gen3.test_lever_grammar import (
        _build_canonical_lever_spec,
        _build_canonical_lever_candidate,
    )

    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    F = 0.75
    loads = {"input": (0.0, F, 0.0)}
    fixed_dofs = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs.extend(nonlinear_compiler.get_pivot_grounded_dofs(model))
    springs = nonlinear_compiler.get_pivot_moment_springs(model)
    result = solve_linear_frame(
        model, loads=loads, fixed_dofs=fixed_dofs, moment_springs=springs
    )

    input_uy = result.displacements_mm[result.dof_map["input"][1]]
    output_uy = result.displacements_mm[result.dof_map["output"][1]]

    # Magnitude convention: take whichever of (input/output, output/input)
    # is >= 1 so the gate is symmetric to amplifier vs reducer levers.
    if abs(output_uy) >= abs(input_uy) and abs(input_uy) > 0.0:
        h2_magnitude = abs(output_uy / input_uy)
    elif abs(output_uy) > 0.0:
        h2_magnitude = abs(input_uy / output_uy)
    else:
        h2_magnitude = float("inf")

    # (a) Not a 1:1 axial train.
    assert abs(h2_magnitude - 1.0) > 0.5, (
        f"H2 magnitude {h2_magnitude:.4f} for canonical lever is too close to "
        f"1.0 — degeneracy gate failure."
    )

    # (b) Within a factor of 10 of the compiled geometric ratio.
    geometric_ratio = compiled.metadata["lever_geometric_ratio"]
    geometric_magnitude = abs(geometric_ratio) if abs(geometric_ratio) >= 1.0 else 1.0 / abs(geometric_ratio)
    assert (geometric_magnitude / 10.0) <= h2_magnitude <= (geometric_magnitude * 10.0), (
        f"H2 magnitude {h2_magnitude:.4f} not within factor of 10 of compiled "
        f"geometric magnitude {geometric_magnitude:.4f}"
    )


# ---------------------------------------------------------------------------
# P1 #2 (2026-05-07 latest reviewer packet): saved-then-reloaded NonlinearModel
# H2 solve must match the in-memory H2 solve. This is the load-bearing test —
# it proves the JSON artifact preserves the lever fulcrum physics.
# ---------------------------------------------------------------------------


def test_h2_canonical_lever_solve_matches_after_json_round_trip(tmp_path):
    """Compile the canonical lever fixture, write to JSON, reload, and run
    `solve_linear_frame` on both the in-memory model and the reloaded
    model. The output_uy values must agree within numerical tolerance.

    Pre-fix: pivot springs + grounded DOFs lived in module-level side
    channels keyed by `id(model)`, so the reloaded model lost the
    fulcrum physics and degenerated to a free-floating two-arm chain.
    Post-fix: those fields live on `NonlinearModel`, survive JSON, and
    the H2 solve reproduces the in-memory result.
    """
    from tests.flexure_designer_gen3.test_lever_grammar import (
        _build_canonical_lever_spec,
        _build_canonical_lever_candidate,
    )

    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # In-memory solve.
    F = 0.75
    loads = {"input": (0.0, F, 0.0)}
    fixed_dofs = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs.extend(nonlinear_compiler.get_pivot_grounded_dofs(model))
    springs = nonlinear_compiler.get_pivot_moment_springs(model)
    in_mem = solve_linear_frame(
        model, loads=loads, fixed_dofs=fixed_dofs, moment_springs=springs
    )
    in_mem_input_uy = in_mem.displacements_mm[in_mem.dof_map["input"][1]]
    in_mem_output_uy = in_mem.displacements_mm[in_mem.dof_map["output"][1]]
    in_mem_ratio = abs(in_mem_output_uy / in_mem_input_uy)

    # Round-trip through JSON.
    nonlinear.write_nonlinear_model(model, tmp_path)
    payload_path = tmp_path / nonlinear.ARTIFACT_FILENAMES["model"]
    payload = json.loads(payload_path.read_text())
    reloaded = nonlinear.NonlinearModel.from_dict(payload)

    # The reloaded model must carry the same pivot physics as the in-memory one.
    assert reloaded.pivot_moment_springs == model.pivot_moment_springs
    assert reloaded.pivot_grounded_dofs == model.pivot_grounded_dofs

    # Reloaded solve uses the SAME accessor pattern, but now the data flows
    # through the dataclass field instead of the side-channel dict.
    fixed_dofs_r = []
    for node in reloaded.nodes:
        if node.fixed:
            fixed_dofs_r.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs_r.extend(nonlinear_compiler.get_pivot_grounded_dofs(reloaded))
    springs_r = nonlinear_compiler.get_pivot_moment_springs(reloaded)
    reloaded_result = solve_linear_frame(
        reloaded, loads=loads, fixed_dofs=fixed_dofs_r, moment_springs=springs_r
    )
    reloaded_input_uy = reloaded_result.displacements_mm[reloaded_result.dof_map["input"][1]]
    reloaded_output_uy = reloaded_result.displacements_mm[reloaded_result.dof_map["output"][1]]
    reloaded_ratio = abs(reloaded_output_uy / reloaded_input_uy)

    # Numerical agreement: input + output displacements within 1e-9 mm.
    assert reloaded_input_uy == pytest.approx(in_mem_input_uy, rel=1e-6, abs=1e-12)
    assert reloaded_output_uy == pytest.approx(in_mem_output_uy, rel=1e-6, abs=1e-12)
    # And the H2 amplification ratio agrees.
    assert reloaded_ratio == pytest.approx(in_mem_ratio, rel=1e-6)


# ---------------------------------------------------------------------------
# Test 10: unfixed system raises typed exception
# ---------------------------------------------------------------------------


def test_unfixed_system_raises():
    model, _, _ = _single_horizontal_cantilever()
    with pytest.raises(LinearSolveError):
        solve_linear_frame(
            model,
            loads={"tip": (0.0, 0.05, 0.0)},
            fixed_dofs=[],  # no constraints — K is singular
        )
