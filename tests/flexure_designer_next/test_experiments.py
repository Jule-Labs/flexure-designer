# tests/flexure_designer_next/test_experiments.py
import json
from pathlib import Path

import numpy as np
import pytest

from flexure_designer_next.experiments import (
    RunRecord,
    save_run_record,
    wli_z_stage_testbed,
)
from flexure_designer_next.problem import PrecisionStageProblem


def test_wli_testbed_returns_correctly_sized_problem():
    problem = wli_z_stage_testbed()
    assert isinstance(problem, PrecisionStageProblem)
    assert problem.domain_width_mm == 80.0
    assert problem.domain_height_mm == 80.0
    assert problem.plate_thickness_mm == 5.0
    assert problem.material.name == "al_6061_t6"
    assert problem.target_stroke_mm == 0.010
    assert problem.cross_coupling_max == 0.01
    # Mount at bottom, output port at top (in y-direction)
    assert len(problem.fixed_solid_regions) == 1
    mount = problem.fixed_solid_regions[0]
    assert mount.y_min_mm == 0.0
    assert mount.y_max_mm == 8.0
    assert problem.output_port.dof == "y"
    assert problem.input_port.dof == "y"


def test_wli_testbed_optional_force_override():
    problem_default = wli_z_stage_testbed()
    problem_lowF = wli_z_stage_testbed(max_input_force_n=20.0)
    assert problem_default.max_input_force_n == 50.0
    assert problem_lowF.max_input_force_n == 20.0


def test_wli_testbed_optional_target_override():
    problem = wli_z_stage_testbed(target_stroke_mm=0.007)
    assert problem.target_stroke_mm == 0.007


def test_run_record_round_trip(tmp_path: Path) -> None:
    """RunRecord.save writes config.json + metrics.json + density.npy.
    Metadata round-trips exactly when reloaded."""
    record = RunRecord(
        experiment_name="test_smoke",
        seed=42,
        config={"foo": 1, "bar": [1, 2, 3]},
        density_final=np.array([[0.1, 0.5], [0.9, 0.3]]),
        metrics_history=[
            {"loss": 1.0, "stroke": 0.005},
            {"loss": 0.5, "stroke": 0.008},
        ],
    )
    out_dir = save_run_record(record, base_dir=tmp_path)
    assert out_dir.exists()
    config = json.loads((out_dir / "config.json").read_text())
    assert config["foo"] == 1
    assert config["seed"] == 42
    metrics = json.loads((out_dir / "metrics.json").read_text())
    assert metrics[0]["loss"] == 1.0
    assert metrics[1]["stroke"] == 0.008
    rho = np.load(out_dir / "density.npy")
    assert np.allclose(rho, record.density_final)
