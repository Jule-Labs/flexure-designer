import math, pytest
from flexure_designer_gen3.builder.stiffness_map import stiffness_map, check_function_tag, AXES
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.serpentine import build_serpentine

def test_cantilever_pins_analytic_stiffness():
    comp = get_example("single_blade_cantilever")
    p = comp.modules[0].parameters
    L, t, h = float(p["length_mm"]), float(p["thickness_mm"]), float(p["out_of_plane_thickness_mm"])
    assert p.get("material", "spring_steel") == "spring_steel"
    E = 200_000.0  # spring_steel, the example's material
    Iz, Iop, A = h * t**3 / 12, t * h**3 / 12, t * h
    sm = stiffness_map(comp, reference="output")
    assert sm.travel_axis == "y"
    assert math.isclose(sm.k["y"], 3 * E * Iz / L**3, rel_tol=0.03)     # free-tip cantilever, transverse
    assert math.isclose(sm.k["x"], E * A / L, rel_tol=0.03)             # axial
    assert math.isclose(sm.k["z"], 3 * E * Iop / L**3, rel_tol=0.03)    # out-of-plane
    assert set(sm.k) == set(AXES) and sm.fidelity == "beam-linear-isotropic"

def test_serpentine_kit_recipe_rectangular_torsion(monkeypatch):
    from flexure_designer_gen3.builder import oop_frame

    comp = with_material(build_serpentine({"n_folds": 3, "blade_len_mm": 24.0, "blade_t_mm": 0.9,
                         "pitch_mm": 10.0, "strand_sep_mm": 18.0, "out_of_plane_mm": 4.0}), "pla")
    sm = stiffness_map(comp)
    assert math.isclose(sm.k["y"], 0.637, rel_tol=0.01)
    assert math.isclose(sm.k["x"], 0.336, rel_tol=0.01)
    # Keep PLA nu=0.36 fixed and isolate the section law from the material change.
    assert math.isclose(sm.k["z"], 0.135598, rel_tol=0.01)
    monkeypatch.setattr(
        oop_frame, "rectangular_torsion_constant", lambda t, h: max(t, h) * min(t, h)**3 / 3
    )
    old = stiffness_map(comp)
    assert math.isclose(old.k["z"], 0.1577, rel_tol=0.01)
    for axis in ("x", "y"):
        assert old.k[axis] == pytest.approx(sm.k[axis])
    assert sm.softest_axis == "z"                     # travel is NOT the softest: it is a spring
    assert not check_function_tag(sm, "guide").ok
    assert check_function_tag(sm, "spring").ok

def test_parallel_guide_is_softest_along_travel():
    sm = stiffness_map(get_example("parallel_guide"))
    assert sm.travel_axis == "x"
    assert sm.softest_axis == "x"
    assert sm.ratio_to_travel["y"] > 1.0 and sm.ratio_to_travel["z"] > 1.0
    assert set(sm.ratio_to_travel) == {"y", "z"}      # rotations are a different unit family

def test_compliance_is_symmetric_and_to_dict_roundtrips():
    sm = stiffness_map(get_example("parallel_guide"))
    C = sm.compliance
    for i in range(6):
        for j in range(6):
            scale = max(abs(C[i][i]), abs(C[j][j]), 1e-12)
            assert abs(C[i][j] - C[j][i]) <= 1e-6 * scale
    d = sm.to_dict()
    assert d["fidelity"] == "beam-linear-isotropic" and len(d["compliance"]) == 6

def test_unknown_reference_or_missing_anchor_raises():
    with pytest.raises(ValueError):
        stiffness_map(get_example("parallel_guide"), reference="sideways")


def _hand_built_map(ratio_to_travel):
    # A hand-built StiffnessMap bypassing the solver entirely (F9 regression):
    # only ratio_to_travel matters for check_function_tag's gate logic, so
    # the rest of the fields are filler with plausible shapes.
    from flexure_designer_gen3.builder.stiffness_map import StiffnessMap
    zero_row = (0.0,) * 6
    return StiffnessMap(
        reference="output", reference_node="n", travel_axis="x",
        compliance=(zero_row,) * 6,
        k={"x": 1.0, "y": 1.0 / 30.0, "z": 1.0 / 30.0, "rx": 1.0, "ry": 1.0, "rz": 1.0},
        ratio_to_travel=ratio_to_travel,
        softest_axis="x",
        cross_coupling_in_plane=((0.0, 0.0, 0.0),) * 3,
    )


def test_check_function_tag_fails_closed_on_infinite_ratio():
    # F9: an infinite off-axis ratio must NOT trivially pass `r >= min_ratio`
    # (inf >= 20.0 is True) -- it must be treated as untrustworthy and fail.
    sm = _hand_built_map({"y": float("inf"), "z": 30.0})
    fc = check_function_tag(sm, "guide")
    assert fc.ok is False
    assert "y" in fc.failing
    assert any("y" in note and "ratio not finite" in note for note in fc.notes)


def test_check_function_tag_fails_closed_on_nan_ratio():
    sm = _hand_built_map({"y": float("nan"), "z": 30.0})
    fc = check_function_tag(sm, "guide")
    assert fc.ok is False
    assert "y" in fc.failing
    assert any("y" in note and "ratio not finite" in note for note in fc.notes)
