from pathlib import Path

import pytest

from flexure_designer.spec import Spec, load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_load_toy_flexure() -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    assert isinstance(spec, Spec)
    assert spec.project.name == "toy-z-flexure"
    assert spec.units == "mm"
    assert spec.plate.thickness == 5.0
    assert spec.plate.material.name == "PETG"
    assert spec.plate.material.young_modulus_gpa == 2.0
    assert spec.regions.fixed_mount.size == (60.0, 8.0)
    assert spec.regions.actuator_pad.radius == 4.0
    assert spec.regions.actuator_allowed_area is not None
    assert spec.regions.actuator_allowed_area.shape == "rectangle"
    assert len(spec.fixed_holes) == 4
    assert spec.symmetry is not None
    assert spec.symmetry.mirror_axis == "y"
    assert spec.symmetry.at_x == 40.0
    assert spec.fab.min_web_thickness == 1.2
    assert spec.motion.intended_dof == "x"
    assert spec.motion.actuator_dof == "x"
    assert spec.motion.target_stroke == 1.0
    assert spec.fitness.parasitic_ratio_min == 200.0
    assert spec.optimizer.population == 100
    assert len(spec.optimizer.seeding) == 2


def test_load_missing_file() -> None:
    with pytest.raises(FileNotFoundError):
        load_spec(Path("does-not-exist.yaml"))


def test_region_outside_plate_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        """
project: { name: bad }
units: mm
plate:
  outline: [[0,0],[10,0],[10,10],[0,10]]
  thickness: 1
  material: { name: x, young_modulus_gpa: 2.0, poisson_ratio: 0.3, yield_mpa: 50 }
regions:
  fixed_mount: { shape: rectangle, xy: [50,50], size: [5,5] }
  moving_platform: { shape: rectangle, xy: [0,8], size: [10,2] }
  actuator_pad: { shape: circle, center: [5,8], radius: 1 }
fab: { min_web_thickness: 0.5, min_cut_radius: 0.2 }
motion: { intended_dof: y, target_stroke: 0.5, max_actuator_force_n: 1 }
fitness: { parasitic_ratio_min: 100, yield_safety_factor: 2.0 }
optimizer: { population: 10, generations: 5 }
"""
    )
    with pytest.raises(ValueError, match="outside the plate outline"):
        load_spec(bad)


def test_actuator_allowed_area_cannot_overlap_keepouts(tmp_path: Path) -> None:
    bad = tmp_path / "bad-allowed-area.yaml"
    bad.write_text(
        """
project: { name: bad }
units: mm
plate:
  outline: [[0,0],[20,0],[20,20],[0,20]]
  thickness: 1
  material: { name: x, young_modulus_gpa: 2.0, poisson_ratio: 0.3, yield_mpa: 50 }
regions:
  fixed_mount: { shape: rectangle, xy: [0,0], size: [4,4] }
  moving_platform: { shape: rectangle, xy: [16,16], size: [4,4] }
  actuator_pad: { shape: circle, center: [10,15], radius: 1 }
  actuator_allowed_area: { shape: circle, center: [2,2], radius: 2.5 }
fab: { min_web_thickness: 0.5, min_cut_radius: 0.2 }
motion: { intended_dof: y, target_stroke: 0.5, max_actuator_force_n: 1 }
fitness: { parasitic_ratio_min: 100, yield_safety_factor: 2.0 }
optimizer: { population: 10, generations: 5 }
"""
    )
    with pytest.raises(ValueError, match="actuator_allowed_area"):
        load_spec(bad)


def test_motion_actuator_dof_defaults_to_intended_dof(tmp_path: Path) -> None:
    spec_file = tmp_path / "defaults.yaml"
    spec_file.write_text(
        """
project: { name: defaults }
units: mm
plate:
  outline: [[0,0],[10,0],[10,10],[0,10]]
  thickness: 1
  material: { name: x, young_modulus_gpa: 2.0, poisson_ratio: 0.3, yield_mpa: 50 }
regions:
  fixed_mount: { shape: rectangle, xy: [0,0], size: [2,2] }
  moving_platform: { shape: rectangle, xy: [8,8], size: [2,2] }
  actuator_pad: { shape: circle, center: [5,5], radius: 1 }
fab: { min_web_thickness: 0.5, min_cut_radius: 0.2 }
motion: { intended_dof: theta_z, target_stroke: 0.5, max_actuator_force_n: 1 }
fitness: { parasitic_ratio_min: 100, yield_safety_factor: 2.0 }
optimizer: { population: 10, generations: 5 }
"""
    )
    spec = load_spec(spec_file)
    assert spec.motion.intended_dof == "theta_z"
    assert spec.motion.actuator_dof == "theta_z"


def test_optimizer_seeding_accepts_compound_parallel_blade(tmp_path: Path) -> None:
    """Phase 5 audit-fix: ``optimizer.seeding`` previously only accepted three
    legacy template names. After broadening to the full ``SeederTemplate``
    enum, YAMLs may request any of the 12 registry templates directly —
    including ``compound_parallel_blade`` (the one the audit caught).
    """
    spec_file = tmp_path / "compound-seed.yaml"
    spec_file.write_text(
        """
project: { name: compound-seed }
units: mm
plate:
  outline: [[0,0],[10,0],[10,10],[0,10]]
  thickness: 1
  material: { name: x, young_modulus_gpa: 2.0, poisson_ratio: 0.3, yield_mpa: 50 }
regions:
  fixed_mount: { shape: rectangle, xy: [0,0], size: [2,2] }
  moving_platform: { shape: rectangle, xy: [8,8], size: [2,2] }
  actuator_pad: { shape: circle, center: [5,5], radius: 1 }
fab: { min_web_thickness: 0.5, min_cut_radius: 0.2 }
motion: { intended_dof: x, target_stroke: 0.5, max_actuator_force_n: 1 }
fitness: { parasitic_ratio_min: 100, yield_safety_factor: 2.0 }
optimizer:
  population: 10
  generations: 5
  seeding:
    - { template: compound_parallel_blade, count: 10 }
"""
    )
    spec = load_spec(spec_file)
    assert len(spec.optimizer.seeding) == 1
    assert spec.optimizer.seeding[0].template.value == "compound_parallel_blade"
