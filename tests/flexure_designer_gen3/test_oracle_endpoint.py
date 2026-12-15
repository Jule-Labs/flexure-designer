"""Tests for POST /api/specs/{hash}/family_applicability (Day 96 Step 2).

All tests use FastAPI's TestClient.  The oracle module is pure Python (<1ms)
so no mocking is required or applied.

Coverage:
  a. 200 + schema_version=1 + lever_then_lever in applicable for WLI v0 spec.
  b. 404 on missing hash.
  c. 422 with actionable_hint on corrupt spec file.
  d. 200 + applicable=[] + oracle_warning for ratio=500 unclassifiable spec.
  e. schema_version pin: response always includes schema_version=1.
  f. include_reasoning=false strips reason from applicable entries.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# WLI v0 spec dict (from spec_to_json round-trip) used as a direct spec POST
# ---------------------------------------------------------------------------

def _wli_v0_spec_dict() -> dict:
    """Return a fully-valid WLI v0 spec dict (spec_to_json round-trip)."""
    from flexure_designer_gen3.spec import spec_to_json
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    return json.loads(spec_to_json(wli_v0_spec()))


def _ratio500_spec_dict() -> dict:
    """Return a spec dict with ratio=500 (unclassifiable by any family)."""
    base = _wli_v0_spec_dict()
    # Override the ratio in motion_transforms.
    for mt in base["motion_transforms"]:
        mt["ratio_input_to_output"] = 500.0
    return base


# ---------------------------------------------------------------------------
# Fixture: isolated TestClient with a tmp specs dir
# ---------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """TestClient patched so _SPECS_DIR points at a fresh tmp dir."""
    import flexure_designer_gen3.server as srv
    specs_dir = tmp_path / ".specs"
    specs_dir.mkdir(parents=True)
    monkeypatch.setattr(srv, "_SPECS_DIR", specs_dir)
    monkeypatch.setattr(srv, "_GEN3_BASE", tmp_path)
    from fastapi.testclient import TestClient as TC
    return TC(srv.app)


def _synthesize_and_get_hash(client: TestClient, spec_dict: dict) -> str:
    """POST /api/specs/synthesize with a direct spec dict and return the hash."""
    resp = client.post(
        "/api/specs/synthesize",
        json={"spec": spec_dict},
    )
    assert resp.status_code == 200, f"Synthesize failed: {resp.text}"
    return resp.json()["hash"]


# ---------------------------------------------------------------------------
# (a) 200 for valid WLI v0 spec + schema_version=1 + lever_then_lever applicable
# ---------------------------------------------------------------------------

def test_family_applicability_200_for_valid_wli_spec(client: TestClient) -> None:
    """POST a WLI v0 spec, then probe family_applicability.

    Asserts:
    - HTTP 200
    - schema_version=1 present
    - lever_then_lever in applicable
    - at least one entry has has_production_seed=True
    """
    spec_dict = _wli_v0_spec_dict()
    h = _synthesize_and_get_hash(client, spec_dict)

    resp = client.post(f"/api/specs/{h}/family_applicability")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    assert data.get("schema_version") == 1, (
        f"schema_version=1 must be present in response; got {data.get('schema_version')}"
    )
    applicable_families = {e["family"] for e in data.get("applicable", [])}
    assert "lever_then_lever" in applicable_families, (
        f"lever_then_lever must be in applicable for WLI v0 spec; got {applicable_families}"
    )
    # At least one production seed must be flagged.
    seeded = [e for e in data["applicable"] if e.get("has_production_seed")]
    assert seeded, "Expected at least one entry with has_production_seed=True for WLI 100:1"


# ---------------------------------------------------------------------------
# (b) 404 on missing hash
# ---------------------------------------------------------------------------

def test_family_applicability_404_on_missing_hash(client: TestClient) -> None:
    """POST to a non-existent hash must return 404."""
    resp = client.post("/api/specs/nonexistenthash/family_applicability")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"


# ---------------------------------------------------------------------------
# (c) 422 with actionable_hint on corrupt spec file
# ---------------------------------------------------------------------------

def test_family_applicability_422_on_corrupt_spec(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A corrupt spec file that passes JSON parse but fails FlexureProblemSpec
    reconstruction must return 422 with actionable_hint.
    """
    import flexure_designer_gen3.server as srv

    # Write a malformed JSON (valid JSON but missing required fields for FlexureProblemSpec).
    corrupt_hash = "abcdefabcdef"
    specs_dir: Path = srv._SPECS_DIR
    corrupt_spec = {"this_is": "not_a_valid_spec", "ratio": "garbage"}
    (specs_dir / f"{corrupt_hash}.json").write_text(
        json.dumps(corrupt_spec), encoding="utf-8"
    )
    # Register in index.json.
    index_path = specs_dir / "index.json"
    existing = {}
    if index_path.exists():
        try:
            existing = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    existing[corrupt_hash] = {"label": "corrupt_spec", "created_at": "2026-01-01T00:00:00Z"}
    index_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    resp = client.post(f"/api/specs/{corrupt_hash}/family_applicability")
    assert resp.status_code == 422, f"Expected 422, got {resp.status_code}: {resp.text}"

    # The detail body should be a JSON string containing actionable_hint.
    body = resp.json()
    # FastAPI wraps HTTPException detail in {"detail": ...}; our detail is itself a JSON string.
    raw_detail = body.get("detail", "")
    if isinstance(raw_detail, str):
        try:
            inner = json.loads(raw_detail)
        except json.JSONDecodeError:
            inner = {}
    else:
        inner = raw_detail
    assert "actionable_hint" in inner, (
        f"422 response must contain actionable_hint; got detail: {raw_detail!r}"
    )


