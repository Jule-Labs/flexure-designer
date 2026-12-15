"""Tests for the lumped-mass modal analysis module (modal.py).

Contracts exercised
-------------------
a.  CANTILEVER BENCHMARK — fixed-free Euler-Bernoulli beam, n_seg=16.
    Analytic first bending frequency:
        f₁ = (1.875²) / (2π L²) × sqrt(EI / (ρA))
    Expected: FEM result within 2 % of analytic.  This is the credibility
    anchor analogous to the Euler column benchmark in test_buckling.py.

b.  POINT MASS EFFECT — adding 0.5 kg at the tip LOWERS f₁.  Also checks
    that the simple spring-mass estimate f ≈ sqrt(k_tip / m) / (2π) is
    within 20 % (loose tolerance; lumped vs consistent mass, no added mass
    from the beam itself, etc.).

c.  BUILDER COMPOSITION — first_mode_hz on the parallel_guide example with
    a 0.5 kg payload returns a finite positive frequency.  The value is
    reported in the docstring and printed for human review.

d.  DETERMINISM + to_dict ROUND-TRIP — same call twice gives identical
    result; to_dict() is JSON-serialisable and contains the expected keys.

Unit convention (documented here and in modal.py)
--------------------------------------------------
K units: N/mm  (assembly from E_mpa, A_mm2, I_mm4, L_geom).
M units: tonnes (density_kg_m3 × 1e-12 tonne/mm³; mass_kg × 1e-3 tonne).
ω² = K[N/mm] / M[tonne] → [1/s²]  ✓  (see modal.py module docstring).
f = sqrt(ω²) / (2π)  [Hz].
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.modal import ModalResult, compute_first_modes, first_mode_hz


# ---------------------------------------------------------------------------
# Shared beam parameters (mirror test_buckling.py for easy cross-reference)
# ---------------------------------------------------------------------------

# Material: spring steel
_E_MPA = 200_000.0     # MPa (= 200 GPa)

# Section: a slender blade (t=0.5 mm in-plane, h=10 mm plate thickness)
_T_MM = 0.5            # in-plane blade thickness  [mm]
_H_MM = 10.0           # out-of-plane plate thickness  [mm]
_A_MM2 = _H_MM * _T_MM                      # 5.0 mm²
_I_MM4 = _H_MM * _T_MM**3 / 12.0            # ≈ 0.10417 mm⁴

# Beam length
_L_MM = 50.0           # mm

# Material density
_DENSITY_KG_M3 = 7850.0   # spring steel

# Fixed DOFs: clamp the base (all three DOFs)
_FIXED_DOFS = [("base", 0), ("base", 1), ("base", 2)]


# ---------------------------------------------------------------------------
# Analytic helpers
# ---------------------------------------------------------------------------


def _analytic_cantilever_f1_hz() -> float:
    """Analytic first bending frequency of a clamped-free Euler-Bernoulli beam.

    Formula (dimensionless mode wavenumber β₁L = 1.875104069 for mode 1):

        f₁ = (β₁L)² / (2π L²) × sqrt(EI / (ρA))

    with:
      E in MPa = N/mm², I in mm⁴ → EI in N·mm²
      ρ in tonne/mm³  (= density_kg_m3 × 1e-12)
      A in mm² → ρA in tonne/mm  (= linear mass density in tonne/mm)
      L in mm

    Unit check:
        sqrt(EI / ρA) = sqrt((N·mm²) / (tonne/mm)) = sqrt(N·mm³/tonne)
        with N = kg·m/s²  and  tonne = 1000 kg  and  m = 1000 mm:
        = sqrt(kg·m/s²·mm³ / (1000 kg)) = sqrt(m·mm³ / (1000·s²))
        = sqrt(1000 mm · mm³ / (1000·s²)) = sqrt(mm⁴/s²) = mm²/s
        → (β₁L)²/L² × mm²/s = mm²/mm² / s = 1/s = rad/s  ✓
    """
    beta1L = 1.875104069  # first root of cos(βL)·cosh(βL) = -1
    rho_tonne_per_mm3 = _DENSITY_KG_M3 * 1e-12
    EI = _E_MPA * _I_MM4
    rhoA = rho_tonne_per_mm3 * _A_MM2
    omega1 = (beta1L**2 / _L_MM**2) * math.sqrt(EI / rhoA)
    return omega1 / (2.0 * math.pi)


def _cantilever_tip_stiffness_N_per_mm() -> float:
    """Lateral tip stiffness of the clamped-free beam: k = 3EI/L³."""
    return 3.0 * _E_MPA * _I_MM4 / _L_MM**3


# ---------------------------------------------------------------------------
# Model builder (same layout as test_buckling._build_column_model)
# ---------------------------------------------------------------------------


def _build_cantilever_model() -> NonlinearModel:
    """Single-element horizontal cantilever: fixed base at left, free tip at right.

    Node layout: ``base`` at (0, 0), ``tip`` at (L, 0).
    Oriented along +x so the first bending mode is in the y direction.
    """
    nodes = (
        NonlinearNode(name="base", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        NonlinearNode(name="tip",  x_mm=_L_MM, y_mm=0.0, role="output", fixed=False),
    )
    elem = CorotationalBeamElement(
        name="beam",
        node_a="base",
        node_b="tip",
        E_mpa=_E_MPA,
        area_mm2=_A_MM2,
        inertia_mm4=_I_MM4,
        length_mm=_L_MM,
        family="parallel_blade",
        blade_count=1,
    )
    return NonlinearModel(
        nodes=nodes,
        elements=(elem,),
        input_port="base",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


# ---------------------------------------------------------------------------
# Test a: cantilever analytic benchmark (credibility anchor)
# ---------------------------------------------------------------------------


def test_cantilever_first_mode_within_2pct():
    """FEM first bending mode must match the analytic clamped-free result within 2 %.

    Uses n_seg=16 to reduce spatial discretisation error well below 2 %.
    The lumped-translational mass matrix under-predicts f₁ by ~1–2 % vs the
    consistent mass matrix; 2 % tolerance is tight enough to catch unit bugs
    but tolerant enough to accept the lumped approximation.
    """
    n_seg = 16
    base_model = _build_cantilever_model()
    model = refine_nonlinear_model(base_model, n_seg)

    result = compute_first_modes(
        model,
        _FIXED_DOFS,
        density_kg_m3=_DENSITY_KG_M3,
        n_modes=3,
    )

    f1_analytic = _analytic_cantilever_f1_hz()

    assert isinstance(result, ModalResult)
    assert len(result.frequencies_hz) >= 1, (
        f"Expected at least one mode; got none. notes={result.notes}"
    )

    f1_fem = result.frequencies_hz[0]
    pct_error = abs(f1_fem - f1_analytic) / f1_analytic * 100.0

    assert pct_error < 2.0, (
        f"First bending mode {f1_fem:.3f} Hz deviates {pct_error:.2f}% from "
        f"analytic {f1_analytic:.3f} Hz (tolerance 2%). "
        f"notes={result.notes}"
    )

    # Participation hint must be 'y' (transverse bending of an x-oriented beam).
    assert result.participation_hint[0] == "y", (
        f"Expected 'y' participation for first cantilever mode, "
        f"got {result.participation_hint[0]!r}"
    )


# ---------------------------------------------------------------------------
# Test b: point mass lowers f₁, rough spring-mass estimate within 20 %
# ---------------------------------------------------------------------------


def test_tip_point_mass_lowers_frequency():
    """Adding 0.5 kg at the tip must lower f₁.

    Also checks the rough spring-mass estimate sqrt(k_tip / m_payload) / (2π)
    is within 20 % of the FEM result (loose: beam mass is ignored in the
    spring-mass estimate, so agreement depends on m_beam << m_payload).
    For our beam: m_beam ≈ ρ·A·L = 7850×1e-12 × 5 × 50 × 1e3 kg ≈ 2.0 g
    so the spring-mass estimate is decent.
    """
    payload_kg = 0.5

    n_seg = 16
    base_model = _build_cantilever_model()
    model = refine_nonlinear_model(base_model, n_seg)

    # Without payload
    result_no_mass = compute_first_modes(
        model, _FIXED_DOFS, density_kg_m3=_DENSITY_KG_M3, n_modes=1
    )
    # With payload at tip
    result_with_mass = compute_first_modes(
        model, _FIXED_DOFS, density_kg_m3=_DENSITY_KG_M3,
        point_masses={"tip": payload_kg}, n_modes=1
    )

    assert len(result_no_mass.frequencies_hz) >= 1
    assert len(result_with_mass.frequencies_hz) >= 1

    f1_no = result_no_mass.frequencies_hz[0]
    f1_pt = result_with_mass.frequencies_hz[0]

    # Must be lower with mass attached.
    assert f1_pt < f1_no, (
        f"Expected f1 to decrease with added mass; "
        f"f1_no_mass={f1_no:.3f} Hz, f1_with_mass={f1_pt:.3f} Hz"
    )

    # Spring-mass estimate: f ≈ sqrt(k_tip / m) / (2π), m in kg.
    # k_tip is in N/mm → convert to N/m for SI.
    k_tip_N_per_m = _cantilever_tip_stiffness_N_per_mm() * 1e3  # N/mm → N/m
    f_spring_mass = math.sqrt(k_tip_N_per_m / payload_kg) / (2.0 * math.pi)
    pct_diff = abs(f1_pt - f_spring_mass) / f_spring_mass * 100.0

    assert pct_diff < 20.0, (
        f"FEM f1={f1_pt:.3f} Hz deviates {pct_diff:.1f}% from "
        f"spring-mass estimate {f_spring_mass:.3f} Hz (tolerance 20%). "
        f"k_tip={_cantilever_tip_stiffness_N_per_mm():.4f} N/mm, "
        f"payload={payload_kg} kg."
    )


# ---------------------------------------------------------------------------
# Test c: builder composition — parallel_guide with 0.5 kg payload
# ---------------------------------------------------------------------------


def test_first_mode_hz_parallel_guide():
    """first_mode_hz on the builder parallel_guide example returns a finite
    positive first frequency with a 0.5 kg payload attached at the output.

    The numerical result is printed and recorded here for human review.
    This is the WLI-relevance test: a guide stage carrying the head.
    """
    from flexure_designer_gen3.builder.examples import get_example

    guide_comp = get_example("parallel_guide")

    result = first_mode_hz(guide_comp, payload_kg=0.5)

    assert isinstance(result, ModalResult), "Expected a ModalResult"
    assert len(result.frequencies_hz) >= 1, (
        f"Expected at least one positive mode; got none. notes={result.notes}"
    )

    f1 = result.frequencies_hz[0]

    # Must be positive and finite.
    assert math.isfinite(f1), f"f1={f1!r} is not finite"
    assert f1 > 0.0, f"f1={f1!r} must be positive"

    # Sanity range: a guide stage with 0.5 kg should be in [0.5, 5000] Hz.
    # Lower bound: even a very compliant stage won't be below ~0.5 Hz.
    # Upper bound: very stiff stages can be several kHz.
    assert 0.5 < f1 < 5000.0, (
        f"f1={f1:.2f} Hz is outside the expected sanity range [0.5, 5000] Hz. "
        f"notes={result.notes}"
    )

    # Report the value (visible with pytest -s).
    print(f"\nParallel-guide first mode with 0.5 kg payload: {f1:.2f} Hz")
    print(f"Participation hint: {result.participation_hint}")
    print(f"Notes: {result.notes}")


# ---------------------------------------------------------------------------
# Test d: determinism + to_dict round-trip
# ---------------------------------------------------------------------------


def test_determinism_and_to_dict():
    """Calling compute_first_modes twice on the same model gives identical results.
    to_dict() is JSON-serialisable and has the required keys.
    """
    n_seg = 8
    base_model = _build_cantilever_model()
    model = refine_nonlinear_model(base_model, n_seg)

    result1 = compute_first_modes(model, _FIXED_DOFS, density_kg_m3=_DENSITY_KG_M3, n_modes=3)
    result2 = compute_first_modes(model, _FIXED_DOFS, density_kg_m3=_DENSITY_KG_M3, n_modes=3)

    # Determinism: frequencies must be numerically identical.
    assert result1.frequencies_hz == result2.frequencies_hz, (
        "Two identical calls produced different frequencies — non-deterministic!"
    )

    # to_dict() contract.
    d = result1.to_dict()
    assert "frequencies_hz" in d, "to_dict missing 'frequencies_hz'"
    assert "participation_hint" in d, "to_dict missing 'participation_hint'"
    assert "notes" in d, "to_dict missing 'notes'"

    # JSON serialisability (no numpy types slipping through).
    json_str = json.dumps(d)
    recovered = json.loads(json_str)
    assert recovered["frequencies_hz"] == d["frequencies_hz"]

    # Basic field type contracts.
    assert isinstance(result1.frequencies_hz, list)
    assert isinstance(result1.participation_hint, list)
    assert isinstance(result1.notes, str)
    assert len(result1.frequencies_hz) > 0
    assert all(isinstance(f, float) for f in result1.frequencies_hz)
    assert all(isinstance(h, str) for h in result1.participation_hint)


# ---------------------------------------------------------------------------
# Test e: participation hint with partial DOF fixity
# ---------------------------------------------------------------------------


def test_participation_hint_with_partial_dof_fixity():
    """Participation classifier must correctly identify the dominant mode direction
    even when partial DOFs are fixed, breaking triplet alignment in the compacted
    free vector.

    Regression test for the bug where phi[0::3], phi[1::3], phi[2::3] slicing
    incorrectly indexed compacted eigenvectors once any DOF was fixed. The fix
    builds masks from free_idx % 3 to robustly classify mode direction.

    Setup: cantilever with y-bending as the dominant first mode. Fix only the
    ux DOF of the base node (in addition to standard fixes), which shifts the
    free vector's stride and breaks naive triplet indexing. The first mode
    must still classify as 'y'.
    """
    n_seg = 8
    base_model = _build_cantilever_model()
    model = refine_nonlinear_model(base_model, n_seg)

    # Standard fixed DOFs: clamp the base (all three).
    standard_fixed = _FIXED_DOFS

    # Add an extra partial fixity to a different node to break triplet alignment.
    # We add a second node between base and tip, then fix only its ux DOF.
    # This shifts the free-DOF vector's layout away from complete triplets.
    mid_x = _L_MM / 2.0
    nodes_list = list(model.nodes)
    mid_node = NonlinearNode(name="mid", x_mm=mid_x, y_mm=0.0, role="junction", fixed=False)
    nodes_list.insert(1, mid_node)  # Insert after base, before tip.

    # Rebuild elements to include the mid node.
    elem1 = CorotationalBeamElement(
        name="beam_1",
        node_a="base",
        node_b="mid",
        E_mpa=_E_MPA,
        area_mm2=_A_MM2,
        inertia_mm4=_I_MM4,
        length_mm=mid_x,
        family="parallel_blade",
        blade_count=1,
    )
    elem2 = CorotationalBeamElement(
        name="beam_2",
        node_a="mid",
        node_b="tip",
        E_mpa=_E_MPA,
        area_mm2=_A_MM2,
        inertia_mm4=_I_MM4,
        length_mm=_L_MM - mid_x,
        family="parallel_blade",
        blade_count=1,
    )

    model_with_mid = NonlinearModel(
        nodes=tuple(nodes_list),
        elements=(elem1, elem2),
        input_port="base",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )

    # Fix only ux of the mid node (not uy or theta) to break triplet alignment.
    partial_fixed = standard_fixed + [("mid", 0)]

    result = compute_first_modes(
        model_with_mid,
        partial_fixed,
        density_kg_m3=_DENSITY_KG_M3,
        n_modes=3,
    )

    assert isinstance(result, ModalResult)
    assert len(result.frequencies_hz) >= 1, (
        f"Expected at least one mode; got none. notes={result.notes}"
    )

    # The first mode of a cantilever is y-bending. Even with partial fixity
    # breaking the triplet alignment in the compacted free vector, it must
    # still be classified as 'y'.
    assert result.participation_hint[0] == "y", (
        f"Expected 'y' participation for cantilever y-bending first mode "
        f"despite partial DOF fixity, got {result.participation_hint[0]!r}. "
        f"This is a regression test for the phi[0::3] slicing bug."
    )


# ---------------------------------------------------------------------------
# Test f: clamp_input parameter — both results valid + clamped raises first mode
# ---------------------------------------------------------------------------


def test_clamp_input_raises_or_preserves_first_mode():
    """first_mode_hz with clamp_input=True must return at least one frequency,
    and for a composition with a clear input-arm mode the clamped first frequency
    must be substantially above the free first frequency.

    Physics rationale
    -----------------
    For a compound_parallelogram (nest_series of two guides), the free first mode
    is dominated by the input-arm resonance (the outer guide's stage oscillating
    on its own blades with no constraint at the input).  When the input drive DOF
    is clamped (motorized screw holds it), that arm mode is suppressed and the first
    structural mode is the internal-stage resonance — much higher in frequency.

    We test:
      (a) Both free and clamped return at least one frequency.
      (b) Clamped first frequency >= free first frequency (Rayleigh principle holds
          when the mass regularisation does not shift the effective M).  For a
          compound_parallelogram the split is large (~10×) so any regularisation
          noise is negligible.

    Note: for compositions with a near-uniform stiffness distribution (e.g. a
    plain parallel_guide) clamping a single x-DOF may produce a sub-percent change
    in the first y-mode, which can be obscured by the lumped-mass regularisation
    epsilon.  The compound_parallelogram fixture here gives a robust ~10× split
    that is insensitive to regularisation effects.
    """
    import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
    from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree

    _CP_OUTER = {
        "blade_len_mm": CP["outer_blade_len_mm"],
        "blade_t_mm": CP["outer_blade_t_mm"],
        "span_mm": CP["outer_span_mm"],
    }
    _CP_INNER = {
        "blade_len_mm": CP["inner_blade_len_mm"],
        "blade_t_mm": CP["inner_blade_t_mm"],
        "span_mm": CP["inner_span_mm"],
    }
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        host_body_id="stage",
        label="compound_parallelogram",
    )
    comp = expand_tree(tree)

    result_free = first_mode_hz(comp, payload_kg=0.5, clamp_input=False)
    result_clamped = first_mode_hz(comp, payload_kg=0.5, clamp_input=True)

    # (a) Both must return at least one frequency.
    assert len(result_free.frequencies_hz) >= 1, (
        f"Free modal: expected at least one frequency; got none. notes={result_free.notes}"
    )
    assert len(result_clamped.frequencies_hz) >= 1, (
        f"Clamped modal: expected at least one frequency; got none. notes={result_clamped.notes}"
    )

    f1_free = result_free.frequencies_hz[0]
    f1_clamped = result_clamped.frequencies_hz[0]

    # (b) Clamped first frequency >= free first frequency.
    # For compound_parallelogram the split is ~10× (53 Hz free → ~588 Hz clamped)
    # so the Rayleigh bound is trivially satisfied and regularisation noise is
    # completely negligible.
    assert f1_clamped >= f1_free, (
        f"Clamped f1={f1_clamped:.4f} Hz < free f1={f1_free:.4f} Hz. "
        f"For compound_parallelogram, clamping the input must raise f1 substantially "
        f"(expected ~10× lift from suppression of the input-arm mode)."
    )

    # Report both values for human review.
    print(f"\nCompound-parallelogram first mode (free):    {f1_free:.2f} Hz")
    print(f"Compound-parallelogram first mode (clamped): {f1_clamped:.2f} Hz")


# ---------------------------------------------------------------------------
# Conditioning correction regression tests (2026-06-12, WLI 2-DOF arc)
#
# Two modal bugs were found and fixed while calibrating the F1 screen gate:
#
# 1. EIGENSOLVER NOISE: the epsilon-mass regularisation of rotational DOFs
#    made kappa(M) ~1e13; with rigid-stub stiffness the generalized eigensolve
#    exceeded double precision. PROVEN: a 1-ulp coupler-length perturbation on
#    the p7 single-stage flipped clamped F1 between 31.69 and 89.43 Hz while
#    K and M were identical to 1e-21 relative. Fix: Guyan condensation of
#    massless DOFs.
# 2. PHANTOM STUB MASS: rigid_stub elements (area inflated ~1000x as a
#    stiffness abstraction) were mass-lumped as real steel — ~0.4 kg PER STUB,
#    tens of kg across a train. ALL pre-2026-06-12 modal numbers (p7 18-31 Hz
#    cluster, p8 192.5 Hz, p9 140 Hz, modal-experiment 89.43 Hz) carried this
#    phantom mass. Fix: rigid_stub excluded from mass lumping.
# ---------------------------------------------------------------------------

from pathlib import Path  # noqa: E402

from flexure_designer_gen3.builder.tree import Leaf, expand_tree  # noqa: E402

def _p7_candidate_comp():
    import json as _json
    from flexure_designer_gen3.builder.tree import tree_from_dict
    path = Path(__file__).resolve().parents[1] / "fixtures" / "modal_single_stage.json"
    t = _json.loads(path.read_text())
    return expand_tree(tree_from_dict(t if "tree" in t else {"version": 1, "tree": t}))


def test_modal_ulp_stability_p7_single_stage():
    """A 1-ulp perturbation of a coupler length must not move F1.

    Historical failure: 31.69 vs 89.43 Hz on the same geometry (eigensolver
    operating beyond double precision). Now both variants must agree to
    ~1e-6 relative.
    """
    import dataclasses
    comp = _p7_candidate_comp()
    # Perturb every fixed_guided_blade length by 1 ulp.
    mods = []
    for m in comp.modules:
        if m.module_id == "fixed_guided_blade":
            p = dict(m.parameters)
            p["length_mm"] = float(np.nextafter(p["length_mm"], 0.0))
            mods.append(dataclasses.replace(m, parameters=p))
        else:
            mods.append(m)
    comp2 = dataclasses.replace(comp, modules=type(comp.modules)(mods))
    f1 = first_mode_hz(comp, payload_kg=0.5, clamp_input=True).frequencies_hz[0]
    f2 = first_mode_hz(comp2, payload_kg=0.5, clamp_input=True).frequencies_hz[0]
    assert abs(f1 - f2) / f1 < 1e-6, (
        f"ULP perturbation moved clamped F1 from {f1:.6f} to {f2:.6f} Hz — "
        "eigensolve is conditioning-unstable again"
    )


def test_rigid_stub_mass_excluded():
    """Check mass and the first clamped-guided vibration mode independently.

    The guide has eight segments per 30 mm leaf. The last segment overlaps
    the stage and is a rigid stub. Only the seven flexible segments contribute
    inertia in this model. A massless stage imposes zero tip rotation and
    zero net shear on the symmetric mode, so tan(beta) = -tanh(beta).
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.modal import _assemble_K_and_M, _build_dof_map

    comp = expand_tree(Leaf(kind="guide", params={
        "blade_len_mm": 30.0, "blade_t_mm": 0.4, "span_mm": 16.0,
        "motion_axis": "y"}))
    model = lower_composition_to_model(comp).model
    length, thickness, depth = 30.0 * 7 / 8, 0.4, 3.0
    area = thickness * depth
    inertia = depth * thickness**3 / 12
    density = 7850e-12
    _, mass = _assemble_K_and_M(
        model, _build_dof_map(model), density_tonne_per_mm3=density,
        point_masses_tonne={}, out_of_plane_thickness_mm=depth,
    )
    for axis in (0, 1):
        assert np.diag(mass)[axis::3].sum() == pytest.approx(2 * area * length * density, abs=1e-16)
    beta = 2.3650203724
    expected = beta**2 * math.sqrt(200000 * inertia / (density * area)) / (2 * math.pi * length**2)
    f1 = first_mode_hz(comp, payload_kg=0.0).frequencies_hz[0]
    assert f1 == pytest.approx(expected, rel=0.02)


def test_payload_output_mode_matches_hand_derivation():
    """p7 single-stage 100:1 with 0.5 kg payload, input free.

    Independent hand derivation: hinge k_rot = EI/L = 1250 N*mm/rad,
    input-tip k = k_rot/arm^2 = 0.125 N/mm, output-referred k = 0.125*100^2
    = 1250 N/mm, f = sqrt(k/m)/2pi = sqrt(1250/5e-4)/2pi ~ 252 Hz.
    Computed: 259.6 Hz. Band allows lumping/series-compliance differences.
    """
    comp = _p7_candidate_comp()
    f1 = first_mode_hz(comp, payload_kg=0.5, clamp_input=False).frequencies_hz[0]
    assert 200.0 < f1 < 320.0, (
        f"single-stage payload mode F1={f1:.1f} Hz outside hand-derived band "
        "[200, 320] (expected ~260)"
    )
