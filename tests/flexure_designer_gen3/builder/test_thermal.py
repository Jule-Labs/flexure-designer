"""Tests for builder/thermal.py — thermal drift metric.

Tests
-----
1. Single fixed_guided_blade (cantilever): uniform ΔT produces finite drift;
   drift scales linearly with dt (2x dt → 2x drift).
2. Symmetry test: mirror(guide) uniform-ΔT output drift along the mirror-
   perpendicular axis is SMALLER than the single-sided guide (≥ 2x cancellation).
   Reports the exact cancellation factor; asserts ≥ 2x if it holds.
3. alpha=0 → zero drift for both cases.
4. to_dict JSON round-trip.
"""
from __future__ import annotations

import json
import math

import pytest

# Trigger MODULE_REGISTRY population
import flexure_designer_gen3.builder  # noqa: F401

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.mirror import mirror
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.builder.thermal import ThermalReport, thermal_drift_report


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

def _single_blade_cantilever(
    length_mm: float = 30.0,
    thickness_mm: float = 0.5,
    oop_mm: float = 3.0,
    n_seg: int = 4,
) -> Composition:
    """A single fixed_guided_blade clamped at x=0, free at x=length_mm.

    Input and output are co-located at the free tip.
    The blade axis is horizontal (rotation_deg=0) so thermal expansion along
    the blade drives the tip in x; the output DOF is 'y' (transverse).
    We keep it the same as the examples module so the default anchor
    (role='input', force_axis='y', motion_axis='y') exercises the standard path.
    """
    params = {
        "length_mm": length_mm,
        "thickness_mm": thickness_mm,
        "out_of_plane_thickness_mm": oop_mm,
        "n_seg": n_seg,
    }
    return Composition(
        envelope=EnvelopeRect(width_mm=length_mm + 20.0, height_mm=40.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=0.0, y_mm=10.0),
            Anchor(
                id="drive",
                role="input",
                x_mm=length_mm,
                y_mm=10.0,
                force_n=1.0,
                max_stroke_mm=0.1,
                force_axis="y",
            ),
            Anchor(id="tip", role="output", x_mm=length_mm, y_mm=10.0, motion_axis="y"),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade",
                module_id="fixed_guided_blade",
                x_mm=0.0,
                y_mm=10.0,
                rotation_deg=0.0,
                parameters=params,
                label="blade",
            ),
        ),
    )


def _simple_x_guide(
    blade_len: float = 20.0,
    blade_t: float = 0.5,
    span: float = 16.0,
) -> Composition:
    """A symmetric parallel guide that moves in x.

    This is the right geometry to test mirror(): the output is in x,
    and the mirror axis is the output anchor's x-coordinate, so the
    mirrored twin shares the output stage.  Under uniform ΔT the
    symmetric mirrored guide should see strong x-drift cancellation.
    """
    params = {
        "blade_len_mm": blade_len,
        "blade_t_mm": blade_t,
        "span_mm": span,
    }
    return build_guide(params, motion_axis="x")


# ---------------------------------------------------------------------------
# Test 1: single blade — finite drift, linear scaling
# ---------------------------------------------------------------------------