# ---------------------------------------------------------------------------
# (d) 200 with applicable=[] + oracle_warning for ratio=500 (unclassifiable)
# ---------------------------------------------------------------------------

def test_family_applicability_unclassifiable_returns_200_with_warning(
    client: TestClient,
) -> None:
    """A spec with ratio=500 is valid but matches no family.

    Must return HTTP 200 (not 422) with:
    - applicable=[]
    - oracle_warning present
    """
    spec_dict = _ratio500_spec_dict()
    h = _synthesize_and_get_hash(client, spec_dict)

    resp = client.post(f"/api/specs/{h}/family_applicability")
    assert resp.status_code == 200, (
        f"Unclassifiable spec must return 200 (soft warning), not {resp.status_code}"
    )

    data = resp.json()
    assert data.get("applicable") == [], (
        f"Expected applicable=[] for ratio=500; got {data.get('applicable')}"
    )
    assert "oracle_warning" in data, (
        "oracle_warning field must be present when no family matches"
    )
    assert data["oracle_warning"], "oracle_warning must be non-empty"


# ---------------------------------------------------------------------------
# (e) schema_version pin — always 1 in response
# ---------------------------------------------------------------------------

def test_family_applicability_schema_version_pin(client: TestClient) -> None:
    """Every family_applicability response must carry schema_version=1.

    This pins the contract introduced in Day 96 Step 2; a future server change
    that bumps schema_version without updating this test will be caught here.
    """
    spec_dict = _wli_v0_spec_dict()
    h = _synthesize_and_get_hash(client, spec_dict)

    resp = client.post(f"/api/specs/{h}/family_applicability")
    assert resp.status_code == 200
    data = resp.json()
    assert "schema_version" in data, "schema_version must be present in response"
    assert data["schema_version"] == 1, (
        f"schema_version must be 1; got {data['schema_version']}"
    )


# ---------------------------------------------------------------------------
# (f) include_reasoning=false strips reason field from applicable entries
# ---------------------------------------------------------------------------

def test_family_applicability_include_reasoning_false_strips_reason(
    client: TestClient,
) -> None:
    """With include_reasoning=false, applicable entries must not have a 'reason' key."""
    spec_dict = _wli_v0_spec_dict()
    h = _synthesize_and_get_hash(client, spec_dict)

    resp = client.post(
        f"/api/specs/{h}/family_applicability",
        json={"include_reasoning": False},
    )
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    for entry in data.get("applicable", []):
        assert "reason" not in entry, (
            f"'reason' field must be absent when include_reasoning=False; "
            f"got entry: {entry}"
        )
    for entry in data.get("out_of_scope", []):
        assert "reason" not in entry, (
            f"'reason' field in out_of_scope must be absent when include_reasoning=False; "
            f"got entry: {entry}"
        )
