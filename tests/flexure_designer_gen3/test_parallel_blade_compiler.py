# tests/flexure_designer_gen3/test_parallel_blade_compiler.py
"""Q45 acceptance tests for the dedicated parallel_blade multi-element compiler.

Acceptance criteria (Day 48 reviewer packet Q45 section):
- The four canonical seed candidates no longer localize peak stress to a
  generic ``__fallback`` element.
- Refined n_seg convergence becomes interpretable (stress distributes across
  N blade elements).
- The compiler has tests for multi-blade geometry, area/inertia preservation,
  and stable element naming.

These unit tests cover the compiler-level contract. The end-to-end credibility
audit re-run is performed separately via scripts/track_b_stress_diagnostic.py.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3 import nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_primitive_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    _FAMILY_DISPATCH,
    _compile_parallel_blade,
    _section_props,
    material_E_mpa,
)
from flexure_designer_gen3.schemas import sample_default_params
from flexure_designer_gen3.wli_v0 import wli_v0_spec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_and_compile_parallel_blade(*, n_blade_pairs: int = 3, blade_thickness_mm: float = 0.8):
    """Build a parallel_blade primitive and compile it to a NonlinearModel.

    Returns (spec, candidate, model).
    """
    spec = wli_v0_spec()
    params = sample_default_params("parallel_blade")
    params["n_blade_pairs"] = float(n_blade_pairs)
    params["blade_thickness_mm"] = blade_thickness_mm
    candidate = build_primitive_candidate("parallel_blade", params)
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )
    return spec, candidate, model


def _blade_elements(model, edge_name: str = "parallel_blade_main"):
    """Return blade elements emitted for the named edge, sorted by name."""
    return sorted(
        [e for e in model.elements if e.name.startswith(f"{edge_name}__blade_")],
        key=lambda e: e.name,
    )


# ---------------------------------------------------------------------------
# Test 1: dispatch routes parallel_blade to the dedicated compiler.
# ---------------------------------------------------------------------------


def test_compile_dispatch_routes_parallel_blade_to_dedicated():
    """_FAMILY_DISPATCH['parallel_blade'] must point to _compile_parallel_blade,
    not _compile_fallback.
    """
    assert _FAMILY_DISPATCH["parallel_blade"] is _compile_parallel_blade, (
        "_FAMILY_DISPATCH['parallel_blade'] must be _compile_parallel_blade after Q45"
    )


# ---------------------------------------------------------------------------
# Test 2: emits exactly N = 2 × n_blade_pairs blade elements; no __fallback.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("n_pairs", [2, 3, 4])
def test_parallel_blade_emits_n_blade_elements(n_pairs: int):
    """For n_blade_pairs = p, the compiled model must have 2p elements named
    ``{edge_name}__blade_{i:02d}`` and zero ``{edge_name}__fallback`` elements.
    """
    spec, candidate, model = _build_and_compile_parallel_blade(n_blade_pairs=n_pairs)
    edge_name = "parallel_blade_main"
    expected_n = 2 * n_pairs

    blade_elems = _blade_elements(model, edge_name)
    assert len(blade_elems) == expected_n, (
        f"n_blade_pairs={n_pairs}: expected {expected_n} blade elements, "
        f"got {len(blade_elems)}"
    )

    # No __fallback element for the parallel_blade edge.
    fallback_elems = [
        e for e in model.elements if e.name == f"{edge_name}__fallback"
    ]
    assert len(fallback_elems) == 0, (
        f"parallel_blade must not emit a __fallback element after Q45; "
        f"found {fallback_elems}"
    )


# ---------------------------------------------------------------------------
# Test 3: element naming is stable (alphabetical sort = blade_00 < blade_01).
# ---------------------------------------------------------------------------


def test_parallel_blade_element_naming_is_stable():
    """Blade element names must be zero-padded so alphabetical sort matches
    index order: blade_00 < blade_01 < ... < blade_{N-1}.
    """
    n_pairs = 3  # N = 6 blades
    _, _, model = _build_and_compile_parallel_blade(n_blade_pairs=n_pairs)

    blades = _blade_elements(model, "parallel_blade_main")
    assert len(blades) == 6

    # Verify each element has the expected name at the expected sorted position.
    for i, elem in enumerate(blades):
        expected_name = f"parallel_blade_main__blade_{i:02d}"
        assert elem.name == expected_name, (
            f"position {i}: expected {expected_name!r}, got {elem.name!r}"
        )


# ---------------------------------------------------------------------------
# Test 4: per-element section is per-blade (n_eff=1, area = t × h).
# ---------------------------------------------------------------------------


def test_parallel_blade_per_element_section_correct():
    """Each emitted blade element has per-blade section properties.

    area_mm2  == blade_thickness_mm × plate_thickness_mm
    inertia_mm4 == _section_props(1.0, t, h).inertia  (single-blade I_z)
    length_mm  == blade_length_mm
    E_mpa     == material_E_mpa(spec)
    family    == "parallel_blade"
    blade_count == 1
    """
    t = 0.6
    _, candidate, model = _build_and_compile_parallel_blade(
        n_blade_pairs=2, blade_thickness_mm=t
    )
    from flexure_designer_gen3.wli_v0 import wli_v0_spec as _wli
    spec = _wli()
    h = spec.plate_thickness_mm
    edge = candidate.flexures[0]  # the single parallel_blade edge
    L_expected = edge.params["blade_length_mm"]
    A_expected, I_expected = _section_props(1.0, t, h)
    E_expected = material_E_mpa(spec)

    blades = _blade_elements(model, "parallel_blade_main")
    assert blades, "must have blade elements"
    for elem in blades:
        assert elem.area_mm2 == pytest.approx(A_expected, rel=1e-9), (
            f"area_mm2 mismatch on {elem.name}: "
            f"expected {A_expected}, got {elem.area_mm2}"
        )
        assert elem.inertia_mm4 == pytest.approx(I_expected, rel=1e-9), (
            f"inertia_mm4 mismatch on {elem.name}: "
            f"expected {I_expected}, got {elem.inertia_mm4}"
        )
        assert elem.length_mm == pytest.approx(L_expected, rel=1e-9), (
            f"length_mm mismatch on {elem.name}"
        )
        assert elem.E_mpa == pytest.approx(E_expected, rel=1e-9), (
            f"E_mpa mismatch on {elem.name}"
        )
        assert elem.family == "parallel_blade", (
            f"family mismatch on {elem.name}: expected 'parallel_blade', "
            f"got {elem.family!r}"
        )
        assert elem.blade_count == 1, (
            f"blade_count mismatch on {elem.name}: expected 1, got {elem.blade_count}"
        )


# ---------------------------------------------------------------------------
# Test 5: total stiffness / area is 2 × n_blade_pairs × t × h.
# ---------------------------------------------------------------------------


def test_parallel_blade_total_area_is_2n_pairs_times_t_h():
    """Sum of per-blade areas == 2 × n_blade_pairs × blade_thickness × h.

    Physical reasoning: n_blade_pairs counts PAIRS of blades.  The dedicated
    compiler emits 2 × n_blade_pairs individual blades, each with area t × h.
    The v0 fallback incorrectly used n_pairs × t × h (undercounted by 2×).
    This test documents the corrected total and explicitly asserts it.

    Correctness note: the old fallback's area was n_pairs × t × h.
    The new total is 2 × n_pairs × t × h, i.e., 2× the fallback value.
    This increases total parallel_blade stiffness, which is the correct
    physics for a design with n_blade_pairs PAIRS of flexure blades.
    """
    n_pairs = 3
    t = 0.8
    spec = wli_v0_spec()
    h = spec.plate_thickness_mm

    _, _, model = _build_and_compile_parallel_blade(
        n_blade_pairs=n_pairs, blade_thickness_mm=t
    )
    blades = _blade_elements(model, "parallel_blade_main")
    total_area = sum(e.area_mm2 for e in blades)

    expected_total = 2 * n_pairs * t * h
    assert total_area == pytest.approx(expected_total, rel=1e-9), (
        f"total area mismatch: expected 2 × {n_pairs} × {t} × {h} = {expected_total}, "
        f"got {total_area}"
    )

    # Confirm this is twice the old fallback value (n_pairs × t × h), documenting
    # the stiffness correction.
    old_fallback_area = n_pairs * t * h
    assert total_area == pytest.approx(2.0 * old_fallback_area, rel=1e-9), (
        "dedicated compiler total area must be exactly 2× the v0 fallback total"
    )


# ---------------------------------------------------------------------------
# Test 6: no __fallback warning emitted for parallel_blade in model_warnings.
# ---------------------------------------------------------------------------


def test_parallel_blade_emits_no_fallback_warning():
    """After Q45, the dedicated compiler must not add a fallback-mapping warning
    for parallel_blade.  The 'family X uses fallback mapping' warning should only
    appear for folded_beam / bridge / double_compound.
    """
    _, _, model = _build_and_compile_parallel_blade()

    fallback_warnings = [
        w for w in model.model_warnings
        if "fallback mapping" in w and "parallel_blade" in w
    ]
    assert len(fallback_warnings) == 0, (
        f"parallel_blade must not emit a fallback warning after Q45; "
        f"got: {fallback_warnings}"
    )


# ---------------------------------------------------------------------------
# Test 7: folded_beam / bridge / double_compound still use __fallback.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("family", ["bridge", "folded_beam", "double_compound"])
def test_non_parallel_blade_families_still_use_fallback(family: str):
    """The Q45 scope is narrow: only parallel_blade gets the dedicated compiler.
    The other families must still emit __fallback elements and warnings.
    """
    spec = wli_v0_spec()
    params = sample_default_params(family)
    candidate = build_primitive_candidate(family, params)
    compiled = compile_candidate(spec, candidate)
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )

    # Still exactly one fallback element for the unsupported families.
    fallback_elems = [e for e in model.elements if "__fallback" in e.name]
    assert len(fallback_elems) == 1, (
        f"{family} fallback must emit exactly one __fallback element, "
        f"got {len(fallback_elems)}"
    )

    joined = " ".join(model.model_warnings)
    assert family in joined and "fallback mapping" in joined, (
        f"expected fallback warning for {family}; got warnings: {model.model_warnings}"
    )


# ---------------------------------------------------------------------------
# Test 9 (Day 53/54 reviewer F2/F1): blade_length_mm is FULLY ignored by the
# H3/H4 corotational beam mechanics — not just non-geometric.
# ---------------------------------------------------------------------------


def test_parallel_blade_blade_length_is_fully_ignored_by_h3_pin():
    """Day 53/54 reviewer F2/F1: blade_length_mm is fully ignored by the
    H3/H4 corotational beam path. Two compounding effects:

      1. (geometry) `_compile_parallel_blade` emits every blade between
         the same (node_a, node_b) body-node pair, so blade_length_mm
         does NOT change emitted node geometry.
      2. (stiffness) The corotational solver's
         `_element_local_constitutive(elem, L_0)` (in
         `nonlinear_corotational.py`) uses ONLY `L_0`, where
         `L_0 = np.hypot(dx0, dy0)` is derived from node coordinates
         (`nonlinear_corotational.py:287`). It never reads
         `elem.length_mm`. So blade_length_mm is also IGNORED by H3/H4
         stiffness.

    Net: blade_length_mm is diagnostic-only metadata for the
    corotational beam path. Day 52's length-invariance of in-plane
    bending stress at all n_seg levels is a direct consequence of the
    compiler+solver design, not a physics finding.

    This test pins the contract on three axes; any future change that
    makes blade_length_mm physically active (per-blade intermediate
    nodes, or threading length_mm into the stiffness path) must update
    Day 52 + Day 53 + Day 54 docs + Q48 + this test.
    """
    import inspect
    import numpy as np

    _, _, model = _build_and_compile_parallel_blade(n_blade_pairs=4)
    blades = _blade_elements(model, "parallel_blade_main")
    assert len(blades) >= 2, "test requires multi-blade model"
    first = blades[0]

    # Axis 1: all blades share (node_a, node_b) — emitted node
    # geometry is independent of blade_length_mm.
    for b in blades[1:]:
        assert b.node_a == first.node_a and b.node_b == first.node_b, (
            f"blade {b.name} has nodes ({b.node_a},{b.node_b}) but expected "
            f"({first.node_a},{first.node_b}). If you have intentionally made "
            f"blade_length_mm geometric, update Day 52 + Day 53 + Day 54 + Q48."
        )

    # Axis 2: chord L_0 (used by the solver) is independent of
    # elem.length_mm — derived from node coordinates only.
    nodes_by_name = {n.name: n for n in model.nodes}
    n_a = nodes_by_name[first.node_a]
    n_b = nodes_by_name[first.node_b]
    chord_L0 = float(np.hypot(n_b.x_mm - n_a.x_mm, n_b.y_mm - n_a.y_mm))
    assert chord_L0 > 0.0, "non-degenerate chord required"

    # Axis 3 (string-level pin): the H3 constitutive function must not
    # reference elem.length_mm. If anyone threads it into the stiffness
    # path, this test fails loudly with the source quoted.
    from flexure_designer_gen3 import nonlinear_corotational as nc
    src = inspect.getsource(nc._element_local_constitutive)
    assert "length_mm" not in src, (
        "_element_local_constitutive must not reference elem.length_mm "
        "(currently uses L_0 derived from node coordinates only). If "
        "you have intentionally threaded blade_length_mm into the "
        "corotational stiffness path, update Day 52 + Day 53 + Day 54 "
        "+ Q48 + this test. Current source:\n" + src
    )
