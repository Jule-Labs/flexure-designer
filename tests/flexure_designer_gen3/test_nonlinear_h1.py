"""H1 tests for the Phase H nonlinear beam compiler.

These tests freeze the per-family compilation rules and the section-property
formulas for the co-rotational beam graph. No solver math runs here; the
solver tests live in H2/H3.

Pinned decisions exercised by these tests (per
``docs/superpowers/plans/2026-05-07-phase-h-merged.md`` and the H1 dispatch
brief):

- ``n_blade_pairs`` interpretation (family-specific, as of Q45 Day 49):
  - ``compound_parallelogram``: ``n_blade_pairs`` = effective blade count (direct scaling).
  - ``parallel_blade``: ``n_blade_pairs`` = physical pairs; N = 2 × n_blade_pairs blades emitted.
  - See `docs/experiments/2026-05-09-gen3-v1-day49-q45-parallel-blade-compiler.md`.
- Section properties use ``A = n * t * h`` and ``I_z = n * h * t**3 / 12``
  with ``t = blade_thickness_mm`` (in-plane) and ``h = plate_thickness_mm``.
  ``I_z`` MUST use ``t**3`` (in-plane thickness), NOT ``h**3``.
- ``compound_parallelogram`` emits two stage elements meeting at a carrier
  node. Each stage element has ``length = blade_length / 2``.
- ``lever`` emits two elements meeting at a pivot node, with the pivot's
  ``theta`` constrained by a moment spring ``K_theta = E * I_pivot / L_pivot``.
- ``parallel_blade`` emits N = 2 × n_blade_pairs individual blade elements
  (Q45 dedicated compiler). Other families (``folded_beam``, ``bridge``,
  ``double_compound``) map to a single fallback element with a ``model_warnings``
  entry naming the family.
- ``density_calibrated`` mode scales section properties by the mean of the
  polished density inside the corresponding flexure region.
- A disconnected architecture raises a typed exception, exercised via the
  H0 disconnected fixture.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from flexure_designer_gen3 import nonlinear, nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import (
    build_composite_candidate,
    build_primitive_candidate,
)
from flexure_designer_gen3.schemas import sample_default_params
from flexure_designer_gen3.wli_v0 import wli_v0_spec


FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _compile_lever_then_compound():
    """Build and compile a default lever_then_compound candidate.

    Phase H H2 grammar fix: the spec is passed to ``build_composite_candidate``
    so the carrier body receives a region_hint that yields a non-degenerate
    lever (perpendicular moment arm > 0). Tests that exercise the compiled
    H1 model rely on this; without the spec the H1 ``LeverGeometryMismatch``
    fires by design.
    """
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound", spec=spec)
    compiled = compile_candidate(spec, candidate)
    return spec, candidate, compiled


def _compile_primitive(family: str):
    """Build and compile a default primitive candidate of the given family."""
    spec = wli_v0_spec()
    params = sample_default_params(family)
    candidate = build_primitive_candidate(family, params)
    compiled = compile_candidate(spec, candidate)
    return spec, candidate, compiled


def _find_elements_by_family(model: nonlinear.NonlinearModel, family: str):
    return [e for e in model.elements if e.family == family]


# ---------------------------------------------------------------------------
# Test 1: lever_then_compound emits one lever element + two compound stage
# elements + a carrier node, with correct A / I_z values.
# ---------------------------------------------------------------------------

def test_compile_lever_then_compound_parametric_emits_three_elements():
    spec, candidate, compiled = _compile_lever_then_compound()
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Two compound stages
    compound_elems = _find_elements_by_family(model, "compound_parallelogram")
    assert len(compound_elems) == 2, (
        f"expected 2 compound stage elements, got {len(compound_elems)}"
    )

    # One or two lever elements; the headline mapping is two-element-with-pivot
    # but the brief permits a single-element offset-fulcrum mapping. Either is
    # fine, but at minimum one lever element must be present.
    lever_elems = _find_elements_by_family(model, "lever")
    assert len(lever_elems) >= 1

    # A carrier node must be present (auto-generated between the two compound
    # stages).
    carrier_nodes = [n for n in model.nodes if n.role == "carrier"]
    assert any(n.role == "carrier" for n in model.nodes), (
        "expected at least one carrier-role node between compound stages"
    )

    # Section property check on a compound stage. Pull values from the
    # underlying edge to verify the formula.
    cp_edge = next(
        e for e in candidate.flexures if e.family == "compound_parallelogram"
    )
    n_eff = cp_edge.params["n_blade_pairs"]  # Option 1
    t = cp_edge.params["blade_thickness_mm"]
    h = spec.plate_thickness_mm
    expected_A = n_eff * t * h
    expected_I = n_eff * h * t**3 / 12.0
    for elem in compound_elems:
        assert elem.area_mm2 == pytest.approx(expected_A, rel=1e-9)
        assert elem.inertia_mm4 == pytest.approx(expected_I, rel=1e-9)

    # Compound stage elements should also share a node (the carrier).
    nodes_a = {compound_elems[0].node_a, compound_elems[0].node_b}
    nodes_b = {compound_elems[1].node_a, compound_elems[1].node_b}
    assert nodes_a & nodes_b, "compound stage elements must share the carrier node"


# ---------------------------------------------------------------------------
# Test 2: section properties use t**3 (in-plane), never h**3. Regression test.
# ---------------------------------------------------------------------------

def test_section_properties_use_in_plane_thickness_cubed():
    """I_z per blade must use blade thickness cubed, not plate thickness cubed.

    This catches the textbook-error where ``I = n * t * h**3 / 12`` is used
    by mistake. The reviewer flagged this explicitly and so do we.

    Q45 update: parallel_blade now uses the dedicated multi-element compiler
    (_compile_parallel_blade), which emits N = 2 × n_blade_pairs individual
    blade elements each with per-blade section properties (n_eff=1 per blade).
    We test I_z on any one of those blades.
    """
    spec = wli_v0_spec()
    n_pairs = 3
    t = 1.0
    h = spec.plate_thickness_mm  # 5.0 mm — chosen so h**3 != t**3 in numbers
    assert h != t, "fixture must distinguish t from h to catch the regression"

    # Build a parallel-blade primitive with these specific values
    params = sample_default_params("parallel_blade")
    params["blade_thickness_mm"] = t
    params["n_blade_pairs"] = n_pairs
    candidate = build_primitive_candidate("parallel_blade", params)
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Q45 dedicated compiler: N = 2 × n_blade_pairs blade elements, each with
    # per-blade section (n_eff=1). Check per-blade I_z on any element.
    elems = [e for e in model.elements if e.family == "parallel_blade"]
    assert elems, "parallel_blade primitive must emit at least one element"
    elem = elems[0]
    # Per-blade inertia: n_eff=1 (single blade).
    expected_I_correct = 1.0 * h * t**3 / 12.0
    expected_I_wrong = 1.0 * t * h**3 / 12.0
    assert elem.inertia_mm4 == pytest.approx(expected_I_correct, rel=1e-9)
    assert elem.inertia_mm4 != pytest.approx(expected_I_wrong, rel=1e-3), (
        "I_z must NOT use h**3 (plate thickness cubed)"
    )


# ---------------------------------------------------------------------------
# Test 3: n_blade_pairs Option-1 interpretation; A scales linearly.
# ---------------------------------------------------------------------------

def test_n_blade_pairs_interpreted_as_effective_count():
    """Option 1: n_blade_pairs is treated as n_blades_effective; never doubled.

    Compiles two compound_parallelogram primitives that differ only in
    n_blade_pairs and asserts the area ratio matches the parameter ratio
    (linear scaling, no doubling). Also asserts the corresponding warning
    is recorded.
    """
    spec = wli_v0_spec()

    def _model_with_n(n_pairs: float):
        params = sample_default_params("compound_parallelogram")
        params["n_blade_pairs"] = n_pairs
        candidate = build_primitive_candidate("compound_parallelogram", params)
        compiled = compile_candidate(spec, candidate)
        return nonlinear_compiler.compile_nonlinear_model(
            compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
        )

    m2 = _model_with_n(2.0)
    m4 = _model_with_n(4.0)

    a2 = _find_elements_by_family(m2, "compound_parallelogram")[0].area_mm2
    a4 = _find_elements_by_family(m4, "compound_parallelogram")[0].area_mm2

    # Option 1: linear scaling. If the wrong (Option 2) interpretation were
    # used, both would still scale linearly but be 2x larger; this check
    # confirms LINEAR scaling, not the absolute factor.
    assert a4 == pytest.approx(2.0 * a2, rel=1e-9)

    # Family-specific warning must be present on the compiled model.
    # As of Q45 (2026-05-09), the warning reflects that compound_parallelogram
    # uses the effective-count convention.
    model_warnings_m2 = " ".join(m2.model_warnings)
    assert "compound_parallelogram" in model_warnings_m2
    assert "EFFECTIVE blade count" in model_warnings_m2

    # Same for m4.
    model_warnings_m4 = " ".join(m4.model_warnings)
    assert "compound_parallelogram" in model_warnings_m4
    assert "EFFECTIVE blade count" in model_warnings_m4


# ---------------------------------------------------------------------------
# Test 4: density_calibrated mode reduces A from parametric and records the
# calibration method in model_warnings.
# ---------------------------------------------------------------------------

def test_compile_with_density_calibration():
    spec, candidate, compiled = _compile_lever_then_compound()

    # Build a synthetic 80x80 polished density: half-filled material.
    rho = np.full((80, 80), 0.5, dtype=float)

    para = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )
    cal = nonlinear_compiler.compile_nonlinear_model(
        compiled,
        mode=nonlinear_compiler.CompileMode.DENSITY_CALIBRATED,
        polished_density=rho,
    )

    # Calibrated areas must be different from parametric (smaller, since
    # density mean < 1).
    para_areas = sorted(e.area_mm2 for e in para.elements)
    cal_areas = sorted(e.area_mm2 for e in cal.elements)
    assert para_areas != cal_areas, (
        "density_calibrated must produce different areas than parametric"
    )
    # Each calibrated element area should be <= the corresponding parametric
    # area (density mean is 0.5 everywhere).
    for pa, ca in zip(para_areas, cal_areas):
        assert ca <= pa + 1e-12

    # Calibration method recorded in warnings.
    cal_warnings = " ".join(cal.model_warnings)
    assert "density_calibrated" in cal_warnings or "density-calibrated" in cal_warnings
    assert (
        "mean(density)" in cal_warnings
        or "region-fraction" in cal_warnings
        or "region mean density" in cal_warnings
    ), f"calibration method must name the rule; warnings={cal.model_warnings}"


# ---------------------------------------------------------------------------
# Test 5: disconnected fixture path. The H0 fixture is a JSON model directly,
# not an architecture, so we exercise the connectivity validation by feeding
# the compiled model through ``validate_connectivity``. The compiler itself
# raises a typed exception when the architecture would produce a disconnected
# graph.
# ---------------------------------------------------------------------------

def test_disconnected_arch_raises():
    """If an architecture compiles to a disconnected NonlinearModel, the
    compiler raises NonlinearCompilationError.

    We use the H0 disconnected fixture by loading it as a NonlinearModel and
    feeding it through the validator pipeline that the compiler also uses.
    """
    payload = json.loads((FIXTURES_DIR / "disconnected_lever.json").read_text())
    bad_model = nonlinear.NonlinearModel.from_dict(payload)
    with pytest.raises(nonlinear_compiler.NonlinearCompilationError):
        nonlinear_compiler.assert_connected(bad_model)


# ---------------------------------------------------------------------------
# Test 6: pivot moment spring is K_theta = E * I_pivot / L_pivot.
# ---------------------------------------------------------------------------

def test_pivot_moment_spring_uses_E_I_over_L():
    spec, candidate, compiled = _compile_lever_then_compound()
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Find pivot node + its moment-spring annotation. The moment spring is
    # carried as a per-model side-channel on the NonlinearModel object via
    # the ``pivot_moment_springs`` accessor (see nonlinear_compiler).
    springs = nonlinear_compiler.get_pivot_moment_springs(model)
    assert springs, "lever_then_compound must produce at least one pivot moment spring"

    lever_edge = next(e for e in candidate.flexures if e.family == "lever")
    t_pivot = lever_edge.params["pivot_thickness_mm"]
    L_pivot = lever_edge.params["pivot_thickness_mm"]  # placeholder if no length
    # The brief says K_theta = E * I_pivot / L_pivot, derived from
    # pivot_thickness_mm and pivot_length_mm. The lever schema has no
    # pivot_length_mm field; the compiler must define a documented fallback.
    # Use the value emitted by the compiler as the source of truth and assert
    # it is consistent with E * I_pivot / L_pivot for SOME positive L_pivot.
    h = spec.plate_thickness_mm
    E = nonlinear_compiler.material_E_mpa(spec)
    I_pivot = h * t_pivot**3 / 12.0  # single-blade equivalent

    # The spring magnitude must be positive and equal E * I_pivot / L_pivot
    # for L_pivot equal to the compiler's documented fallback. The compiler
    # exposes its choice via ``pivot_length_mm`` on the spring record.
    spring = springs[0]
    L_pivot_used = spring["pivot_length_mm"]
    assert L_pivot_used > 0
    expected_K = E * I_pivot / L_pivot_used
    assert spring["K_theta_N_mm_per_rad"] == pytest.approx(expected_K, rel=1e-9)


# ---------------------------------------------------------------------------
# Test 7: unknown / unsupported families emit a fallback warning.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("family", ["bridge", "folded_beam", "double_compound"])
def test_unknown_family_emits_fallback_warning(family):
    spec, candidate, compiled = _compile_primitive(family)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Single fallback element + warning. parallel_blade is the mount_anchor in
    # composites but here we have a 1-edge primitive, so exactly one element.
    fam_elems = _find_elements_by_family(model, family)
    assert len(fam_elems) == 1, (
        f"{family} fallback must emit exactly one element, got {len(fam_elems)}"
    )

    joined = " ".join(model.model_warnings)
    assert family in joined and "fallback mapping" in joined


# ---------------------------------------------------------------------------
# Test 8: end-to-end: compile a Day 31 candidate and round-trip through the
# H0 writer.
# ---------------------------------------------------------------------------

def test_compile_emits_valid_nonlinear_model_json(tmp_path):
    spec, candidate, compiled = _compile_lever_then_compound()
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Write via the H0 writer, then reload via from_dict.
    nonlinear.write_nonlinear_model(model, tmp_path)
    out = tmp_path / nonlinear.ARTIFACT_FILENAMES["model"]
    payload = json.loads(out.read_text())
    reloaded = nonlinear.NonlinearModel.from_dict(payload)

    # Structural equality
    assert reloaded == model

    # Sanity: the loaded model is connected.
    ok, diag = nonlinear.validate_connectivity(reloaded)
    assert ok, f"compiled model must be connected; diagnostic: {diag}"
