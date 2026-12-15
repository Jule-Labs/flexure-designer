"""Tests for Day 96 oracle frontend integration (chip card in index.html).

Two fast smoke tests that fetch the served index.html and assert the
Day 96 family-applicability card markup and JS endpoint call are present.

These tests do NOT exercise the oracle logic itself (covered by test_oracle.py
and test_oracle_endpoint.py) — they only confirm the frontend ships the
expected HTML/JS surface so a developer can't accidentally delete the card.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """TestClient pointed at a minimal tmp tree."""
    import flexure_designer_gen3.server as srv
    monkeypatch.setattr(srv, "_GEN3_BASE", tmp_path / "runs_gen3")
    monkeypatch.setattr(srv, "_SPECS_DIR", tmp_path / ".specs")
    from fastapi.testclient import TestClient as TC
    return TC(srv.app)


# ---------------------------------------------------------------------------
# (g) index.html contains "Family applicability" card
# ---------------------------------------------------------------------------

def test_index_html_contains_family_applicability_card(client: TestClient) -> None:
    """GET / must return HTML that includes the 'Family applicability' heading."""
    resp = client.get("/")
    assert resp.status_code == 200, f"Expected 200 from GET /; got {resp.status_code}"
    html = resp.text
    assert "Family applicability" in html or "family-applicability" in html, (
        "index.html must contain the 'Family applicability' card "
        "(text 'Family applicability' or id 'family-applicability')"
    )


# ---------------------------------------------------------------------------
# (h) index.html JS contains family_applicability fetch call
# ---------------------------------------------------------------------------

def test_index_html_calls_family_applicability_endpoint(client: TestClient) -> None:
    """GET / must return JS that calls the family_applicability endpoint."""
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    # The JS must contain a reference to the endpoint path pattern.
    assert "family_applicability" in html, (
        "index.html JS must contain a call to the family_applicability endpoint "
        "(expected the string 'family_applicability' to appear in the JS)"
    )