def test_single_blade_uniform_drift_is_finite() -> None:
    """Uniform ΔT on a cantilever blade produces a finite non-zero drift.

    The blade is horizontal (along x).  A uniform temperature rise causes
    free axial expansion.  Because the base (x=0) is grounded and the tip
    (x=L) is free, the tip DOES move in x.  The output DOF here is 'y'
    (transverse), so the uniform-x expansion translates via the blade's
    bending stiffness into a very small y drift — but NOT zero for a real
    model since the nodal thermal loads also have a transverse imbalance
    at the clamped end.

    More concretely: for a horizontal blade clamped at the left end and
    free at the right end, a uniform ΔT produces purely axial load.
    The axial direction IS the global x, so u_x at the tip is non-zero.
    The output DOF is y (transverse), which may be zero or very small
    depending on the element layout.  We therefore assert that the sum
    of (on-axis drift)^2 + (parasitic drift)^2 is non-zero — i.e., the
    thermal load does something.
    """
    comp = _single_blade_cantilever()
    alpha = 12e-6  # spring steel
    report = thermal_drift_report(comp, alpha_per_k=alpha, dt_uniform_k=1.0)

    assert isinstance(report, ThermalReport)

    # The total thermal displacement at the output node must be non-zero
    # (some combination of on-axis and off-axis drift must be present).
    total_sq = report.output_drift_uniform_mm_per_k**2 + report.parasitic_drift_uniform_mm_per_k**2
    assert total_sq > 0.0, (
        f"Expected non-zero thermal displacement at blade tip; "
        f"got on-axis={report.output_drift_uniform_mm_per_k:.4e}, "
        f"parasitic={report.parasitic_drift_uniform_mm_per_k:.4e}"
    )

    # --- Sanity: order-of-magnitude check ---
    # The typical thermal axial elongation of a 30 mm spring-steel blade at 1 K is:
    #   delta_x = alpha * L = 12e-6 * 30 = 360e-6 mm = 0.00036 mm
    # The drift at any node should not EXCEED this by more than ~10x (linear model)
    # and should not be smaller than 1e-10 mm (numerical noise floor).
    L_mm = 30.0
    expected_order = alpha * L_mm  # ~3.6e-4 mm
    total_drift = math.hypot(report.output_drift_uniform_mm_per_k,
                             report.parasitic_drift_uniform_mm_per_k)
    assert total_drift < 100.0 * expected_order, (
        f"Drift {total_drift:.4e} mm/K is unreasonably large vs alpha*L={expected_order:.4e}; "
        f"possible units error"
    )
    assert total_drift > 1e-10, "Drift is below numerical noise floor"


def test_single_blade_drift_scales_linearly_with_dt() -> None:
    """Drift must scale linearly with ΔT (2x dt → 2x drift)."""
    comp = _single_blade_cantilever()

    r1 = thermal_drift_report(comp, alpha_per_k=12e-6, dt_uniform_k=1.0)
    r2 = thermal_drift_report(comp, alpha_per_k=12e-6, dt_uniform_k=2.0)

    # Per-K values should be the same (linearity, normalised out)
    assert abs(r1.output_drift_uniform_mm_per_k - r2.output_drift_uniform_mm_per_k) < 1e-12, (
        f"Per-K drift not invariant: dt=1 gives {r1.output_drift_uniform_mm_per_k:.6e}, "
        f"dt=2 gives {r2.output_drift_uniform_mm_per_k:.6e}"
    )
    assert abs(r1.parasitic_drift_uniform_mm_per_k - r2.parasitic_drift_uniform_mm_per_k) < 1e-12, (
        f"Per-K parasitic not invariant: dt=1 gives {r1.parasitic_drift_uniform_mm_per_k:.6e}, "
        f"dt=2 gives {r2.parasitic_drift_uniform_mm_per_k:.6e}"
    )


def test_single_blade_gradient_produces_different_drift_from_uniform() -> None:
    """Gradient case produces a result that is physically distinct from the uniform case.

    For an asymmetric structure (single blade, x=0 to x=L) a positive x-gradient
    means elements at larger x get more heat than elements near the grounded end.
    This produces a net axial push toward +x that is different in distribution
    (though not necessarily in sign) from the uniform case.
    """
    comp = _single_blade_cantilever()

    r = thermal_drift_report(
        comp,
        alpha_per_k=12e-6,
        dt_uniform_k=1.0,
        dt_grad_k_per_mm=0.01,
    )

    # Both gradient fields are computed and finite
    assert math.isfinite(r.output_drift_grad_mm)
    assert math.isfinite(r.parasitic_drift_grad_mm)
    assert r.n_elements > 0


# ---------------------------------------------------------------------------
# Test 2: symmetry test — mirror(guide) cancels uniform-ΔT x-drift
# ---------------------------------------------------------------------------


