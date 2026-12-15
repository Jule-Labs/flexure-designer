"""Tests for POST /api/builder/manufacturability_overlay.

Verifies:
  - A gate-FAILING composition (two overlapping non-connected blades) returns
    HTTP 200, content-type image/svg+xml, body containing b"<svg".
  - A gate-PASSING composition (the parallel_guide builder example) returns 204.

Skipped if fastapi.testclient is unavailable (e.g. httpx not installed).
"""
import pytest

try:
    from fastapi.testclient import TestClient
    _TESTCLIENT_OK = True
except ImportError:
    _TESTCLIENT_OK = False

pytestmark = pytest.mark.skipif(
    not _TESTCLIENT_OK, reason="fastapi.testclient / httpx not installed"
)


def _overlapping_blades_dict():
    """Two collinear blades laid on top of each other, non-connected — the gate
    flags an overlap failure and produces an overlay SVG. Mirrors
    test_overlap_flags_non_attached_solid_overlap in test_manufacturability_gate.
    """
    from flexure_designer_gen3.builder.composition import (
        Composition,
        EnvelopeRect,
        ModuleInstance,
        composition_to_dict,
    )

    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0),
        anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0,
                           {**bp, "length_mm": 40.0}, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 10.0, 20.2, 0.0,
                           {**bp, "length_mm": 40.0}, label="b"),
        ),
        label="stack",
    )
    return composition_to_dict(comp)


def _parallel_guide_dict():
    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.builder.examples import get_example

    return composition_to_dict(get_example("parallel_guide"))


def test_overlay_failing_composition_returns_svg():
    import flexure_designer_gen3.builder  # noqa: F401  (module registration)
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/manufacturability_overlay",
                       json=_overlapping_blades_dict())
    assert resp.status_code == 200, f"got {resp.status_code}: {resp.text}"
    assert "image/svg+xml" in resp.headers["content-type"]
    assert b"<svg" in resp.content


def test_overlay_passing_composition_returns_204():
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/manufacturability_overlay",
                       json=_parallel_guide_dict())
    assert resp.status_code == 204, f"got {resp.status_code}: {resp.text}"


def test_overlay_bad_payload_returns_400():
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/manufacturability_overlay",
                       json={"modules": "garbage"})
    assert resp.status_code == 400
