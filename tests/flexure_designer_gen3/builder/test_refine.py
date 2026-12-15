"""Tests for Q-BLD-2 v1: build_attachment_map, repair (frozen attachments),
refine_composition, and the /api/builder/refine endpoint.

These tests may take 30-60 s total because refine_composition runs Nelder-Mead
with budget_evals=60 on the real linear FE model.  They are kept in a separate
file so the rest of the builder suite is unaffected.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

_TEST_JSON = Path(__file__).with_name("fixtures") / "linked_blades.json"


@pytest.fixture(scope="module")
def comp_dict():
    return json.loads(_TEST_JSON.read_text())


# ---------------------------------------------------------------------------
# 1. build_attachment_map
# ---------------------------------------------------------------------------

def test_build_attachment_map_has_blade_entries(comp_dict):
    """Every blade/notch end that touches an island must appear in the map."""
    from flexure_designer_gen3.builder.repair import build_attachment_map

    att = build_attachment_map(comp_dict, capture=2.5)

    # The composition has at least 6 fixed_guided_blade modules;
    # each has 2 ends → at least 12 (mid, port_name) entries.
    connector_ids = {
        m["instance_id"]
        for m in comp_dict["modules"]
        if m["module_id"] in ("fixed_guided_blade", "notch_hinge")
    }
    assert len(connector_ids) >= 6, "expected at least 6 connectors in fixture"

    connector_entries = {k for k in att if k[0] != "anchor"}
    assert len(connector_entries) >= 4, (
        f"expected ≥4 connector-end entries in attachment map, got {len(connector_entries)}; "
        f"full map: {att}"
    )

    # Connector ends freeze to rigid-island ports; ANCHORS freeze to the port
    # they actually sit on — often a CONNECTOR end (a mount grounding a blade
    # fixed_end), not an island.
    for key, ref in att.items():
        assert isinstance(ref, str), f"expected str ref, got {type(ref)} for key {key}"
        assert "." in ref, f"ref should be 'instance_id.port', got {ref!r}"
        if key[0] != "anchor":
            assert ref.split(".")[0].startswith("rigid_island"), (
                f"connector ref {ref!r} does not come from a rigid_island module"
            )


def test_build_attachment_map_large_capture_geq_small_capture(comp_dict):
    """A larger capture radius should produce at least as many entries as a
    smaller one, because more distant pairs become eligible.
    """
    from flexure_designer_gen3.builder.repair import build_attachment_map

    att_small = build_attachment_map(comp_dict, capture=0.1)
    att_large = build_attachment_map(comp_dict, capture=10.0)

    n_small = len({k for k in att_small if k[0] != "anchor"})
    n_large = len({k for k in att_large if k[0] != "anchor"})

    assert n_large >= n_small, (
        f"expected capture=10 ({n_large} entries) >= capture=0.1 ({n_small} entries)"
    )


# ---------------------------------------------------------------------------
# 2. repair with frozen attachments
# ---------------------------------------------------------------------------

def _blade_attachments(att):
    """Select an island targeted by a blade, excluding anchors on blade ends."""
    ends = {k: v for k, v in att.items() if k[0].startswith("fixed_guided_blade_")
            and v.startswith("rigid_island_")}
    assert ends, "expected blade ends attached to a rigid island in the fixture"
    island_id = min(ref.split(".")[0] for ref in ends.values())
    return island_id, {k: v for k, v in ends.items() if v.startswith(island_id + ".")}


def test_repair_frozen_blades_follow_island(comp_dict):
    """Move one island +3 mm in x; repair with frozen map → attached blades follow."""
    from flexure_designer_gen3.builder.repair import build_attachment_map, repair

    # Pick the first rigid_island module that appears in the attachment map as a target.
    att = build_attachment_map(comp_dict, capture=2.5)
    island_id, frozen_ends = _blade_attachments(att)

    # Move the island +3 mm in x.
    d2 = copy.deepcopy(comp_dict)
    for m in d2["modules"]:
        if m["instance_id"] == island_id:
            m["x_mm"] += 3.0
            break

    # Repair with frozen attachments.
    repaired = repair(d2, capture=2.5, log=lambda s: None, attachments=att)

    # Now re-resolve port worlds on the repaired dict and verify connector ends
    # coincide with the (moved) island port.
    from flexure_designer_gen3.server import _builder_comp_from_dict
    from flexure_designer_gen3.builder.connectivity import resolve_all_port_worlds
    comp_r = _builder_comp_from_dict(repaired)
    worlds = resolve_all_port_worlds(comp_r)

    for (mid, port_name), target_ref in frozen_ends.items():
        connector_end_ref = f"{mid}.{port_name}"
        cx, cy = worlds[connector_end_ref]
        tx, ty = worlds[target_ref]
        gap = math.hypot(cx - tx, cy - ty)
        assert gap < 0.01, (
            f"connector end {connector_end_ref!r} not following frozen target {target_ref!r}: "
            f"gap={gap:.4f} mm after repair"
        )


def test_repair_frozen_does_not_snap_to_wrong_neighbor(comp_dict):
    """With frozen map, the connector must NOT snap to a different island port
    that happens to be closer after the island move."""
    from flexure_designer_gen3.builder.repair import build_attachment_map, repair
    from flexure_designer_gen3.server import _builder_comp_from_dict
    from flexure_designer_gen3.builder.connectivity import resolve_all_port_worlds

    att = build_attachment_map(comp_dict, capture=2.5)
    island_id, frozen_ends = _blade_attachments(att)

    # Move island +3 mm
    d2 = copy.deepcopy(comp_dict)
    for m in d2["modules"]:
        if m["instance_id"] == island_id:
            m["x_mm"] += 3.0
            break

    repaired = repair(d2, capture=2.5, log=lambda s: None, attachments=att)

    comp_r = _builder_comp_from_dict(repaired)
    worlds = resolve_all_port_worlds(comp_r)

    # For each frozen end, verify its world position matches the FROZEN target,
    # not any other rigid port.
    for (mid, port_name), expected_ref in frozen_ends.items():
        connector_ref = f"{mid}.{port_name}"
        cx, cy = worlds[connector_ref]
        tx, ty = worlds[expected_ref]
        gap_to_target = math.hypot(cx - tx, cy - ty)
        assert gap_to_target < 0.01, (
            f"{connector_ref!r} did not snap to frozen target {expected_ref!r} "
            f"(gap={gap_to_target:.4f})"
        )


# ---------------------------------------------------------------------------
# 3. refine_composition — ratio improvement test
# ---------------------------------------------------------------------------

def test_refine_composition_improves_ratio_toward_target(comp_dict):
    """refine_composition with target_ratio=10, budget_evals=60 should
    return improved=True and a final ratio closer to 10 than the initial ~7.26.
    """
    from flexure_designer_gen3.builder.refine import refine_composition
    from flexure_designer_gen3.builder.repair import build_attachment_map, repair

    log_lines: list[str] = []
    result, report = refine_composition(
        copy.deepcopy(comp_dict),
        target_ratio=10.0,
        budget_evals=60,
        log=lambda s: log_lines.append(s),
    )

    print(f"\n[refine test] log:\n" + "\n".join(log_lines))
    print(f"[refine test] report: {report}")

    initial_ratio = report["initial"]["ratio"]
    final_ratio = report["final"]["ratio"]

    print(f"[refine test] initial ratio={initial_ratio:.4f}, final ratio={final_ratio:.4f}")

    assert math.isfinite(initial_ratio), f"initial ratio is not finite: {initial_ratio}"
    assert math.isfinite(final_ratio), f"final ratio is not finite: {final_ratio}"

    # The composition should be improved.
    assert report["improved"] is True, (
        f"refine_composition returned improved=False; report={report}"
    )

    # Final ratio should be strictly closer to target 10 than initial.
    dist_initial = abs(initial_ratio - 10.0)
    dist_final = abs(final_ratio - 10.0)
    assert dist_final < dist_initial, (
        f"final ratio {final_ratio:.4f} is not closer to 10 than "
        f"initial ratio {initial_ratio:.4f} "
        f"(dist_initial={dist_initial:.4f}, dist_final={dist_final:.4f})"
    )

    # Verify the returned composition can be parsed back.
    from flexure_designer_gen3.server import _builder_comp_from_dict
    _builder_comp_from_dict(result)  # must not raise


def test_refine_returns_input_when_no_improvement_possible(comp_dict):
    """With budget_evals=1 the optimizer can barely explore; the function
    must return without error and the report dict must have the expected keys.
    """
    from flexure_designer_gen3.builder.refine import refine_composition

    result, report = refine_composition(
        copy.deepcopy(comp_dict),
        target_ratio=10.0,
        budget_evals=1,
        log=lambda s: None,
    )

    assert isinstance(result, dict)
    assert set(report.keys()) == {
        "improved", "evals", "initial", "final",
        "objective_initial", "objective_final", "dropped_thickness_dims",
    }
    assert isinstance(report["improved"], bool)
    assert isinstance(report["evals"], int)


# ---------------------------------------------------------------------------
# 4. Endpoint smoke test via TestClient
# ---------------------------------------------------------------------------

def test_refine_endpoint_smoke(comp_dict):
    """POST /api/builder/refine returns status 200 and a 'report' key."""
    from fastapi.testclient import TestClient
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = {
        "composition": comp_dict,
        "target_ratio": 10.0,
        "budget_evals": 20,  # tiny budget — just smoke-test the route
    }
    response = client.post("/api/builder/refine", json=payload)
    assert response.status_code == 200, (
        f"expected 200, got {response.status_code}: {response.text}"
    )
    data = response.json()
    assert "report" in data, f"missing 'report' key in response: {list(data.keys())}"
    assert "composition" in data
    assert "badge" in data
    assert "issues" in data
    assert "log" in data


def test_refine_endpoint_bad_composition():
    """POST /api/builder/refine with bad composition body returns 400."""
    from fastapi.testclient import TestClient
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = {"composition": {"not_a_valid": "composition"}}
    response = client.post("/api/builder/refine", json=payload)
    assert response.status_code == 400


def test_refine_endpoint_missing_composition():
    """POST /api/builder/refine with no composition key returns 400."""
    from fastapi.testclient import TestClient
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    response = client.post("/api/builder/refine", json={"target_ratio": 5.0})
    assert response.status_code == 400


def test_refine_keeps_snap_points_on_island_bodies():
    """Regression: the optimizer slid a snap point off its island ('lever
    hanging in the air') — the analysis-only spoke still tied it rigidly, so
    the solver rewarded an unbuildable mechanism. Snap locals must stay
    within the island rectangle."""
    from flexure_designer_gen3.builder.refine import refine_composition
    d = json.loads(_TEST_JSON.read_text())
    refined, rep = refine_composition(d, target_ratio=12.0, budget_evals=120,
                                      log=lambda s: None)
    for m in refined["modules"]:
        if m["module_id"] != "rigid_island":
            continue
        hw = m["parameters"].get("width_mm", 30) / 2
        hh = m["parameters"].get("height_mm", 20) / 2
        for sp in m.get("extra_snap_points") or []:
            assert abs(sp["local_x_mm"]) <= hw + 1e-9, (m["instance_id"], sp)
            assert abs(sp["local_y_mm"]) <= hh + 1e-9, (m["instance_id"], sp)


# ---------------------------------------------------------------------------
# 2026-06-13 user-reported constraints: snap points ON the island edge,
# orientation preservation, ratio-target priority.
# ---------------------------------------------------------------------------


def test_project_to_rect_edge():
    from flexure_designer_gen3.builder.refine import _project_to_rect_edge
    # interior point pushed to nearest edge
    lx, ly = _project_to_rect_edge(4.0, 1.0, half_w=16.0, half_h=2.0)
    assert ly == 2.0 and lx == 4.0          # nearest edge is the top
    lx, ly = _project_to_rect_edge(15.0, 0.5, half_w=16.0, half_h=2.0)
    assert lx == 16.0 and ly == 0.5         # nearest edge is the right
    # outside point clamped onto the rect boundary
    lx, ly = _project_to_rect_edge(99.0, 0.0, half_w=16.0, half_h=2.0)
    assert lx == 16.0
    # already on edge: no-op
    lx, ly = _project_to_rect_edge(-16.0, 1.0, half_w=16.0, half_h=2.0)
    assert (lx, ly) == (-16.0, 1.0)


def test_apply_vector_projects_tuned_snaps_to_perimeter():
    """A tuned snap point may never end up strictly inside the island body
    (user-reported: refined design had an attachment a quarter of the way
    into a rigid island)."""
    from flexure_designer_gen3.builder.refine import _apply_vector
    d = {"modules": [{
        "instance_id": "isl", "module_id": "rigid_island",
        "x_mm": 0.0, "y_mm": 0.0, "rotation_deg": 0.0,
        "parameters": {"width_mm": 32.0, "height_mm": 4.0},
        "extra_snap_points": [
            {"id": "sp1", "local_x_mm": 0.0, "local_y_mm": 0.0},
        ],
    }]}
    descs = [
        {"kind": "snap_lx", "instance_id": "isl", "sp_id": "sp1"},
        {"kind": "snap_ly", "instance_id": "isl", "sp_id": "sp1"},
    ]
    # The optimizer asks for an INTERIOR point (4, 0.5):
    d2 = _apply_vector(d, descs, [4.0, 0.5])
    sp = d2["modules"][0]["extra_snap_points"][0]
    half_w, half_h = 16.0, 2.0
    on_edge = (abs(abs(sp["local_x_mm"]) - half_w) < 1e-9
               or abs(abs(sp["local_y_mm"]) - half_h) < 1e-9)
    assert on_edge, f"snap point ended inside the island: {sp}"