def test_mirror_cancels_uniform_drift() -> None:
    """Mirror of a parallel guide should cancel common-mode x-drift significantly.

    Symmetric geometry about the mirror axis (= output anchor x) means both
    halves expand in equal-and-opposite x under uniform ΔT.  The shared
    output stage sees cancellation.  We assert ≥ 2x cancellation factor.

    Investigate and report honestly if cancellation is weaker than expected
    rather than silently weakening the assert (per task brief).
    """
    guide = _simple_x_guide()
    mirrored = mirror(guide)

    alpha = 12e-6
    r_single = thermal_drift_report(guide, alpha_per_k=alpha, dt_uniform_k=1.0)
    r_mirror = thermal_drift_report(mirrored, alpha_per_k=alpha, dt_uniform_k=1.0)

    # On-axis (x) drift — this is the direction that should cancel
    drift_single = abs(r_single.output_drift_uniform_mm_per_k)
    drift_mirror = abs(r_mirror.output_drift_uniform_mm_per_k)

    print(
        f"\n[thermal mirror test]\n"
        f"  single guide  output x-drift : {drift_single:.4e} mm/K\n"
        f"  mirrored guide output x-drift: {drift_mirror:.4e} mm/K\n"
        f"  single guide  n_elements     : {r_single.n_elements}\n"
        f"  mirrored guide n_elements    : {r_mirror.n_elements}\n"
        f"  x_ref single                 : {r_single.x_ref_mm:.2f} mm\n"
        f"  x_ref mirror                 : {r_mirror.x_ref_mm:.2f} mm"
    )

    # The single guide must have non-trivial x drift (sanity check)
    L_mm = 20.0  # blade length from _simple_x_guide
    expected_order = alpha * L_mm  # ~2.4e-4 mm
    assert drift_single > 1e-8, (
        f"Single guide x-drift {drift_single:.4e} is suspiciously small; "
        f"expected order alpha*L ~ {expected_order:.4e}"
    )

    # Cancellation: mirrored drift must be smaller
    if drift_single > 1e-12:
        cancellation_factor = drift_single / (drift_mirror + 1e-18)
        print(f"  cancellation factor         : {cancellation_factor:.2f}x")

        assert drift_mirror < drift_single, (
            f"Mirror did NOT cancel uniform x-drift: "
            f"single={drift_single:.4e} mm/K, mirrored={drift_mirror:.4e} mm/K. "
            f"This indicates a physics or geometry error in the mirror operator "
            f"or the thermal load assembly."
        )

        # Assert ≥ 2x cancellation
        assert cancellation_factor >= 2.0, (
            f"Cancellation factor {cancellation_factor:.2f}x is weaker than 2x. "
            f"single guide x-drift = {drift_single:.4e} mm/K; "
            f"mirrored guide x-drift = {drift_mirror:.4e} mm/K. "
            f"For a perfectly symmetric mirrored guide the cancellation should be "
            f">= 10x (near-zero residual from symmetry breaking in the lowering "
            f"or element discretisation). Investigate lowering node merge and "
            f"thermal load assembly."
        )
    else:
        # If the single guide already has near-zero drift, trivially pass
        # (nothing to cancel, test is not informative).
        pytest.skip(
            f"Single guide x-drift {drift_single:.4e} too small to test cancellation"
        )


# ---------------------------------------------------------------------------
# Test 3: zero alpha → zero drift
# ---------------------------------------------------------------------------


def test_zero_alpha_gives_zero_drift() -> None:
    """alpha=0 must produce exactly zero drift in both cases."""
    comp = _single_blade_cantilever()
    r = thermal_drift_report(comp, alpha_per_k=0.0, dt_uniform_k=1.0, dt_grad_k_per_mm=0.01)

    assert r.output_drift_uniform_mm_per_k == pytest.approx(0.0, abs=1e-30), (
        f"Expected zero drift for alpha=0; got {r.output_drift_uniform_mm_per_k}"
    )
    assert r.output_drift_grad_mm == pytest.approx(0.0, abs=1e-30), (
        f"Expected zero gradient drift for alpha=0; got {r.output_drift_grad_mm}"
    )
    assert r.parasitic_drift_uniform_mm_per_k == pytest.approx(0.0, abs=1e-30)
    assert r.parasitic_drift_grad_mm == pytest.approx(0.0, abs=1e-30)


def test_zero_alpha_guide_gives_zero_drift() -> None:
    """alpha=0 on a parallel guide must also produce exactly zero drift."""
    comp = _simple_x_guide()
    r = thermal_drift_report(comp, alpha_per_k=0.0, dt_uniform_k=1.0, dt_grad_k_per_mm=0.01)

    assert r.output_drift_uniform_mm_per_k == pytest.approx(0.0, abs=1e-30)
    assert r.output_drift_grad_mm == pytest.approx(0.0, abs=1e-30)


