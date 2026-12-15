import dataclasses, math, pytest
import flexure_designer_gen3.builder.coupon as coupon_mod
from flexure_designer_gen3.builder.coupon import (
    AIKOH_4001, size_for_gauge, set_blade_thickness, set_flexure_thickness,
    load_recipe_composition, long_parallel_guide)
from flexure_designer_gen3.builder.materials import with_material, dominant_material
from flexure_designer_gen3.builder.serpentine import build_serpentine
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.stiffness_map import stiffness_map

def _serp(t=0.9, depth=4.0):
    return with_material(build_serpentine({"n_folds": 3, "blade_len_mm": 24.0, "blade_t_mm": t,
                         "pitch_mm": 10.0, "strand_sep_mm": 18.0, "out_of_plane_mm": depth}), "pla")

def test_set_blade_thickness_does_not_mutate_and_scales_stiffness_cubically():
    base = _serp()
    thick = set_blade_thickness(base, 1.8)
    assert all(m.parameters["thickness_mm"] == 0.9 for m in base.modules if "thickness_mm" in m.parameters)
    k0, k1 = stiffness_map(base).k["y"], stiffness_map(thick).k["y"]
    assert math.isclose(k1 / k0, 8.0, rel_tol=0.05)

def test_serpentine_sized_to_aikoh_lands_in_the_window():
    sized = size_for_gauge(_serp(), rated_deflection_mm=2.0, depth_mm=5.0)
    g = sized.force_at_rated_n / 9.81 * 1000
    assert 600 <= g <= 800, g
    assert math.isclose(sized.force_at_rated_n, sized.k_travel_n_per_mm * 2.0, rel_tol=1e-6)
    assert sized.depth_mm == 5.0 and 1.0 < sized.blade_thickness_mm < 2.5
    assert sized.stress_fraction_of_yield is not None and sized.stress_fraction_of_yield <= 0.5
    assert sized.dial_steps_at_rated == pytest.approx(sized.force_at_rated_n / AIKOH_4001.resolution_n)

# 20 mm example blades are buried 5 mm in the stage (15 mm free); a 2 mm stroke on that free
# length is ~2.2% strain in PLA — sizing to the gauge window over-stresses the material well past yield
def test_parallel_guide_example_is_too_short_for_pla_at_2mm():
    with pytest.raises(ValueError, match="yield"):
        size_for_gauge(with_material(get_example("parallel_guide"), "pla"), rated_deflection_mm=2.0, depth_mm=3.0)

def test_long_parallel_guide_sizes_into_window():
    sized = size_for_gauge(with_material(long_parallel_guide(), "pla"), rated_deflection_mm=2.0, depth_mm=5.0)
    assert 0.6 <= sized.force_fraction_of_full_scale <= 0.8
    assert 1.6 < sized.blade_thickness_mm < 2.1
    assert sized.stress_fraction_of_yield <= 0.5
    assert sized.travel_axis == "x"

def test_unreachable_target_raises_with_range():
    with pytest.raises(ValueError, match="reachable"):
        size_for_gauge(_serp(), rated_deflection_mm=0.02, depth_mm=4.0)   # needs k ≈ 343 N/mm; t = 6 mm gives ≈ 189


def test_size_for_gauge_fails_closed_when_stress_cannot_be_evaluated(monkeypatch):
    """Codex H4: the stress gate must fail CLOSED (raise) when the linear proxy can't compute
    a peak stress, not silently approve the coupon with only a note."""
    monkeypatch.setattr(coupon_mod, "peak_bending_stress_mpa", lambda *a, **k: None)
    with pytest.raises(ValueError, match="stress check"):
        size_for_gauge(_serp(), rated_deflection_mm=2.0, depth_mm=5.0)


def test_size_for_gauge_allow_unverified_stress_opts_out_of_the_gate(monkeypatch):
    """`allow_unverified_stress=True` is the explicit opt-out: sizing proceeds and the gap is
    recorded as a note instead of raising."""
    monkeypatch.setattr(coupon_mod, "peak_bending_stress_mpa", lambda *a, **k: None)
    sized = size_for_gauge(_serp(), rated_deflection_mm=2.0, depth_mm=5.0,
                           allow_unverified_stress=True)
    assert sized.peak_stress_mpa is None
    assert sized.stress_fraction_of_yield is None
    assert any("could not be evaluated" in n for n in sized.notes)


def test_size_for_gauge_gates_on_weakest_compliant_material_not_the_majority(monkeypatch):
    """Codex H4: the stress gate must use the MINIMUM yield among compliant modules, not
    `dominant_material`'s majority vote — a mostly-PLA composition with one blade tagged
    `spring_steel` must still gate at PLA's 50 MPa yield. A fixed 30 MPa stress is only 2% of
    steel's yield (would incorrectly PASS a dominant-single-material gate) but 60% of PLA's
    yield (correctly FAILS at the default 50% max_stress_fraction)."""
    comp = with_material(_serp(), "pla")
    blades = [m for m in comp.modules if m.module_id in coupon_mod.BLADE_MODULE_IDS]
    assert len(blades) >= 2
    first = blades[0]
    steel_params = dict(first.parameters)
    steel_params["material"] = "spring_steel"
    new_modules = tuple(
        dataclasses.replace(m, parameters=steel_params) if m is first else m
        for m in comp.modules
    )
    comp = dataclasses.replace(comp, modules=new_modules)
    assert dominant_material(comp) == "pla"   # majority vote also happens to be the weakest here

    monkeypatch.setattr(coupon_mod, "peak_bending_stress_mpa", lambda *a, **k: 30.0)
    with pytest.raises(ValueError, match="yield"):
        size_for_gauge(comp, rated_deflection_mm=2.0, depth_mm=5.0)


