import pytest
from flexure_designer_next.problem import (
    Region, Material2D, Port, PrecisionStageProblem,
)


def test_region_is_frozen_and_holds_bounds():
    r = Region(x_min_mm=0.0, y_min_mm=0.0, x_max_mm=80.0, y_max_mm=8.0)
    assert r.x_min_mm == 0.0 and r.x_max_mm == 80.0
    with pytest.raises(Exception):
        r.x_min_mm = 1.0  # frozen


def test_material2d_holds_al_6061_properties():
    m = Material2D(
        name="al_6061_t6",
        youngs_modulus_mpa=68900.0,
        poissons_ratio=0.33,
        yield_mpa=276.0,
        density_kg_m3=2700.0,
    )
    assert m.youngs_modulus_mpa == 68900.0
    assert m.poissons_ratio == 0.33


def test_port_requires_xy_dof():
    p = Port(
        name="actuator",
        region=Region(0.0, 0.0, 80.0, 8.0),
        dof="y",
    )
    assert p.dof == "y"


def test_precision_stage_problem_assembles():
    mount = Region(0.0, 0.0, 80.0, 8.0)
    payload = Region(0.0, 72.0, 80.0, 80.0)
    actuator = Port(name="actuator", region=payload, dof="y")
    output = Port(name="platform", region=payload, dof="y")
    problem = PrecisionStageProblem(
        domain_width_mm=80.0,
        domain_height_mm=80.0,
        plate_thickness_mm=5.0,
        material=Material2D("al", 68900.0, 0.33, 276.0, 2700.0),
        fixed_solid_regions=(mount,),
        fixed_void_regions=(),
        input_port=actuator,
        output_port=output,
        target_stroke_mm=0.010,
        max_input_force_n=100.0,
    )
    assert problem.target_stroke_mm == 0.010
    assert problem.cross_coupling_max == 0.01  # default
    assert problem.stress_safety_factor == 2.0  # default
