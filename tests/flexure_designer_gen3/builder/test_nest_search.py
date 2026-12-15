"""Tests for the try-all-pairs series nesting engine (builder/nest_search.py)."""
import flexure_designer_gen3.builder  # noqa: F401 — registration

from flexure_designer_gen3.builder.compound import (
    COMPOUND_PARALLELOGRAM_PARAMS as CP, SYMMETRIC_BASELINE_TILT,
)
from flexure_designer_gen3.builder.nest_search import (
    build_nested_chained, build_nested_series, run_nest_search, valid_chained_pairs,
    valid_series_pairs,
)
from flexure_designer_gen3.builder.precision import precision_report


def _split_compound_params():
    return ({"blade_len_mm": CP["outer_blade_len_mm"], "blade_t_mm": CP["outer_blade_t_mm"],
             "span_mm": CP["outer_span_mm"]},
            {"blade_len_mm": CP["inner_blade_len_mm"], "blade_t_mm": CP["inner_blade_t_mm"],
             "span_mm": CP["inner_span_mm"]})


def test_valid_series_pairs():
    # Outer must have host_body_id (all three: guide/lever/compound_parallelogram qualify).
    # Inner must share at least one axis with the outer (intersection rule excludes cross-axis
    # untested pairings).  Axis support: guide=(x,y), lever=(y,), compound_parallelogram=(x,y).
    #
    # NOTE: compound_parallelogram now supports both 'x' and 'y' (y-axis variant added).
    # This unlocks lever↔compound_parallelogram pairings via the shared 'y' axis.
    #
    # guide(x,y) outer × guide(x,y) inner → x∩y ≠ ∅ ✓
    # guide(x,y) outer × lever(y,) inner → y ✓
    # guide(x,y) outer × compound_parallelogram(x,y) inner → x,y ✓
    # lever(y,) outer × guide(x,y) inner → y ✓
    # lever(y,) outer × lever(y,) inner → y ✓
    # lever(y,) outer × compound_parallelogram(x,y) inner → y ✓  (NEW — y now in compound's axes)
    # compound_parallelogram(x,y) outer × guide(x,y) inner → x,y ✓
    # compound_parallelogram(x,y) outer × lever(y,) inner → y ✓  (NEW — y now in compound's axes)
    # compound_parallelogram(x,y) outer × compound_parallelogram(x,y) inner → x,y ✓
    assert set(valid_series_pairs()) == {
        ("guide", "guide"),
        ("guide", "lever"),
        ("guide", "compound_parallelogram"),
        ("lever", "guide"),
        ("lever", "lever"),
        ("lever", "compound_parallelogram"),           # NEW: shared y axis
        ("compound_parallelogram", "guide"),
        ("compound_parallelogram", "lever"),           # NEW: shared y axis
        ("compound_parallelogram", "compound_parallelogram"),
    }


def test_build_nested_series_reproduces_compound():
    op, ip = _split_compound_params()
    pr = precision_report(build_nested_series("guide", "guide", op, ip))
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py): blade
    # segments welded INSIDE a rigid body are now stiffened to rigid_stub, so the
    # inner blades flex only over their effective FREE length. The old <5e-7 tilt
    # and ~2.8e-6 parasitic were ARTIFACTS of the over-compliance bug (the beam
    # was ~1000x cleaner than the part). With the fix the composed beam moves
    # toward the realized FEA: verify_realized(wire_edm) on this exact composition
    # reports parasitic ≈ 2.1e-3, vs the now-corrected beam parasitic ≈ 2.1e-4 (was
    # 2.8e-6) and tilt ≈ 3.0e-5 (was 2.2e-7). Both shift an order of magnitude
    # TOWARD realized. Ratio stays unity (1:1 guide). Thresholds widened to the
    # corrected, more-honest values (still << any operational tilt of concern).
    assert pr.ok and pr.tilt_rad_per_mm < 1e-4 and abs(pr.reduction_ratio - 1.0) < 0.05


def test_run_nest_search_finds_feasible():
    res = run_nest_search(pairs=[("guide", "guide")], pop_size=8, n_gen=3, seed=0)
    assert len(res) == 1
    assert res[0].best_objectives is not None and res[0].n_feasible > 0
    assert res[0].best_objectives[0] < SYMMETRIC_BASELINE_TILT  # tilt beats the symmetric baseline


def test_run_nest_search_handles_infeasible():
    # series nesting can't amplify a guide 5-10x -> nothing clears the band
    res = run_nest_search(pairs=[("guide", "guide")], ratio_band=(5.0, 10.0),
                          pop_size=6, n_gen=2, seed=0)
    assert res[0].best_objectives is None and res[0].n_feasible == 0


_LEVER = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0}


def test_valid_chained_pairs():
    # Default axis='y': both recipes must support 'y'.
    # guide=(x,y) supports y ✓; lever=(y,) supports y ✓; compound_parallelogram=(x,y) supports y ✓.
    #
    # NOTE: compound_parallelogram now supports both 'x' and 'y' (y-axis variant added), so it
    # participates in all y-axis chained pairs.  9 pairs total (3×3 for guide/lever/compound).
    assert set(valid_chained_pairs()) == {
        ("guide", "guide"),
        ("guide", "lever"),
        ("guide", "compound_parallelogram"),           # NEW: compound supports y
        ("lever", "guide"),
        ("lever", "lever"),
        ("lever", "compound_parallelogram"),           # NEW: compound supports y
        ("compound_parallelogram", "guide"),           # NEW: compound supports y
        ("compound_parallelogram", "lever"),           # NEW: compound supports y
        ("compound_parallelogram", "compound_parallelogram"),  # NEW: compound supports y
    }


def test_valid_chained_pairs_x_axis():
    # axis='x': both recipes must support 'x'.
    # guide=(x,y) supports x ✓; lever=(y,) does NOT ✗; compound_parallelogram=(x,) supports x ✓.
    # This locks the capability-filtering mechanism: compound_parallelogram appears in x-axis pairs
    # but lever is excluded.
    assert set(valid_chained_pairs(axis="x")) == {
        ("guide", "guide"),
        ("guide", "compound_parallelogram"),
        ("compound_parallelogram", "guide"),
        ("compound_parallelogram", "compound_parallelogram"),
    }


def test_build_nested_chained_amplifies():
    pr = precision_report(build_nested_chained("lever", "guide", _LEVER, _GUIDE))
    assert pr.ok
    assert 0.25 < pr.reduction_ratio < 0.42   # ~3x amplify
    assert pr.tilt_rad_per_mm < 5e-3           # clean (guide final stage)


def test_run_nest_search_chained_ranks_clean_amplifier():
    res = run_nest_search(kind="chained", pop_size=6, n_gen=2, seed=0)
    # Cleanest amplifier ranks first. Pin updated 2026-06-12 (noise-floor
    # convergence fix): lever→compound_parallelogram previously DIED on a
    # false CR divergence (the stub-heavy compound parallelogram sat on the
    # solver's FP residual plateau under the small eval loads); with honest
    # convergence it wins on tilt by ~600x (2.4e-7 vs lever→guide 1.4e-4)
    # and also carries lower parasitic and stress. lever→guide stays the
    # runner-up among feasible amplifiers.
    assert (res[0].outer_key, res[0].inner_key) == ("lever", "compound_parallelogram")
    assert (res[1].outer_key, res[1].inner_key) == ("lever", "guide")
    gg = next(r for r in res if (r.outer_key, r.inner_key) == ("guide", "guide"))
    assert gg.best_objectives is None          # 1:1 fails the amplify gate (not an amplifier)
