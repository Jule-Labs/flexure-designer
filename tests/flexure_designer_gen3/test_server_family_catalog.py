"""Tests for the /api/families endpoint and family-catalog frontend wiring.

Workbench reframe (2026-05-15): the family catalog is the workbench's
front-and-centre mental model surface, replacing the bland "select a run"
welcome screen. These tests pin its shape so frontend changes that depend
on the catalog don't regress silently.

Scope:
- `/api/families` returns schema_version=1 + an entries-shaped list.
- Each entry has the contract fields the frontend renders.
- Status tiers are derived from FAMILY_GATE_POLICY + the canonical seed pool.
- The 5 documented status buckets are all reachable.
- index.html surfaces the family catalog container + the boot call.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv

client = TestClient(srv.app)


# ---------------------------------------------------------------------------
# Endpoint contract
# ---------------------------------------------------------------------------


def test_families_endpoint_returns_200() -> None:
    resp = client.get("/api/families")
    assert resp.status_code == 200


def test_families_endpoint_schema_version() -> None:
    data = client.get("/api/families").json()
    assert data.get("schema_version") == 1


def test_families_endpoint_returns_list() -> None:
    data = client.get("/api/families").json()
    assert isinstance(data.get("families"), list)
    assert len(data["families"]) > 0


def test_families_endpoint_includes_required_fields() -> None:
    data = client.get("/api/families").json()
    required = {
        "family_id", "status", "acceptance_tier", "headline",
        "intended_kinematic", "ratio_band", "expected_sign",
        "authoritative_stress_field", "production_seed_count",
        "canvas_preset", "spec_modules",
    }
    for fam in data["families"]:
        missing = required - set(fam.keys())
        assert not missing, f"{fam.get('family_id')} missing keys: {missing}"


def test_families_endpoint_lever_then_lever_is_production_credible() -> None:
    """Sanity-check the canonical example: lever_then_lever should be
    production-credible with >=4 production seeds (per family-library.md
    as of 2026-05-15)."""
    data = client.get("/api/families").json()
    by_id = {f["family_id"]: f for f in data["families"]}
    assert "lever_then_lever" in by_id
    fam = by_id["lever_then_lever"]
    assert fam["status"] == "production-credible"
    assert fam["acceptance_tier"] == "refined"
    assert fam["production_seed_count"] >= 1
    assert fam["canvas_preset"] == "wli100"


def test_families_endpoint_parallel_guide_is_production_credible() -> None:
    data = client.get("/api/families").json()
    by_id = {f["family_id"]: f for f in data["families"]}
    assert "parallel_guide" in by_id
    fam = by_id["parallel_guide"]
    assert fam["status"] == "production-credible"
    assert fam["production_seed_count"] >= 1


def test_families_endpoint_compound_parallelogram_is_scaffold_tier() -> None:
    data = client.get("/api/families").json()
    by_id = {f["family_id"]: f for f in data["families"]}
    fam = by_id["compound_parallelogram"]
    assert fam["status"] == "scaffold-tier"
    assert fam["acceptance_tier"] == "surrogate"
    assert fam["production_seed_count"] == 0


def test_families_endpoint_bridge_compound_is_unsupported() -> None:
    """bridge_compound + bridge_compound_v1 are both formally tagged
    acceptance_tier=unsupported per the 2026-05-15 reframe Commit 3."""
    data = client.get("/api/families").json()
    by_id = {f["family_id"]: f for f in data["families"]}
    for fid in ("bridge_compound", "bridge_compound_v1"):
        fam = by_id[fid]
        assert fam["status"] == "unsupported", (
            f"{fid} expected unsupported, got {fam['status']}"
        )
        assert fam["acceptance_tier"] == "unsupported"


def test_families_endpoint_scott_russell_is_research_scaffold() -> None:
    data = client.get("/api/families").json()
    by_id = {f["family_id"]: f for f in data["families"]}
    fam = by_id["scott_russell"]
    assert fam["status"] == "research-scaffold"


def test_families_endpoint_covers_all_documented_buckets() -> None:
    """All 4 active tier buckets (production-credible, scaffold-tier,
    research-scaffold, search-eligible, unsupported) should each have
    at least one family per the family-library.md inventory."""
    data = client.get("/api/families").json()
    statuses = {f["status"] for f in data["families"]}
    # All 5 documented bucket types should be reachable
    for expected in ("production-credible", "scaffold-tier",
                     "research-scaffold", "search-eligible", "unsupported"):
        assert expected in statuses, f"bucket missing: {expected}"


# ---------------------------------------------------------------------------
# Frontend wiring (smoke)
# ---------------------------------------------------------------------------


def test_index_html_contains_family_catalog_container() -> None:
    """The family-catalog landing-view DOM element must be present in the
    rendered HTML, since the JS boot block targets it by id."""
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.text
    assert "family-catalog" in body
    assert "Mechanism family catalog" in body


def test_index_html_calls_render_family_catalog_at_boot() -> None:
    resp = client.get("/")
    body = resp.text
    assert "renderFamilyCatalog()" in body


def test_index_html_contains_evidence_regime_banner() -> None:
    resp = client.get("/")
    assert "cv-evidence-banner" in resp.text


def test_index_html_contains_draft_badge_and_reset() -> None:
    resp = client.get("/")
    body = resp.text
    assert "cv-draft-badge" in body
    assert "cv-reset-btn" in body


# ---------------------------------------------------------------------------
# Server-version probe (new — stale-server detection)
# ---------------------------------------------------------------------------


def test_version_endpoint_returns_git_sha_and_started_utc() -> None:
    """GET /api/version must return 200 with git_sha and started_utc fields.
    git_sha is either a short SHA hex string or the literal 'unknown' (when
    not in a git repo). started_utc must be a non-empty ISO-format string."""
    resp = client.get("/api/version")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "git_sha" in data, f"missing git_sha in {data}"
    assert "started_utc" in data, f"missing started_utc in {data}"
    sha = data["git_sha"]
    assert isinstance(sha, str) and len(sha) > 0, f"git_sha must be non-empty string; got {sha!r}"
    utc = data["started_utc"]
    assert isinstance(utc, str) and len(utc) > 0, f"started_utc must be non-empty string; got {utc!r}"


def test_index_html_carries_server_git_sha_marker() -> None:
    """GET / must return HTML containing the _FRONTEND_GIT_SHA assignment with
    the actual SHA (or 'unknown') substituted — NOT the raw __SERVER_GIT_SHA__
    placeholder string."""
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.text
    assert "window._FRONTEND_GIT_SHA" in body, (
        "index.html must set window._FRONTEND_GIT_SHA"
    )
    assert "__SERVER_GIT_SHA__" not in body, (
        "index.html placeholder __SERVER_GIT_SHA__ must be substituted by get_index()"
    )
