"""Integration test for the density-based polish entry point (Task 8).

Realises a parametric parallel-blade candidate against the canonical
``toy-z-flexure.yaml`` preset, runs ``polish_density``, and asserts the
polished polygon is non-degenerate and within ±30 % of the input area.
"""

from __future__ import annotations

from pathlib import Path

from flexure_designer.density_polish import polish_density
from flexure_designer.geometry import realize_candidate
from flexure_designer.parametric import ParallelBladeParams
from flexure_designer.polish_manufacturing import dispatch_polish
from flexure_designer.spec import load_spec


PRESET_PATH = Path(__file__).resolve().parents[1] / "examples" / "toy-z-flexure.yaml"


def test_polish_density_runs_end_to_end():
    """polish_density should run without crashing and produce a polygon
    whose area is within ±30 % of the realised input candidate."""
    spec = load_spec(PRESET_PATH)
    params = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.75)
    cand = params.to_candidate(spec)

    in_poly = realize_candidate(cand, spec)
    in_area = in_poly.area
    assert in_area > 0

    polished = polish_density(cand, spec, max_iter=20)
    assert polished is not None

    # The polished polygon is attached as a runtime attribute on the
    # returned candidate. If extraction failed the function falls back
    # to the input candidate (no ``_polished_polygon`` attribute).
    new_poly = getattr(polished, "_polished_polygon", None)
    assert new_poly is not None, "polish_density did not produce a polished polygon"
    assert new_poly.area > 0

    out_area = new_poly.area
    assert 0.7 * in_area <= out_area <= 1.3 * in_area, (
        f"polished area {out_area:.2f} is outside ±30 % of input {in_area:.2f}"
    )


def test_dispatch_polish_routes_density_strategy():
    """When fab.polish_strategy='density_polish', dispatch_polish should
    return a Candidate (the polished one), not a PolishReport."""
    from flexure_designer.encoding import Candidate

    spec = load_spec(PRESET_PATH)
    # Override the polish strategy on a fresh spec copy.
    spec_d = spec.model_copy(deep=True)
    spec_d.fab.polish_strategy = "density_polish"

    params = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.75)
    cand = params.to_candidate(spec_d)

    out = dispatch_polish(cand, spec_d)
    assert isinstance(out, Candidate), (
        f"dispatch_polish should return a Candidate for density_polish, got {type(out)}"
    )


def test_density_polish_smoke_on_real_preset():
    """Smoke test: density polish runs end-to-end on the canonical real preset
    (toy-z-flexure) with a parametric "GA-winner stand-in" candidate, returns
    a Candidate (not a PolishReport), and produces a finite positive polished
    polygon area. Does NOT assert direction of change; this is the v0
    "pipeline runs end-to-end on a real preset" guarantee — improvement is a
    research finding (see docs/experiments/2026-04-30-density-polish-v0.md
    "First real-world test").
    """
    import math

    from flexure_designer.encoding import Candidate

    spec = load_spec(PRESET_PATH)
    spec_d = spec.model_copy(deep=True)
    spec_d.fab.polish_strategy = "density_polish"

    params = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.75)
    cand = params.to_candidate(spec_d)

    polished = dispatch_polish(cand, spec_d)
    assert polished is not None
    assert isinstance(polished, Candidate)

    polished_polygon = getattr(polished, "_polished_polygon", None)
    assert polished_polygon is not None, (
        "density_polish did not attach a _polished_polygon "
        "(extraction failed or candidate fell through)"
    )
    area = float(polished_polygon.area)
    assert math.isfinite(area), f"polished area is not finite: {area!r}"
    assert area > 0.0, f"polished area is not positive: {area!r}"


def test_dispatch_polish_routes_density_mechanism_strategy():
    """When fab.polish_strategy='density_mechanism', dispatch_polish should
    route through polish_density with objective='mse' and return a Candidate.
    """
    from flexure_designer.encoding import Candidate

    spec = load_spec(PRESET_PATH)
    spec_d = spec.model_copy(deep=True)
    spec_d.fab.polish_strategy = "density_mechanism"

    params = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.75)
    cand = params.to_candidate(spec_d)

    out = dispatch_polish(cand, spec_d)
    assert isinstance(out, Candidate), (
        f"dispatch_polish should return a Candidate for density_mechanism, "
        f"got {type(out)}"
    )


