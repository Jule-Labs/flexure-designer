"""Task 6 — Tier-2 physical validation of the coupled-FE lowering engine.

Proves the engine on flexures COMPOSED from primitives (not hand-written
models), exercising the full user-facing path `audit_composition`:

1. A true parallel guide (two parallel fixed_guided_blades + a rigid stage),
   driven in its compliant direction, produces real coupled physics: ratio
   ~1.0, sane bending-dominated stress, small parasitic, converged, and a
   fidelity-stable answer. -> badge "audit-valid".
2. The coupled numbers TRACK the geometry (thicker blades -> higher stress),
   proving the audit runs live FE on the user's mechanism rather than echoing
   cached/canonical numbers.
3. An under-constrained single-blade-per-stage series is an honest
   non-convergence (a real near-mechanism, fidelity-independent) -> badge
   "audit-failed" with a failure reason, never a faked number.

See docs/experiments/2026-05-28-builder-coupled-fe-compound-parallelogram.md
for the full characterization (incl. the 4-port-island limitation that blocks
a stacked two-stage compound parallelogram today).
"""
import pytest

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)


def _blade(thickness_mm: float = 0.5, n_seg: int = 8) -> dict:
    return {
        "length_mm": 20.0,
        "thickness_mm": thickness_mm,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": n_seg,
    }


def _parallel_guide(thickness_mm: float = 0.5, n_seg: int = 8) -> Composition:
    """Two parallel vertical blades (x=10, x=30) from ground (y=5) up to a
    rigid stage at y=25; driven in x (the blades' compliant/bending axis).

    Blade guided ends coincide with the stage island's W/E ports:
      bA.guided_end (10,25) == stage.port_w ; bB.guided_end (30,25) == stage.port_e
    """
    return Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
        anchors=(
            Anchor(id="mountA", role="mount", x_mm=10.0, y_mm=5.0),
            Anchor(id="mountB", role="mount", x_mm=30.0, y_mm=5.0),
            Anchor(id="input", role="input", x_mm=10.0, y_mm=25.0,
                   force_n=1.0, max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="output", role="output", x_mm=30.0, y_mm=25.0,
                   motion_axis="x"),
        ),
        modules=(
            ModuleInstance(instance_id="bA", module_id="fixed_guided_blade",
                           x_mm=10.0, y_mm=5.0, rotation_deg=90.0,
                           parameters=_blade(thickness_mm, n_seg)),
            ModuleInstance(instance_id="bB", module_id="fixed_guided_blade",
                           x_mm=30.0, y_mm=5.0, rotation_deg=90.0,
                           parameters=_blade(thickness_mm, n_seg)),
            ModuleInstance(instance_id="stage", module_id="rigid_island",
                           x_mm=20.0, y_mm=25.0, rotation_deg=0.0,
                           parameters={"width_mm": 20.0, "height_mm": 10.0}),
        ),
    )


def _single_blade_series() -> Composition:
    """Under-constrained: one blade per stage, stacked through an island,
    driven transversely. A near-mechanism — the coupled solve cannot converge."""
    return Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
        anchors=(
            Anchor(id="mount", role="mount", x_mm=15.0, y_mm=5.0),
            Anchor(id="input", role="input", x_mm=15.0, y_mm=25.0,
                   force_n=1.0, max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="output", role="output", x_mm=15.0, y_mm=65.0,
                   motion_axis="x"),
        ),
        modules=(
            ModuleInstance(instance_id="bl", module_id="fixed_guided_blade",
                           x_mm=15.0, y_mm=5.0, rotation_deg=90.0, parameters=_blade()),
            ModuleInstance(instance_id="isl", module_id="rigid_island",
                           x_mm=15.0, y_mm=35.0, rotation_deg=0.0,
                           parameters={"width_mm": 30.0, "height_mm": 20.0}),
            ModuleInstance(instance_id="bu", module_id="fixed_guided_blade",
                           x_mm=15.0, y_mm=45.0, rotation_deg=90.0, parameters=_blade()),
        ),
    )