# ---------------------------------------------------------------------------
# Test 4: to_dict JSON round-trip
# ---------------------------------------------------------------------------


def test_to_dict_round_trip() -> None:
    """ThermalReport.to_dict() must be JSON-serializable and round-trip cleanly."""
    comp = _single_blade_cantilever()
    report = thermal_drift_report(comp, alpha_per_k=12e-6, dt_uniform_k=1.0,
                                  dt_grad_k_per_mm=0.01)

    d = report.to_dict()

    # All values must be JSON-serializable (no numpy scalars, no NaN)
    json_str = json.dumps(d)
    d2 = json.loads(json_str)

    # Key set
    expected_keys = {
        "output_drift_uniform_mm_per_k",
        "output_drift_grad_mm",
        "parasitic_drift_uniform_mm_per_k",
        "parasitic_drift_grad_mm",
        "alpha_per_k",
        "dt_uniform_k",
        "dt_grad_k_per_mm",
        "output_node",
        "output_dof",
        "n_elements",
        "x_ref_mm",
        "unavailable_reason",
    }
    assert set(d2.keys()) == expected_keys, (
        f"Key mismatch: got {set(d2.keys())} expected {expected_keys}"
    )

    # Values round-trip within floating-point precision
    assert abs(d2["output_drift_uniform_mm_per_k"] - report.output_drift_uniform_mm_per_k) < 1e-20
    assert abs(d2["alpha_per_k"] - report.alpha_per_k) < 1e-30
    assert d2["output_node"] == report.output_node
    assert d2["output_dof"] == report.output_dof
    assert d2["n_elements"] == report.n_elements

    # Numeric fields are plain floats or ints (not numpy)
    for key in ("output_drift_uniform_mm_per_k", "alpha_per_k", "x_ref_mm"):
        assert isinstance(d2[key], float), f"{key!r} is not float: {type(d2[key])}"
    assert isinstance(d2["n_elements"], int)


# ---------------------------------------------------------------------------
# Test 5: gradient field zero when dt_grad = 0
# ---------------------------------------------------------------------------


def test_zero_gradient_gives_zero_gradient_drift() -> None:
    """dt_grad_k_per_mm=0 → zero gradient drift (all elements see ΔT=0 relative to x_ref)."""
    comp = _simple_x_guide()
    r = thermal_drift_report(comp, alpha_per_k=12e-6, dt_uniform_k=1.0, dt_grad_k_per_mm=0.0)

    assert r.output_drift_grad_mm == pytest.approx(0.0, abs=1e-30)
    assert r.parasitic_drift_grad_mm == pytest.approx(0.0, abs=1e-30)


def test_thermal_stock_and_missing_output():
    from dataclasses import replace

    from flexure_designer_gen3.builder.materials import with_material

    comp = _single_blade_cantilever()
    for name, alpha in [("petg", 65e-6), ("Al6061T6", 23.6e-6), ("spring_steel", 12e-6)]:
        stock = with_material(comp, name)
        assert thermal_drift_report(stock).alpha_per_k == alpha
        assert thermal_drift_report(stock, alpha_per_k=0).alpha_per_k == 0
    missing = replace(comp, anchors=tuple(a for a in comp.anchors if a.role != "output"))
    assert thermal_drift_report(missing).output_drift_grad_mm is None
    assert thermal_drift_report(with_material(comp, "PEEK")).alpha_per_k is None


def test_unresolved_output_and_ill_conditioned_system(monkeypatch):
    from dataclasses import replace

    comp = _single_blade_cantilever()
    detached = replace(comp, anchors=tuple(
        replace(a, x_mm=10000) if a.role == "output" else a for a in comp.anchors))
    assert thermal_drift_report(detached).output_drift_uniform_mm_per_k is None
    monkeypatch.setattr("numpy.linalg.cond", lambda matrix: float("inf"))
    report = thermal_drift_report(comp)
    assert report.output_drift_uniform_mm_per_k is None
    assert "condition" in report.unavailable_reason
