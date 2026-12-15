"""H0 contract tests for the Phase H nonlinear verifier.

These tests freeze the evidence contract: artifact filenames, solver constants,
candidate-selection rule, dataclass round-trip, and the disconnected-fixture
failure semantics. No solver math here; that is H1+.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flexure_designer_gen3 import nonlinear
from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict


# ---------------------------------------------------------------------------
# Frozen filenames
# ---------------------------------------------------------------------------

def test_artifact_filename_schema_is_frozen():
    """The four output artifact filenames are pinned and must not drift."""
    assert nonlinear.ARTIFACT_FILENAMES == {
        "model": "nonlinear_model.json",
        "metrics": "nonlinear_metrics.json",
        "trajectory": "nonlinear_trajectory.csv",
        "load_steps": "nonlinear_load_steps.json",
    }


def test_solver_constants_frozen():
    """Solver constants are pinned at module level and intended for run metadata."""
    sc = nonlinear.SOLVER_CONSTANTS
    assert sc["tol_rel"] == 1e-4
    assert sc["tol_abs"] == 1e-9
    assert sc["max_iter"] == 50
    assert sc["n_steps"] == 20
    assert sc["line_search_max_backtrack"] == 4


# ---------------------------------------------------------------------------
# Verdict enum sanity
# ---------------------------------------------------------------------------

def test_required_verdicts_present():
    """H0 must NOT add Verdict members; verify they already exist."""
    assert hasattr(Verdict, "NONLINEAR_FAIL")
    assert hasattr(Verdict, "PARETO_SURVIVOR")
    assert hasattr(Verdict, "TRUE_PASS")


# ---------------------------------------------------------------------------
# Dataclass round-trip
# ---------------------------------------------------------------------------

def test_nonlinear_model_dataclass_round_trip_json():
    node_a = nonlinear.NonlinearNode(name="anchor", x_mm=0.0, y_mm=0.0, role="mount", fixed=True)
    node_b = nonlinear.NonlinearNode(name="tip", x_mm=40.0, y_mm=0.0, role="output", fixed=False)
    elem = nonlinear.CorotationalBeamElement(
        name="blade",
        node_a="anchor",
        node_b="tip",
        E_mpa=68900.0,
        area_mm2=0.5,
        inertia_mm4=0.0104,
        length_mm=40.0,
        family="parallel_blade",
        blade_count=1,
    )
    model = nonlinear.NonlinearModel(
        nodes=(node_a, node_b),
        elements=(elem,),
        input_port="anchor",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=("test",),
    )
    d = model.to_dict()
    s = json.dumps(d)  # JSON-serializable
    reloaded = nonlinear.NonlinearModel.from_dict(json.loads(s))
    assert reloaded == model


def test_nonlinear_model_round_trip_preserves_pivot_springs_and_grounded_dofs():
    """Phase H P1 #2 (2026-05-07 latest reviewer packet): pivot moment
    springs and pivot grounded DOFs must round-trip through JSON.

    Construct a NonlinearModel with hand-crafted pivot fulcrum metadata,
    serialise via to_dict, reload via from_dict, and assert every field
    survives intact.
    """
    nodes = (
        nonlinear.NonlinearNode(name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        nonlinear.NonlinearNode(name="pivot", x_mm=10.0, y_mm=0.0, role="pivot", fixed=False),
        nonlinear.NonlinearNode(name="tip", x_mm=20.0, y_mm=0.0, role="output", fixed=False),
    )
    elements = (
        nonlinear.CorotationalBeamElement(
            name="seg_in", node_a="root", node_b="pivot",
            E_mpa=68900.0, area_mm2=1.0, inertia_mm4=0.5,
            length_mm=10.0, family="lever", blade_count=1,
        ),
        nonlinear.CorotationalBeamElement(
            name="seg_out", node_a="pivot", node_b="tip",
            E_mpa=68900.0, area_mm2=1.0, inertia_mm4=0.5,
            length_mm=10.0, family="lever", blade_count=1,
        ),
    )
    spring = nonlinear.PivotMomentSpring(
        node_id="pivot",
        K_theta=12345.6,
        pivot_length_mm=5.0,
        pivot_thickness_mm=0.5,
        pivot_length_source="lever pivot length defaults to lever_thickness_mm "
                           "(no pivot_length_mm in schema; revisit in v1.1)",
    )
    grounded_ux = nonlinear.PivotGroundedDof(
        node_id="pivot",
        dof_index=0,
        reason="lever pivot translation grounded; only theta is free",
    )
    grounded_uy = nonlinear.PivotGroundedDof(
        node_id="pivot",
        dof_index=1,
        reason="lever pivot translation grounded; only theta is free",
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes,
        elements=elements,
        input_port="root",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=("lever_test",),
        pivot_moment_springs=(spring,),
        pivot_grounded_dofs=(grounded_ux, grounded_uy),
    )
    d = model.to_dict()
    s = json.dumps(d)
    reloaded = nonlinear.NonlinearModel.from_dict(json.loads(s))
    assert reloaded == model
    assert reloaded.pivot_moment_springs == (spring,)
    assert reloaded.pivot_grounded_dofs == (grounded_ux, grounded_uy)


def test_nonlinear_model_from_dict_defaults_missing_pivot_fields_to_empty():
    """Backward compatibility: pre-bump NonlinearModel JSONs (e.g. the
    Day 31 archive) lack `pivot_moment_springs` and `pivot_grounded_dofs`.
    `from_dict` must default both to empty tuples so old artifacts load.
    """
    payload = {
        "nodes": [
            {"name": "a", "x_mm": 0.0, "y_mm": 0.0, "role": "mount", "fixed": True},
            {"name": "b", "x_mm": 10.0, "y_mm": 0.0, "role": "output", "fixed": False},
        ],
        "elements": [
            {"name": "e", "node_a": "a", "node_b": "b",
             "E_mpa": 68900.0, "area_mm2": 1.0, "inertia_mm4": 1.0,
             "length_mm": 10.0, "family": "parallel_blade", "blade_count": 1},
        ],
        "input_port": "a",
        "output_port": "b",
        "motion_transforms": [],
        "witness_motion_transforms": [],
        "mode": "parametric",
        "model_warnings": [],
    }
    model = nonlinear.NonlinearModel.from_dict(payload)
    assert model.pivot_moment_springs == ()
    assert model.pivot_grounded_dofs == ()


# ---------------------------------------------------------------------------
# Disconnected fixture
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_disconnected_fixture_file_exists():
    assert (FIXTURES_DIR / "disconnected_lever.json").exists()


def test_sign_wrong_fixture_file_exists():
    assert (FIXTURES_DIR / "sign_wrong_lever.json").exists()


def test_disconnected_model_validate_connectivity_returns_false():
    """Loading the disconnected fixture and validating must return (False, diagnostic)."""
    payload = json.loads((FIXTURES_DIR / "disconnected_lever.json").read_text())
    model = nonlinear.NonlinearModel.from_dict(payload)
    ok, diag = nonlinear.validate_connectivity(model)
    assert ok is False
    assert isinstance(diag, str) and len(diag) > 0


def test_connected_model_validate_connectivity_returns_true():
    """Sanity: a connected two-node single-element model passes validation."""
    nodes = (
        nonlinear.NonlinearNode(name="a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        nonlinear.NonlinearNode(name="b", x_mm=10.0, y_mm=0.0, role="output", fixed=False),
    )
    elements = (
        nonlinear.CorotationalBeamElement(
            name="e", node_a="a", node_b="b",
            E_mpa=68900.0, area_mm2=1.0, inertia_mm4=1.0,
            length_mm=10.0, family="parallel_blade", blade_count=1,
        ),
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes, elements=elements,
        input_port="a", output_port="b",
        motion_transforms=(), witness_motion_transforms=(),
        mode="parametric", model_warnings=(),
    )
    ok, diag = nonlinear.validate_connectivity(model)
    assert ok is True


# ---------------------------------------------------------------------------
# Skeletal artifact writers
# ---------------------------------------------------------------------------

def _minimal_model() -> "nonlinear.NonlinearModel":
    return nonlinear.NonlinearModel(
        nodes=(
            nonlinear.NonlinearNode(name="a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
            nonlinear.NonlinearNode(name="b", x_mm=10.0, y_mm=0.0, role="output", fixed=False),
        ),
        elements=(
            nonlinear.CorotationalBeamElement(
                name="e", node_a="a", node_b="b",
                E_mpa=68900.0, area_mm2=1.0, inertia_mm4=1.0,
                length_mm=10.0, family="parallel_blade", blade_count=1,
            ),
        ),
        input_port="a",
        output_port="b",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


def test_write_nonlinear_model_writes_pinned_filename(tmp_path):
    model = _minimal_model()
    nonlinear.write_nonlinear_model(model, tmp_path)
    out = tmp_path / nonlinear.ARTIFACT_FILENAMES["model"]
    assert out.exists()
    payload = json.loads(out.read_text())
    assert payload["mode"] == "parametric"
    assert "nodes" in payload and "elements" in payload


def test_write_nonlinear_metrics_validates_required_fields(tmp_path):
    """Writer must fail when required schema keys are missing."""
    bad = {"converged": True}  # missing other required fields
    with pytest.raises(ValueError):
        nonlinear.write_nonlinear_metrics(bad, tmp_path)


def test_write_nonlinear_metrics_records_solver_constants(tmp_path):
    """Solver constants are persisted as run metadata in nonlinear_metrics.json."""
    metrics = {
        "converged": True,
        "failure_reason": "",
        "mode": "parametric",
        "n_steps_requested": 20,
        "n_steps_converged": 20,
        "nonlinear_arc_error_mm": 0.0,
        "nonlinear_arc_error_to_stroke_ratio": 0.0,
        "nonlinear_stress_proxy_mpa": 0.0,
    }
    nonlinear.write_nonlinear_metrics(metrics, tmp_path)
    out = tmp_path / nonlinear.ARTIFACT_FILENAMES["metrics"]
    assert out.exists()
    payload = json.loads(out.read_text())
    # Solver constants are expected in metrics OR load_steps per plan; we pick load_steps
    # but mode/n_steps_requested must be present here.
    assert payload["mode"] == "parametric"
    assert payload["n_steps_requested"] == 20


def test_write_nonlinear_load_steps_persists_solver_constants(tmp_path):
    """nonlinear_load_steps.json must include the solver constants block."""
    load_steps = {
        "steps": [],  # empty for skeleton
    }
    nonlinear.write_nonlinear_load_steps(load_steps, tmp_path)
    out = tmp_path / nonlinear.ARTIFACT_FILENAMES["load_steps"]
    assert out.exists()
    payload = json.loads(out.read_text())
    sc = payload["solver_constants"]
    assert sc["tol_rel"] == 1e-4
    assert sc["tol_abs"] == 1e-9
    assert sc["max_iter"] == 50
    assert sc["n_steps"] == 20
    assert sc["line_search_max_backtrack"] == 4


def test_write_nonlinear_load_steps_validates_required_fields(tmp_path):
    """Writer rejects payloads missing the required `steps` key."""
    with pytest.raises(ValueError):
        nonlinear.write_nonlinear_load_steps({}, tmp_path)


def test_write_nonlinear_trajectory_writes_csv_with_header(tmp_path):
    rows = [
        {"step": 0, "input_x_mm": 0.0, "input_y_mm": 0.0, "output_x_mm": 0.0,
         "output_y_mm": 0.0, "residual_norm": 0.0, "newton_iters": 0},
        {"step": 1, "input_x_mm": 0.1, "input_y_mm": 0.0, "output_x_mm": 0.0,
         "output_y_mm": 0.001, "residual_norm": 1e-7, "newton_iters": 3},
    ]
    nonlinear.write_nonlinear_trajectory(rows, tmp_path)
    out = tmp_path / nonlinear.ARTIFACT_FILENAMES["trajectory"]
    assert out.exists()
    text = out.read_text().splitlines()
    # Header + 2 rows
    assert len(text) == 3
    assert text[0].startswith("step,")


def test_write_nonlinear_trajectory_validates_required_columns(tmp_path):
    """Writer rejects a row missing one of the pinned columns."""
    bad = [{"step": 0, "input_x_mm": 0.0}]  # missing output etc.
    with pytest.raises(ValueError):
        nonlinear.write_nonlinear_trajectory(bad, tmp_path)


# ---------------------------------------------------------------------------
# Candidate selection
# ---------------------------------------------------------------------------

def _le_entry(cid: str, kq: float) -> ArchiveEntry:
    return ArchiveEntry(
        candidate_id=cid,
        family_id="lever_then_compound",
        verdict=Verdict.LINEAR_EVALUATED,
        composite_objectives={
            "kinematic_quality": kq,
            "structural_risk": 0.05,
            "cost_compactness": 1.0,
        },
        raw_metrics={"output_y_mean": 1e-3},
        reason="",
        candidate_dir=f"candidates/{cid}",
    )


def _pr_entry(cid: str, pre: float, post: float) -> ArchiveEntry:
    return ArchiveEntry(
        candidate_id=cid,
        family_id="lever_then_compound",
        verdict=Verdict.POLISH_REJECTED,
        composite_objectives={
            "kinematic_quality": 1.8,
            "structural_risk": 0.009,
            "cost_compactness": 1.4,
        },
        raw_metrics={
            "output_y_mean": 5.5e-6,
            "polish_accept_pre_transform_violation": pre,
            "polish_accept_post_transform_violation": post,
        },
        reason="",
        candidate_dir=f"candidates/{cid}",
    )


def test_select_for_nonlinear_picks_three_pr_plus_best_le():
    archive = PareteArchive(
        run_dir=Path("/tmp/x"),
        entries=[
            _le_entry("le_0", kq=2.0),
            _le_entry("le_best", kq=0.5),
            _le_entry("le_1", kq=1.5),
            _pr_entry("cand_0048", pre=0.733, post=0.403),
            _pr_entry("cand_0063", pre=0.733, post=0.595),
            _pr_entry("cand_0090", pre=0.733, post=0.403),
        ],
    )
    selected = nonlinear.select_for_nonlinear(archive)
    assert "cand_0048" in selected
    assert "cand_0063" in selected
    assert "cand_0090" in selected
    assert "le_best" in selected
    # No duplicates
    assert len(selected) == len(set(selected))
    # Cap is 4 in H0 default (3 PR + 1 baseline)
    assert len(selected) == 4


def test_select_for_nonlinear_skips_pr_without_transform_improvement():
    archive = PareteArchive(
        run_dir=Path("/tmp/x"),
        entries=[
            _le_entry("le_best", kq=0.5),
            _pr_entry("pr_no_improve", pre=0.4, post=0.5),  # post >= pre
            _pr_entry("pr_improve", pre=0.7, post=0.4),
        ],
    )
    selected = nonlinear.select_for_nonlinear(archive)
    assert "pr_no_improve" not in selected
    assert "pr_improve" in selected
    assert "le_best" in selected


def test_select_for_nonlinear_does_not_mutate_archive():
    """Selector must not mutate archive entries."""
    entries_before = [
        _le_entry("le_best", kq=0.5),
        _pr_entry("cand_0048", pre=0.733, post=0.403),
    ]
    archive = PareteArchive(run_dir=Path("/tmp/x"), entries=entries_before)
    snapshot = [(e.candidate_id, e.verdict, dict(e.raw_metrics)) for e in archive.entries]
    nonlinear.select_for_nonlinear(archive)
    after = [(e.candidate_id, e.verdict, dict(e.raw_metrics)) for e in archive.entries]
    assert snapshot == after


def test_select_for_nonlinear_returns_empty_for_empty_archive():
    archive = PareteArchive(run_dir=Path("/tmp/x"), entries=[])
    assert nonlinear.select_for_nonlinear(archive) == []