def _cross_coupling_ratio_for_candidate(candidate, spec):
    """Helper: run ``evaluate_candidate`` on the given candidate (which may
    or may not carry a ``_polished_polygon`` attribute) and return the
    platform's cross-coupling ratio.

    For polished candidates, the polygon at ``candidate._polished_polygon``
    overrides the cut-set realisation. ``evaluate_candidate`` calls
    ``realize_candidate`` internally; we monkey-patch the symbol it imports
    so the polished polygon is honoured. This mirrors the per-script trick
    used in the today's first-real-world experiment, scoped to this helper.
    """
    import math

    import flexure_designer.analysis as _analysis_mod
    import flexure_designer.geometry as _geometry_mod
    from flexure_designer.analysis import evaluate_candidate

    polished_polygon = getattr(candidate, "_polished_polygon", None)
    if polished_polygon is None:
        try:
            result = evaluate_candidate(candidate, spec)
        except Exception:
            return float("inf")
        return (
            result.cross_coupling_ratio
            if math.isfinite(result.cross_coupling_ratio)
            else float("inf")
        )

    original_realize = _geometry_mod.realize_candidate
    original_realize_in_analysis = _analysis_mod.realize_candidate \
        if hasattr(_analysis_mod, "realize_candidate") else None

    def _override_realize(_cand, _spec):
        return polished_polygon

    _geometry_mod.realize_candidate = _override_realize  # type: ignore[assignment]
    if original_realize_in_analysis is not None:
        _analysis_mod.realize_candidate = _override_realize  # type: ignore[assignment]
    try:
        try:
            result = evaluate_candidate(candidate, spec)
        except Exception:
            return float("inf")
        return (
            result.cross_coupling_ratio
            if math.isfinite(result.cross_coupling_ratio)
            else float("inf")
        )
    finally:
        _geometry_mod.realize_candidate = original_realize  # type: ignore[assignment]
        if original_realize_in_analysis is not None:
            _analysis_mod.realize_candidate = original_realize_in_analysis


def test_density_mechanism_pipeline_produces_physical_polygon():
    """Wiring-correctness smoke test for the new ``density_mechanism``
    strategy on the canonical real preset.

    The plan's stricter "MSE polish should preserve / improve cross-coupling"
    assertion was relaxed per the dispatch's bail clause after empirical
    measurement on the parametric stand-in (NOT today's GA winner) showed
    MSE actually *worsens* cross-coupling on this particular seed by ~3×
    while compliance *improves* it (~0.29× baseline). See the experiment-
    log section "MSE wiring through polish_density" for the full numbers
    and the analysis: with ``actuator_pad`` and ``moving_platform`` nearly
    co-located on the toy-z-flexure preset, the two MSE load cases are
    almost colinear and the objective collapses toward something close to
    a max-output-displacement formulation that is symmetry-agnostic in the
    same way single-load compliance is. The result is preset-specific
    (today's GA winner had ``cross_coupling_ratio`` 20× *worsened* by
    compliance polish, on a different starting topology).

    What this test asserts (the wiring-level guarantee that doesn't depend
    on objective monotonicity for any specific seed):

    1. ``density_mechanism`` end-to-end produces a finite-area, valid
       polygon (no NaN, no degeneration to disconnected void).
    2. The cross-coupling ratio of the MSE-polished candidate is finite —
       i.e. the polished polygon admits a non-degenerate FEA solve.

    The *qualitative* "is MSE preserving symmetry better than compliance?"
    question is left to the experiment log because the answer depends on
    the seed topology AND the spec geometry (port co-location).
    """
    import math

    spec = load_spec(PRESET_PATH)
    params = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.75)

    # Original (no polish) — sanity check the baseline FEA solve exists.
    cand = params.to_candidate(spec)
    cc_original = _cross_coupling_ratio_for_candidate(cand, spec)
    assert math.isfinite(cc_original), (
        f"baseline cross_coupling_ratio={cc_original} non-finite — "
        "preset itself is degenerate, can't run the polish wiring test"
    )

    # MSE polish via the new dispatch path.
    spec_mse = spec.model_copy(deep=True)
    spec_mse.fab.polish_strategy = "density_mechanism"
    cand_mse = params.to_candidate(spec_mse)
    polished_mse = dispatch_polish(cand_mse, spec_mse)
    poly_mse = getattr(polished_mse, "_polished_polygon", None)
    assert poly_mse is not None, "MSE polish failed to produce polygon"
    assert poly_mse.area > 0, (
        f"MSE polish produced non-positive area: {poly_mse.area}"
    )

    # FEA on the polished polygon must converge to a finite cross-coupling
    # value. Non-finite would mean the extracted polygon broke a load path.
    cc_mse = _cross_coupling_ratio_for_candidate(polished_mse, spec_mse)
    assert math.isfinite(cc_mse), (
        f"MSE polish produced non-finite cross_coupling_ratio={cc_mse}; "
        "likely a non-physical extraction (NaN / disconnected void). "
        "See experiment-log bail conditions."
    )