def test_input_and_output_reference_agree_on_same_body_mechanisms():
    """The serpentine and long-parallel-guide recipes have their input and output anchors on
    the SAME rigid body, so sizing at reference="input" vs reference="output" must land on
    (numerically) the same k -- this is the guarantee that switching size_for_gauge's default
    reference to "input" does not move these two existing pinned coupons."""
    for comp in (_serp(), with_material(long_parallel_guide(), "pla")):
        s_in = size_for_gauge(comp, rated_deflection_mm=2.0, depth_mm=5.0, reference="input")
        s_out = size_for_gauge(comp, rated_deflection_mm=2.0, depth_mm=5.0, reference="output")
        assert s_in.k_travel_n_per_mm == pytest.approx(s_out.k_travel_n_per_mm, abs=1e-6)
        assert s_in.reference == "input" and s_out.reference == "output"


def test_compound_reducer_sizes_at_the_input():
    # 1.2 mm trips the stress gate (peak stress 53% of yield > the 50% max_stress_fraction
    # ceiling) at this recipe's fidelity -- 1.0 mm is the rated deflection that clears it
    # (Controller check, 2026-09-08: ~2.23 mm blades at ~47% of yield).
    comp = with_material(load_recipe_composition("compound_reducer_v1"), "pla")
    s = size_for_gauge(comp, rated_deflection_mm=1.0, depth_mm=8.0)
    assert 0.6 <= s.force_fraction_of_full_scale <= 0.8
    assert s.stress_fraction_of_yield is not None and s.stress_fraction_of_yield <= 0.5
    assert 1.7 < s.blade_thickness_mm < 2.7
    assert s.notch_thickness_mm == pytest.approx(0.8 * s.blade_thickness_mm)
    assert s.travel_axis == "y"
    assert s.reference == "input"


def test_compound_reducer_output_reference_is_the_trap():
    comp = with_material(load_recipe_composition("compound_reducer_v1"), "pla")
    with pytest.raises(ValueError, match="reachable"):
        size_for_gauge(comp, rated_deflection_mm=1.0, depth_mm=8.0, reference="output")


def test_size_for_gauge_accepts_capped_solution_inside_window():
    """Reducer-R8: at the 2026-09-08 junction-void sweep's 1.9 mm hard cap, the compound
    reducer's 70% target force is not reachable within [min_thickness_mm, 1.9] mm -- but at
    12 mm depth the force size_for_gauge DOES reach at 1.9 mm (~65% of full scale) lands
    inside the accepted [0.6, 0.8] window, so size_for_gauge must return that capped solution
    instead of raising."""
    comp = with_material(load_recipe_composition("compound_reducer_v1"), "pla")
    sized = size_for_gauge(comp, rated_deflection_mm=1.0, depth_mm=12.0, max_thickness_mm=1.9)
    assert sized.blade_thickness_mm == pytest.approx(1.9)
    assert 0.6 <= sized.force_fraction_of_full_scale <= 0.8
    assert any("capped" in n for n in sized.notes)
    assert sized.stress_fraction_of_yield is not None and sized.stress_fraction_of_yield <= 0.5

    # A tighter cap (1.2 mm) does not reach even the accepted window -- must still raise, with
    # the same "reachable" message as the uncapped unreachable-target case.
    with pytest.raises(ValueError, match="reachable"):
        size_for_gauge(comp, rated_deflection_mm=1.0, depth_mm=12.0, max_thickness_mm=1.2)


def test_set_flexure_thickness_scales_notches_and_does_not_mutate():
    base = with_material(load_recipe_composition("compound_reducer_v1"), "pla")
    orig_blade_t = {m.instance_id: m.parameters["thickness_mm"] for m in base.modules
                    if m.module_id in coupon_mod.BLADE_MODULE_IDS}
    orig_notch_t = {m.instance_id: m.parameters["notch_thickness_mm"] for m in base.modules
                    if m.module_id == "notch_hinge"}

    thick = set_flexure_thickness(base, 2.0, depth_mm=8.0)

    # original composition is untouched
    for m in base.modules:
        if m.module_id in coupon_mod.BLADE_MODULE_IDS:
            assert m.parameters["thickness_mm"] == orig_blade_t[m.instance_id]
        if m.module_id == "notch_hinge":
            assert m.parameters["notch_thickness_mm"] == orig_notch_t[m.instance_id]

    # the returned copy has blades AND notches scaled together
    saw_blade = saw_notch = False
    for m in thick.modules:
        if m.module_id in coupon_mod.BLADE_MODULE_IDS:
            assert m.parameters["thickness_mm"] == 2.0
            assert m.parameters["out_of_plane_thickness_mm"] == 8.0
            saw_blade = True
        if m.module_id == "notch_hinge":
            assert m.parameters["notch_thickness_mm"] == pytest.approx(0.8 * 2.0)
            assert m.parameters["out_of_plane_thickness_mm"] == 8.0
            saw_notch = True
    assert saw_blade and saw_notch

    # notch_scale is a keyword override
    custom = set_flexure_thickness(base, 2.0, depth_mm=8.0, notch_scale=0.5)
    for m in custom.modules:
        if m.module_id == "notch_hinge":
            assert m.parameters["notch_thickness_mm"] == pytest.approx(0.5 * 2.0)
