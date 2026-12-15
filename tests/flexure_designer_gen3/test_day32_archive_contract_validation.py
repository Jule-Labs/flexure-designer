"""Day 32 archive contract-validation regression tests.

Reviewer Finding 2 (`docs/reviewer/2026-05-07-gen3-day32-phaseh-h3-reviewer-packet.md`)
flagged that the Day 32 contract-validation log relied on a transient
``/tmp/h2_spotcheck.py`` script that future reviewers cannot rerun. These
tests preserve the exact two assertions the spotcheck made, so the
research-audit trail is reproducible from the repo:

1. **Artifact truth** — for each of the four spotchecked candidates, the saved
   carrier centroid in ``architecture.json`` equals
   ``input_centroid_x + sign * (lever_input_moment_arm_mm + lever_output_moment_arm_mm)``
   (with sign chosen by ``pivot_x`` vs ``input_centroid_x``) within 0.01 mm.

2. **H2 lever-stage magnitude** — recompiling each candidate via
   ``compile_candidate`` + ``compile_nonlinear_model(PARAMETRIC)`` and solving
   ``solve_linear_frame`` with the same WLI v0 small-load convention used by
   the Day 31 H2 sign tests yields a lever-stage magnitude
   ``max(|input_y/carrier_y|, |carrier_y/input_y|)`` between 1.5 and 10
   (i.e. clearly not 1:1, within order of magnitude of the compiled ~2:1
   geometric ratio) AND ``carrier_y * input_y < 0`` (opposite-direction
   class-1 lever signal: carrier on the opposite side of the pivot from the
   input moves opposite the input under a +y input load).

The archive directory is pinned by module-level constant ``DAY32_ARCHIVE``.
If the archive is missing the tests skip cleanly — this is a research-audit
contract, not a hard CI dependency.

Magnitude convention note: the contract-validation log table reports
``|carrier_y / input_y|`` ~ 2.0 by computing the *symmetric* magnitude
``max(|a/b|, |b/a|)`` (matching the existing H2 lever-magnitude gate fixture
``test_h2_lever_magnitude_gate_rejects_one_to_one_and_matches_geometric_ratio``).
The Day 32 candidates are *reducer* levers with raw ``|carrier_y/input_y|``
~ 0.5; the symmetric convention produces the ~2.0 figure that appears in the
log and the reviewer packet. We use the symmetric convention here so the
assertion mirrors the existing H2 test's rejection of degenerate 1:1 axial
trains.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flexure_designer_gen3 import nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.search import _load_architecture_candidate
from flexure_designer_gen3.wli_v0 import wli_v0_spec


REPO_ROOT = Path(__file__).resolve().parents[2]
DAY32_ARCHIVE = REPO_ROOT / "runs_gen3/wli_v0/20260507T211917Z"

SPOTCHECK_CANDIDATES = (
    "lever_then_compound_cand_0090",
    "lever_then_compound_cand_0089",
    "lever_then_compound_cand_0057",
    "lever_then_compound_cand_0079",
)

# WLI v0 input passive body region is x in [35, 45], y in [8, 14] -> centroid (40, 11).
WLI_V0_INPUT_CENTROID_X_MM = 40.0

# Mirror the Day 31 H2 sign-test load convention: 1% of the 75 N nominal WLI v0
# input force, applied in +y at the input port.
H2_NOMINAL_FORCE_N = 75.0
H2_SMALL_LOAD_FRACTION = 0.01
H2_SMALL_LOAD_N = H2_SMALL_LOAD_FRACTION * H2_NOMINAL_FORCE_N  # 0.75 N

CARRIER_CENTROID_TOL_MM = 0.01

# Lever-stage magnitude bounds: clearly non-1:1 (lower bound 1.5), within an
# order of magnitude of the compiled ~2:1 geometric ratio (upper bound 10).
H2_LEVER_MAG_LOWER = 1.5
H2_LEVER_MAG_UPPER = 10.0


def _skip_if_archive_missing() -> None:
    if not DAY32_ARCHIVE.exists():
        pytest.skip(
            f"Day 32 contract-validation archive missing: {DAY32_ARCHIVE} "
            "(this test is a research-audit contract, not a hard CI gate; "
            "regenerate via scripts/run_gen3_wli_v0.py to re-enable)."
        )


def _load_arch_payload(candidate_id: str) -> dict:
    return json.loads(
        (DAY32_ARCHIVE / "candidates" / candidate_id / "architecture.json").read_text()
    )


def _carrier_centroid_xy(arch_payload: dict) -> tuple[float, float]:
    carrier = next(b for b in arch_payload["bodies"] if b.get("role") == "carrier")
    rh = carrier["region_hint"]
    return 0.5 * (rh["x0"] + rh["x1"]), 0.5 * (rh["y0"] + rh["y1"])


def _expected_carrier_centroid_x(arch_payload: dict) -> float:
    md = arch_payload["compiler_metadata"]
    in_arm = md["lever_input_moment_arm_mm"]
    out_arm = md["lever_output_moment_arm_mm"]
    pivot_x = md["lever_provenance"][0]["pivot_x_mm"]
    sign = 1.0 if pivot_x > WLI_V0_INPUT_CENTROID_X_MM else -1.0
    return WLI_V0_INPUT_CENTROID_X_MM + sign * (in_arm + out_arm)


def _solve_day32_candidate_h2(candidate_id: str) -> tuple[float, float, float]:
    """Return ``(input_uy, carrier_uy, output_uy)`` from the small-load H2 solve.

    Mirrors the load case used by the existing Day 31 H2 sign tests in
    ``test_nonlinear_h2.py::_solve_day31_candidate_small_load`` and the
    canonical-lever H2 magnitude gate fixture: 0.75 N at the input in +y,
    every ``fixed=True`` node clamped, plus pivot springs and pivot grounded
    DOFs from the H1 accessors.
    """
    arch_path = DAY32_ARCHIVE / "candidates" / candidate_id / "architecture.json"
    arch = _load_architecture_candidate(arch_path)
    spec = wli_v0_spec()
    compiled = compile_candidate(spec, arch)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    loads = {"input": (0.0, H2_SMALL_LOAD_N, 0.0)}
    fixed_dofs: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed_dofs.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    fixed_dofs.extend(nonlinear_compiler.get_pivot_grounded_dofs(model))
    springs = nonlinear_compiler.get_pivot_moment_springs(model)

    result = solve_linear_frame(
        model, loads=loads, fixed_dofs=fixed_dofs, moment_springs=springs
    )
    input_uy = result.displacements_mm[result.dof_map["input"][1]]
    carrier_uy = result.displacements_mm[result.dof_map["carrier"][1]]
    output_uy = result.displacements_mm[result.dof_map["output"][1]]
    return input_uy, carrier_uy, output_uy


def _symmetric_magnitude(a: float, b: float) -> float:
    """Return ``max(|a/b|, |b/a|)``; raises if either side is zero.

    Matches the magnitude convention used by
    ``test_h2_lever_magnitude_gate_rejects_one_to_one_and_matches_geometric_ratio``
    so this test agrees with the existing H2 gate fixture on amplifier-vs-
    reducer levers.
    """
    if a == 0.0 or b == 0.0:
        raise AssertionError(f"degenerate magnitude inputs a={a} b={b}")
    return max(abs(a / b), abs(b / a))


# ---------------------------------------------------------------------------
# Test 1: artifact truth — saved carrier centroid matches metadata-derived expected
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("candidate_id", SPOTCHECK_CANDIDATES)
def test_day32_artifact_truth_carrier_centroid_matches_metadata(candidate_id: str):
    """Saved ``architecture.json`` carrier centroid must match the metadata-
    derived expected centroid for each spotchecked Day 32 candidate.

    Pre-fix (Day 31): carrier ``region_hint`` was ``None`` and the compiler
    default-placed the carrier at domain center, colinear with input/output
    -> zero moment arm, architecturally 1:1.

    Post-fix (Day 32): the compiler's family-specific off-axis lever layout
    writes a carrier ``region_hint`` whose centroid satisfies
    ``cx = input_cx + sign * (in_arm + out_arm)``, so the persisted artifact
    faithfully reproduces the geometry the compiler actually used.
    """
    _skip_if_archive_missing()

    arch_payload = _load_arch_payload(candidate_id)
    cx_saved, _cy_saved = _carrier_centroid_xy(arch_payload)
    cx_expected = _expected_carrier_centroid_x(arch_payload)

    diff = cx_saved - cx_expected
    assert abs(diff) < CARRIER_CENTROID_TOL_MM, (
        f"{candidate_id}: saved carrier centroid_x={cx_saved:.6f} mm disagrees "
        f"with metadata-derived expected={cx_expected:.6f} mm by {diff:+.6f} mm "
        f"(tolerance {CARRIER_CENTROID_TOL_MM} mm)."
    )


# ---------------------------------------------------------------------------
# Test 2: H2 lever-stage magnitude is a real class-1 lever
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("candidate_id", SPOTCHECK_CANDIDATES)
def test_day32_h2_lever_stage_magnitude_is_real_class_1_lever(candidate_id: str):
    """The Day 32 lever stage must show a real, non-1:1 kinematic signal at
    the input -> carrier stage when re-evaluated under the H2 small-load
    convention, and the carrier must move *opposite* the input (class-1
    lever fingerprint).

    Magnitude bound is symmetric (see ``_symmetric_magnitude``) and chosen
    deliberately wide: lower bound 1.5 rejects the Day 31 1:1 axial-train
    degeneracy, upper bound 10 keeps within an order of magnitude of the
    compiled ~2:1 geometric ratio.
    """
    _skip_if_archive_missing()

    input_uy, carrier_uy, _output_uy = _solve_day32_candidate_h2(candidate_id)

    # Opposite-direction class-1 lever: carrier on the opposite side of the
    # pivot from the input moves opposite the input under a +y input load.
    assert input_uy * carrier_uy < 0.0, (
        f"{candidate_id}: input_uy={input_uy:+.6e} mm and "
        f"carrier_uy={carrier_uy:+.6e} mm have the SAME sign — this is the "
        "Day 31 architecturally-degenerate fingerprint, not a real class-1 "
        "lever. The Phase H grammar fix should have made carrier and input "
        "move in opposite y-directions."
    )

    mag = _symmetric_magnitude(input_uy, carrier_uy)
    assert H2_LEVER_MAG_LOWER < mag < H2_LEVER_MAG_UPPER, (
        f"{candidate_id}: lever-stage magnitude max(|in/c|,|c/in|)={mag:.4f} "
        f"is outside the contract-validation band "
        f"({H2_LEVER_MAG_LOWER}, {H2_LEVER_MAG_UPPER}); "
        f"input_uy={input_uy:+.6e} mm, carrier_uy={carrier_uy:+.6e} mm. "
        "Expected ~2.0 (compiled lever_geometric_ratio ~ 0.5)."
    )
