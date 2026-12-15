"""Tests for the Gen 3 archive browser API endpoints.

These are fast tests (no FEA, no GA) — they just exercise the HTTP layer
and JSON shapes. They require at least one archive to exist under
runs_gen3/wli_v0/ for the detail/candidate tests to pass; they skip
gracefully if no archives are present.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer.server import app

client = TestClient(app)

_REPO_ROOT = Path(__file__).parent.parent
_GEN3_BASE = _REPO_ROOT / "runs_gen3" / "wli_v0"


def _ts_archives() -> list[str]:
    """Return sorted timestamp archives, newest first."""
    if not _GEN3_BASE.exists():
        return []
    return sorted(
        [p.name for p in _GEN3_BASE.iterdir() if p.is_dir() and p.name[0].isdigit()],
        reverse=True,
    )


def _archives_with_rerank() -> list[str]:
    return [ts for ts in _ts_archives() if (_GEN3_BASE / ts / "finite_stroke_rerank.json").exists()]


# ---------------------------------------------------------------------------
# /api/gen3/archives
# ---------------------------------------------------------------------------

def test_list_archives_200():
    resp = client.get("/api/gen3/archives")
    assert resp.status_code == 200
    data = resp.json()
    assert "archives" in data
    assert "count" in data
    assert data["count"] == len(data["archives"])


def test_list_archives_cards_shape():
    resp = client.get("/api/gen3/archives")
    data = resp.json()
    for card in data["archives"]:
        assert "timestamp" in card
        # Optional fields should be present (may be null)
        assert "seed" in card
        assert "track_a" in card
        assert "has_finite_stroke_rerank" in card


# ---------------------------------------------------------------------------
# /api/gen3/archives/<ts>
# ---------------------------------------------------------------------------

def test_archive_detail_404():
    resp = client.get("/api/gen3/archives/19990101T000000Z")
    assert resp.status_code == 404


@pytest.mark.skipif(not _archives_with_rerank(), reason="No archives with finite_stroke_rerank.json")
def test_archive_detail_200():
    ts = _archives_with_rerank()[0]
    resp = client.get(f"/api/gen3/archives/{ts}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["timestamp"] == ts
    assert "config" in data
    assert "ranked" in data
    assert isinstance(data["ranked"], list)


@pytest.mark.skipif(not _archives_with_rerank(), reason="No archives with finite_stroke_rerank.json")
def test_archive_detail_ranked_entry_shape():
    ts = _archives_with_rerank()[0]
    resp = client.get(f"/api/gen3/archives/{ts}")
    data = resp.json()
    if data["ranked"]:
        entry = data["ranked"][0]
        assert "candidate_id" in entry
        assert "closeness_to_target" in entry
        assert "finite_transform_signed_ratio" in entry
        assert "track_b_diagnostic_dirs" in entry


# ---------------------------------------------------------------------------
# /api/gen3/archives/<ts>/candidates/<id>
# ---------------------------------------------------------------------------

def test_candidate_detail_404():
    tss = _ts_archives()
    if not tss:
        pytest.skip("No archives present")
    ts = tss[0]
    resp = client.get(f"/api/gen3/archives/{ts}/candidates/nonexistent_cand_9999")
    assert resp.status_code == 404


@pytest.mark.skipif(not _archives_with_rerank(), reason="No archives with finite_stroke_rerank.json")
def test_candidate_detail_200():
    ts = _archives_with_rerank()[0]
    # Get first ranked candidate_id
    detail = client.get(f"/api/gen3/archives/{ts}").json()
    if not detail["ranked"]:
        pytest.skip("No ranked entries in archive")
    cid = detail["ranked"][0]["candidate_id"]
    resp = client.get(f"/api/gen3/archives/{ts}/candidates/{cid}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["candidate_id"] == cid
    assert data["timestamp"] == ts
    assert "track_b_diagnostics" in data
    assert isinstance(data["track_b_diagnostics"], list)


# ---------------------------------------------------------------------------
# /api/gen3/track_b_diagnostics
# ---------------------------------------------------------------------------

def test_track_b_list_200():
    resp = client.get("/api/gen3/track_b_diagnostics")
    assert resp.status_code == 200
    data = resp.json()
    assert "diagnostics" in data
    assert "count" in data


def test_track_b_detail_404():
    resp = client.get("/api/gen3/track_b_diagnostics/99999999T999999Z")
    assert resp.status_code == 404


def test_track_b_detail_200_if_present():
    resp = client.get("/api/gen3/track_b_diagnostics")
    data = resp.json()
    if not data["diagnostics"]:
        pytest.skip("No Track B diagnostic runs present")
    name = data["diagnostics"][0]["name"]
    # Strip "track_b_diagnostic_" prefix for the ts_suffix endpoint
    suffix = name.replace("track_b_diagnostic_", "")
    resp2 = client.get(f"/api/gen3/track_b_diagnostics/{suffix}")
    assert resp2.status_code == 200
    d2 = resp2.json()
    assert "summary" in d2
    assert "candidates" in d2


# ---------------------------------------------------------------------------
# HTML pages
# ---------------------------------------------------------------------------

def test_gen3_index_200():
    resp = client.get("/gen3/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "gen3" in resp.text.lower() or "archive" in resp.text.lower()


def test_gen3_about_200():
    resp = client.get("/gen3/about")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    # Should contain some doc content
    assert "flexure" in resp.text.lower() or "gen 3" in resp.text.lower() or "Gen 3" in resp.text


# ---------------------------------------------------------------------------
# Track B leaderboard fields in archive detail (Day 44 reviewer F1)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _archives_with_rerank(), reason="No archives with finite_stroke_rerank.json")
def test_archive_detail_track_b_leaderboard_fields_present():
    """archive_detail endpoint must always include track_b_summary, ranked_track_b_stress,
    ranked_track_b_near_target_subyield, and track_b_active fields in the response."""
    ts = _archives_with_rerank()[0]
    resp = client.get(f"/api/gen3/archives/{ts}")
    assert resp.status_code == 200
    data = resp.json()
    assert "track_b_summary" in data, "archive detail must include track_b_summary"
    assert "ranked_track_b_stress" in data, "archive detail must include ranked_track_b_stress"
    assert "ranked_track_b_near_target_subyield" in data, (
        "archive detail must include ranked_track_b_near_target_subyield"
    )
    assert "track_b_active" in data, "archive detail must include track_b_active field"
    # Fields are lists (possibly empty for pre-Q46-α archives).
    assert isinstance(data["ranked_track_b_stress"], list)
    assert isinstance(data["ranked_track_b_near_target_subyield"], list)
    # track_b_summary is a dict (possibly empty for pre-Q46-α archives).
    assert isinstance(data["track_b_summary"], dict)


def test_archive_detail_track_b_inactive_for_unknown_archive():
    """Non-existent archive returns 404; an existing archive without Track B data
    must return track_b_active=False and empty leaderboard lists gracefully."""
    # 404 for non-existent
    resp = client.get("/api/gen3/archives/19990101T000000Z")
    assert resp.status_code == 404

    # For any archive that exists, the new fields must be present (even if empty).
    tss = _archives_with_rerank()
    if not tss:
        pytest.skip("No archives with rerank data present")
    ts = tss[0]
    resp = client.get(f"/api/gen3/archives/{ts}")
    assert resp.status_code == 200
    data = resp.json()
    # When track_b_active is False, the leaderboard lists must be empty.
    if not data.get("track_b_active"):
        assert data["ranked_track_b_stress"] == [], (
            "track_b_active=False must have empty ranked_track_b_stress"
        )
        assert data["ranked_track_b_near_target_subyield"] == [], (
            "track_b_active=False must have empty ranked_track_b_near_target_subyield"
        )