def test_parallel_guide_real_coupled_physics():
    """A composed parallel guide solves to real, trustworthy coupled physics."""
    r = audit_composition(_parallel_guide())
    assert r.badge == "audit-valid", (
        f"badge={r.badge}, reason={r.coupled_failure_reason}, "
        f"issues={list(r.composition_issues)}"
    )
    assert r.coupled_converged is True
    # 1:1 guide.
    assert abs(r.coupled_signed_ratio - 1.0) < 0.05, r.coupled_signed_ratio
    assert r.coupled_sign_ok is True
    # Bending-dominated, finite, sane (well under the 1200 MPa ceiling).
    assert 10.0 < r.max_combined_stress_mpa < 500.0, r.max_combined_stress_mpa
    # Parasitic (off-axis) drift is small relative to the 0.1 mm stroke.
    assert abs(r.coupled_parasitic_mm) < 0.05 * 0.1, r.coupled_parasitic_mm


def test_coupled_numbers_track_geometry():
    """Live FE, not cached: thicker blades -> higher bending stress."""
    thin = audit_composition(_parallel_guide(thickness_mm=0.3))
    thick = audit_composition(_parallel_guide(thickness_mm=0.7))
    assert thin.coupled_converged is True and thick.coupled_converged is True
    # Stress genuinely depends on the user's geometry (proves it is not cached),
    # and thicker spring -> higher bending stress for the same stroke.
    assert thick.max_combined_stress_mpa > thin.max_combined_stress_mpa, (
        f"thin={thin.max_combined_stress_mpa}, thick={thick.max_combined_stress_mpa}"
    )


def test_underconstrained_series_reports_honest_failure():
    """A near-mechanism is reported honestly (audit-failed + reason), not faked.

    Under the audit's relaxed residual floor (_AUDIT_TOL_ABS=1e-4, needed for
    multi-stage reducers whose per-step loads are tiny), a floppy mechanism can
    reach numerical equilibrium, so coupled_converged alone is no longer the
    guaranteed catcher — the input-stroke consistency gate is. The contract
    pinned here is the honesty contract: the badge must fail AND a reason must
    be recorded (solver failure_reason, or the achieved-vs-declared stroke
    warning)."""
    # Fixed-load (historical, match_stroke=False) solve: the load is estimated for output = declared
    # stroke x PRBM gain (1.0), but the real FE gain is 4x, so the input stops at 0.025 of 0.1 mm.
    r = audit_composition(_single_blade_series(), match_stroke=False)
    assert r.badge == "audit-failed"
    assert (r.coupled_converged is False) or (r.coupled_input_stroke_ok is False)
    has_solver_reason = bool(r.coupled_failure_reason)
    has_stroke_warning = any("achieved input stroke" in w for w in r.composition_warnings)
    assert has_solver_reason or has_stroke_warning


def test_underconstrained_series_default_audit_exposes_the_gain_mismatch():
    """2026-11-11 (Q-AUDIT-STROKE-MATCH default flip): the stroke-matched audit drives the input to
    the declared stroke (0.23 N, 37 MPa) so the stroke gate no longer fails this design — the stroke
    mismatch used to catch the PRBM-vs-FE gain disagreement incidentally. The honesty contract is now
    carried by the reported fields: FE amplification (~4.0) vs the PRBM chain gain (1.0). The badge
    does NOT gate on that disagreement (finding recorded in
    docs/experiments/2026-11-11-audit-stroke-match-default.md)."""
    r = audit_composition(_single_blade_series())
    assert r.coupled_stroke_matched is True
    assert r.coupled_input_stroke_ok is True
    assert r.coupled_amplification == pytest.approx(4.0, rel=0.02)
    assert r.gain_output_over_input == pytest.approx(1.0, rel=0.02)
    assert r.max_sum_stress_mpa == pytest.approx(37.5, rel=0.05)


def test_stress_ceiling_is_material_aware():
    """The audit-valid stress gate uses the blade material's yield, not a fixed
    1200 MPa — so a low-yield material is not green-lit above its yield
    (2026-05-28 review fix)."""
    from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa

    def _comp(material):
        return Composition(
            envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
            modules=(ModuleInstance(
                instance_id="b", module_id="fixed_guided_blade",
                x_mm=0.0, y_mm=0.0, rotation_deg=0.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5, "material": material},
            ),),
        )

    assert _stress_ceiling_mpa(_comp("spring_steel")) == 1500.0
    assert _stress_ceiling_mpa(_comp("Al6061T6")) == 276.0
    # No compliant blade → default spring-steel yield.
    empty = Composition(envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0), modules=())
    assert _stress_ceiling_mpa(empty) == 1500.0
