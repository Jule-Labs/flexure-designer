"""TDD: example composition registry — Parts A (registry + endpoints).

Tests:
1. test_every_example_passes_audit — key gate: badge == "audit-valid" and
   coupled_converged is True for cr-verified examples; precision_report.ok + gate
   checks for precision-verified examples.
2. test_example_roundtrips — composition_to_dict(get_example(id)) deserialises
   without exception and preserves module/anchor counts.
3. test_examples_endpoint — GET /api/builder/examples lists 4 examples.
4. test_example_detail_endpoint — GET /api/builder/examples/parallel_guide
   returns the expected modules/anchors; unknown id gives 404.
"""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger registration
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import (
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.examples import get_example, list_examples
from flexure_designer_gen3.builder.precision import precision_report


# ---------------------------------------------------------------------------
# 1. Audit / precision gate — the most important test.
# ---------------------------------------------------------------------------


def test_every_example_passes_audit() -> None:
    """Every example must pass its declared verification gate.

    - verification=='cr': badge == 'audit-valid' with coupled_converged=True
    - verification=='precision': precision_report.ok AND parasitic_frac < 0.01
      AND reduction_ratio in the example's expected band (per-example: a 100:1
      reducer vs a 1:1 nested guide)

    If an example does NOT pass, this test FAILS with the actual values so the
    caller can investigate without tuning.
    """
    listed = list_examples()
    assert listed, "list_examples() returned nothing"

    # Per-example expected reduction-ratio band. The precision examples are
    # different kinds (a 100:1 reducer vs a 1:1 nested compound guide), so the
    # ratio gate is per-example, not a global "100:1 reducer" assumption.
    precision_ratio_bands = {
        "precision_reducer": (50.0, 150.0),
        "compound_parallelogram": (0.5, 2.0),
    }

    for info in listed:
        example_id = info["id"]
        verification = info.get("verification", "cr")
        comp = get_example(example_id)

        if verification == "precision":
            # Linear-solver precision gate — CR audit is not appropriate here
            # (nm-scale stroke cannot converge the nonlinear CR solver).
            pr = precision_report(comp)
            assert pr.ok, (
                f"Example {example_id!r}: precision_report.ok is False. note={pr.note!r}"
            )
            assert pr.parasitic_frac < 0.01, (
                f"Example {example_id!r}: parasitic_frac={pr.parasitic_frac:.4f} >= 0.01 "
                f"(expected well under 1%)"
            )
            lo_r, hi_r = precision_ratio_bands.get(example_id, (50.0, 150.0))
            assert lo_r <= pr.reduction_ratio <= hi_r, (
                f"Example {example_id!r}: reduction_ratio={pr.reduction_ratio:.3f} "
                f"not in expected band [{lo_r}, {hi_r}]"
            )
        else:
            # Default CR (co-rotational nonlinear) audit gate.
            result = audit_composition(comp)

            # Report the actual badge so failures are easy to triage.
            assert result.badge == "audit-valid", (
                f"Example {example_id!r}: expected badge='audit-valid', got {result.badge!r}.\n"
                f"  coupled_converged: {result.coupled_converged}\n"
                f"  coupled_failure_reason: {result.coupled_failure_reason}\n"
                f"  composition_issues: {result.composition_issues}\n"
                f"  composition_warnings: {result.composition_warnings}"
            )
            assert result.coupled_converged is True, (
                f"Example {example_id!r}: badge='audit-valid' but coupled_converged is not True. "
                f"failure_reason: {result.coupled_failure_reason}"
            )


# ---------------------------------------------------------------------------
# 2. Round-trip serialisation.
# ---------------------------------------------------------------------------


def test_example_roundtrips() -> None:
    """composition_to_dict(get_example(id)) then composition_from_dict must
    return an equivalent composition (no exception; same module/anchor counts).
    """
    for info in list_examples():
        example_id = info["id"]
        comp = get_example(example_id)
        d = composition_to_dict(comp)
        comp2 = composition_from_dict(d)
        assert len(comp2.modules) == len(comp.modules), (
            f"{example_id}: module count changed after round-trip "
            f"({len(comp.modules)} → {len(comp2.modules)})"
        )
        assert len(comp2.anchors) == len(comp.anchors), (
            f"{example_id}: anchor count changed after round-trip "
            f"({len(comp.anchors)} → {len(comp2.anchors)})"
        )


# ---------------------------------------------------------------------------
# 3+4. HTTP endpoint tests (skipped if httpx/starlette not installed).
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    """Return a TestClient or skip if dependencies are unavailable."""
    try:
        from fastapi.testclient import TestClient
        from flexure_designer_gen3.server import app
        return TestClient(app)
    except ImportError:
        pytest.skip("fastapi.testclient not available")


def test_examples_endpoint(client) -> None:
    """GET /api/builder/examples returns 8 examples (incl. the compound parallelogram, the
    flexure pivot, the precision_xy multi-DOF stage, and the serpentine folded-beam spring)."""
    response = client.get("/api/builder/examples")
    assert response.status_code == 200, response.text
    data = response.json()
    assert "examples" in data, f"Missing 'examples' key: {data}"
    assert len(data["examples"]) == 8, (
        f"Expected 8 examples, got {len(data['examples'])}: {data['examples']}"
    )
    ids = {e["id"] for e in data["examples"]}
    assert "single_blade_cantilever" in ids
    assert "parallel_guide" in ids
    assert "lever_amplifier" in ids
    assert "flexure_pivot" in ids
    assert "precision_reducer" in ids
    assert "precision_xy" in ids
    assert "serpentine" in ids
    # Every example must expose its verification field.
    for ex in data["examples"]:
        assert "verification" in ex, (
            f"Example {ex['id']!r} missing 'verification' field in list_examples() output"
        )


def test_example_detail_endpoint(client) -> None:
    """GET /api/builder/examples/parallel_guide returns expected shape;
    unknown id → 404.
    """
    response = client.get("/api/builder/examples/parallel_guide")
    assert response.status_code == 200, response.text
    data = response.json()

    # Should look like a serialised Composition.
    assert "modules" in data, f"Missing 'modules' key: {list(data.keys())}"
    assert "anchors" in data, f"Missing 'anchors' key: {list(data.keys())}"

    # parallel_guide has 3 modules (left_blade, right_blade, moving_stage).
    assert len(data["modules"]) == 3, (
        f"Expected 3 modules, got {len(data['modules'])}"
    )
    # 4 anchors: baseA, baseB, drive, readout.
    assert len(data["anchors"]) == 4, (
        f"Expected 4 anchors, got {len(data['anchors'])}"
    )

    # Unknown id → 404.
    not_found = client.get("/api/builder/examples/no_such_example")
    assert not_found.status_code == 404


def test_catalog_ports_expose_display_name(client) -> None:
    """GET /api/builder/catalog must include a non-empty display_name on every port.

    Specifically asserts the known ports: fixed_guided_blade.fixed_end should have
    display_name='clamp to base' and rigid_island.port_n should have 'top edge'.
    """
    response = client.get("/api/builder/catalog")
    assert response.status_code == 200, response.text
    data = response.json()

    modules_by_id = {m["id"]: m for m in data.get("modules", [])}

    # fixed_guided_blade: check both known ports.
    blade = modules_by_id.get("fixed_guided_blade")
    assert blade is not None, "fixed_guided_blade missing from catalog"
    blade_ports = {p["id"]: p for p in blade.get("ports", [])}
    assert "fixed_end" in blade_ports, f"fixed_end port missing; ports: {list(blade_ports)}"
    assert blade_ports["fixed_end"]["display_name"], (
        "fixed_guided_blade.fixed_end has empty display_name"
    )
    assert blade_ports["fixed_end"]["display_name"] == "clamp to base", (
        f"unexpected display_name: {blade_ports['fixed_end']['display_name']!r}"
    )

    # rigid_island: check port_n.
    island = modules_by_id.get("rigid_island")
    assert island is not None, "rigid_island missing from catalog"
    island_ports = {p["id"]: p for p in island.get("ports", [])}
    assert "port_n" in island_ports, f"port_n missing; ports: {list(island_ports)}"
    assert island_ports["port_n"]["display_name"] == "top edge", (
        f"unexpected display_name: {island_ports['port_n']['display_name']!r}"
    )

    # Assert ALL ports across all modules have a non-empty display_name.
    failures = []
    for mod in data["modules"]:
        for p in mod.get("ports", []):
            if not p.get("display_name", "").strip():
                failures.append(f"{mod['id']}.{p['id']}")
    assert not failures, (
        "Ports missing display_name in /api/builder/catalog: " + ", ".join(failures)
    )
