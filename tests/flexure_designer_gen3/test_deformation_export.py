"""Tests for the deformation_export module (interactive viewer artifact)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.deformation_export import (
    DEFORMATION_FILENAME,
    SCHEMA_VERSION,
    solve_and_write_deformation,
)

from tests.flexure_designer_gen3._fixtures import (
    _build_canonical_lever_candidate,
    _single_horizontal_cantilever,
)


def test_solve_and_write_deformation_smoke(tmp_path: Path) -> None:
    """End-to-end: solve a cantilever, write deformation.json, validate schema."""
    model, _A, _I = _single_horizontal_cantilever(n_segments=4)
    n_steps = 8

    out_path = solve_and_write_deformation(
        model,
        tmp_path,
        candidate_id="test_cantilever",
        input_dof=("tip", 1),
        output_dof=("tip", 1),
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        target_output_stroke_mm=0.5,
        n_steps=n_steps,
    )

    assert out_path is not None
    assert out_path.name == DEFORMATION_FILENAME
    assert out_path.exists()

    payload = json.loads(out_path.read_text())

    # ---- schema fields present ----
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["candidate_id"] == "test_cantilever"
    assert payload["input_node"] == "tip"
    assert payload["output_node"] == "tip"
    assert payload["fidelity"]["n_steps"] == n_steps
    assert payload["fidelity"]["mode"] == "parametric"
    assert "view" in payload
    for k in ("x_min", "x_max", "y_min", "y_max"):
        assert isinstance(payload["view"][k], float)
    assert payload["convergence"]["converged"] is True

    # ---- nodes ----
    assert len(payload["nodes"]) == len(model.nodes)
    names = [n["name"] for n in payload["nodes"]]
    assert "root" in names and "tip" in names
    tip_entry = next(n for n in payload["nodes"] if n["name"] == "tip")
    assert tip_entry["is_handle"] in ("actuator", "output")  # both DOFs map to tip

    # ---- elements ----
    assert len(payload["elements"]) == len(model.elements)
    for elem in payload["elements"]:
        assert elem["from"] in names
        assert elem["to"] in names

    # ---- frames ----
    assert len(payload["frames"]) == n_steps + 1
    for k, frame in enumerate(payload["frames"]):
        assert frame["step"] == k
        # node_disp aligned with nodes list
        assert len(frame["node_disp"]) == len(model.nodes)
        for disp in frame["node_disp"]:
            assert len(disp) == 3  # ux, uy, theta
        # per-element stress aligned with elements list
        assert len(frame["element_stress_mpa"]) == len(model.elements)
        for s in frame["element_stress_mpa"]:
            assert s >= 0.0

    # ---- initial frame is zero state ----
    first = payload["frames"][0]
    for disp in first["node_disp"]:
        assert disp == [0.0, 0.0, 0.0]
    for s in first["element_stress_mpa"]:
        assert s == pytest.approx(0.0)

    # ---- final frame shows tip displacement in -y direction ----
    # base_loads = (0, +Fy, 0) at tip; for transversely-loaded cantilever with
    # root pinned, scale_target is computed from the linear pre-pass and the
    # tip translates noticeably in y. We only assert the displacement is
    # nonzero on the loaded DOF.
    last = payload["frames"][-1]
    tip_idx = names.index("tip")
    tip_uy = last["node_disp"][tip_idx][1]
    assert abs(tip_uy) > 1e-6

    # ---- final stress is nonzero somewhere ----
    assert max(last["element_stress_mpa"]) > 0.0


def test_solve_and_write_deformation_silently_handles_solver_failure(
    tmp_path: Path,
) -> None:
    """If the solver explodes, the writer returns None rather than raising."""
    model, _A, _I = _single_horizontal_cantilever(n_segments=2)
    # Pass an invalid input_dof (node doesn't exist) — solve_linear_frame will raise.
    out = solve_and_write_deformation(
        model,
        tmp_path,
        candidate_id="bad",
        input_dof=("nonexistent_node", 0),
        output_dof=("nonexistent_node", 0),
        base_loads={"nonexistent_node": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        target_output_stroke_mm=0.1,
        n_steps=8,
    )
    assert out is None
    # deformation.json should NOT have been written
    assert not (tmp_path / DEFORMATION_FILENAME).exists()


def test_architecture_metadata_present_when_candidate_passed(tmp_path: Path) -> None:
    """When an ArchitectureCandidate is threaded in, bodies + architecture_flexures
    appear in the payload; when it is absent they are not present."""
    model, _A, _I = _single_horizontal_cantilever(n_segments=4)
    candidate = _build_canonical_lever_candidate()

    # --- With candidate ---
    out_with = solve_and_write_deformation(
        model,
        tmp_path / "with",
        candidate_id="test_with_candidate",
        input_dof=("tip", 1),
        output_dof=("tip", 1),
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        target_output_stroke_mm=0.5,
        n_steps=8,
        candidate=candidate,
    )
    assert out_with is not None
    payload_with = json.loads(out_with.read_text())

    assert "bodies" in payload_with, "bodies key should be present when candidate is passed"
    assert "architecture_flexures" in payload_with, (
        "architecture_flexures key should be present when candidate is passed"
    )
    # The canonical lever candidate has 3 bodies and 2 flexures
    assert len(payload_with["bodies"]) == len(candidate.bodies)
    assert len(payload_with["architecture_flexures"]) == len(candidate.flexures)

    # Each body entry has required keys
    for body_entry in payload_with["bodies"]:
        assert "name" in body_entry
        assert "role" in body_entry
        assert "region_hint" in body_entry
        assert "anchor_node" in body_entry

    # Each flexure entry has required keys
    for flex_entry in payload_with["architecture_flexures"]:
        assert "name" in flex_entry
        assert "family" in flex_entry
        assert "source" in flex_entry
        assert "target" in flex_entry
        assert "params" in flex_entry

    # --- Without candidate (old-run behaviour) ---
    out_without = solve_and_write_deformation(
        model,
        tmp_path / "without",
        candidate_id="test_without_candidate",
        input_dof=("tip", 1),
        output_dof=("tip", 1),
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        target_output_stroke_mm=0.5,
        n_steps=8,
    )
    assert out_without is not None
    payload_without = json.loads(out_without.read_text())
    assert "bodies" not in payload_without, (
        "bodies key must be absent when no candidate is passed (old-run compat)"
    )
    assert "architecture_flexures" not in payload_without, (
        "architecture_flexures key must be absent when no candidate is passed"
    )
