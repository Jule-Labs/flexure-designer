"""Size limits on compositions, searches and request bodies (issue #96).

Each limit is tested at the cap (accepted) and one past it (refused with a
message that names the count, the limit and the environment variable).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import server as srv
from flexure_designer_gen3 import size_limits
from flexure_designer_gen3.builder.composition import composition_from_dict

LIMITS = size_limits.SizeLimits()


def _module(i: int, snap_points: int = 0) -> dict:
    return {
        "instance_id": f"m{i}",
        "module_id": "blade",
        "x_mm": 0.0,
        "y_mm": 0.0,
        "extra_snap_points": [
            {"id": f"s{j}", "local_x_mm": 0.0, "local_y_mm": 0.0} for j in range(snap_points)
        ],
    }


def _anchor(i: int, bolt_holes: int = 0) -> dict:
    return {
        "id": f"a{i}",
        "role": "mount",
        "x_mm": 0.0,
        "y_mm": 0.0,
        "bolt_holes": [{"id": f"h{j}", "x_mm": 0.0, "y_mm": 0.0} for j in range(bolt_holes)],
    }


def _composition(**counts: int) -> dict:
    modules = counts.get("modules", 1)
    return {
        "envelope": {"width_mm": 100.0, "height_mm": 100.0},
        "modules": [_module(i, counts.get("snap_points", 0) if i == 0 else 0)
                    for i in range(modules)],
        "anchors": [_anchor(i, counts.get("bolt_holes", 0) if i == 0 else 0)
                    for i in range(counts.get("anchors", 1))],
        "connections": [{"from_endpoint": "m0.a", "to_endpoint": "a0"}
                        for _ in range(counts.get("connections", 0))],
        "groups": [{"id": f"g{i}", "instance_ids": [f"m{i % modules}"]}
                   for i in range(counts.get("groups", 0))],
        "mounting_holes": [{"id": f"h{i}", "x_mm": 0.0, "y_mm": 0.0}
                           for i in range(counts.get("mounting_holes", 0))],
    }


CASES = [
    ("modules", LIMITS.max_modules, "FLEXURE_MAX_MODULES"),
    ("anchors", LIMITS.max_anchors, "FLEXURE_MAX_ANCHORS"),
    ("connections", LIMITS.max_connections, "FLEXURE_MAX_CONNECTIONS"),
    ("groups", LIMITS.max_groups, "FLEXURE_MAX_GROUPS"),
    ("mounting_holes", LIMITS.max_mounting_holes, "FLEXURE_MAX_MOUNTING_HOLES"),
    ("snap_points", LIMITS.max_snap_points, "FLEXURE_MAX_SNAP_POINTS"),
    ("bolt_holes", LIMITS.max_bolt_holes, "FLEXURE_MAX_BOLT_HOLES"),
]


def test_documented_defaults():
    assert LIMITS.max_modules == 300
    assert LIMITS.max_anchors == 50
    assert LIMITS.max_connections == 200
    assert LIMITS.max_groups == 100
    assert LIMITS.max_mounting_holes == 100
    assert LIMITS.max_snap_points == 32
    assert LIMITS.max_bolt_holes == 32
    assert LIMITS.max_pop_size == 500
    assert LIMITS.max_n_gen == 200
    assert LIMITS.max_request_bytes == 8 * 1024 * 1024


@pytest.mark.parametrize(("kind", "cap", "env"), CASES)
def test_composition_at_cap_loads(kind, cap, env):
    composition_from_dict(_composition(**{kind: cap}))


@pytest.mark.parametrize(("kind", "cap", "env"), CASES)
def test_composition_over_cap_is_refused(kind, cap, env):
    with pytest.raises(ValueError) as err:
        composition_from_dict(_composition(**{kind: cap + 1}))
    message = str(err.value)
    assert str(cap + 1) in message and str(cap) in message and env in message


def test_environment_variable_changes_a_composition_cap(monkeypatch):
    monkeypatch.setenv("FLEXURE_MAX_MODULES", "3")
    composition_from_dict(_composition(modules=3))
    with pytest.raises(ValueError, match="FLEXURE_MAX_MODULES"):
        composition_from_dict(_composition(modules=4))


def test_bad_environment_value_is_named(monkeypatch):
    monkeypatch.setenv("FLEXURE_MAX_MODULES", "lots")
    with pytest.raises(ValueError, match="FLEXURE_MAX_MODULES"):
        size_limits.SizeLimits.from_env()
    monkeypatch.setenv("FLEXURE_MAX_MODULES", "0")
    with pytest.raises(ValueError, match="FLEXURE_MAX_MODULES"):
        size_limits.SizeLimits.from_env()


@pytest.fixture
def client():
    return TestClient(srv.app)


def test_validate_route_refuses_an_oversized_composition_before_the_audit(client, monkeypatch):
    def no_audit(*args, **kwargs):  # the cap must stop the request before any analysis
        raise AssertionError("audit ran on an oversized composition")

    monkeypatch.setattr(srv, "_builder_audit", no_audit)
    resp = client.post("/api/builder/validate",
                       json=_composition(modules=LIMITS.max_modules + 1))
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert f"{LIMITS.max_modules + 1} modules" in detail
    assert "FLEXURE_MAX_MODULES" in detail


# ---------------------------------------------------------------------------
# Search size: pop_size and n_gen of /api/runs
# ---------------------------------------------------------------------------

def test_search_config_at_caps_is_accepted():
    assert srv._search_size({"pop_size": LIMITS.max_pop_size, "n_gen": LIMITS.max_n_gen}) == (
        LIMITS.max_pop_size, LIMITS.max_n_gen)
    assert srv._search_size({"pop_size": 2, "n_gen": 1}) == (2, 1)
    assert srv._search_size({}) == (12, 8)


@pytest.mark.parametrize(("config", "words"), [
    ({"pop_size": LIMITS.max_pop_size + 1}, ["pop_size", "FLEXURE_MAX_POP_SIZE"]),
    ({"n_gen": LIMITS.max_n_gen + 1}, ["n_gen", "FLEXURE_MAX_N_GEN"]),
    ({"pop_size": 1}, ["pop_size"]),
    ({"n_gen": 0}, ["n_gen"]),
    ({"pop_size": "many"}, ["pop_size"]),
    ({"n_gen": 2.5}, ["n_gen"]),
])
def test_runs_route_refuses_out_of_range_search_size(client, config, words):
    resp = client.post("/api/runs", json={"spec_hash": "does-not-exist", "config": config})
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    for word in words:
        assert word in detail


# ---------------------------------------------------------------------------
# Request size
# ---------------------------------------------------------------------------

def test_request_body_at_cap_passes_and_one_byte_more_is_refused(client, monkeypatch):
    monkeypatch.setenv("FLEXURE_MAX_REQUEST_BYTES", "2000")
    at_cap = b" " * (2000 - 2) + b"{}"
    resp = client.post("/api/builder/validate", content=at_cap,
                       headers={"content-type": "application/json"})
    assert resp.status_code != 413
    resp = client.post("/api/builder/validate", content=at_cap + b" ",
                       headers={"content-type": "application/json"})
    assert resp.status_code == 413
    detail = resp.json()["detail"]
    assert "2001" in detail and "2000" in detail and "FLEXURE_MAX_REQUEST_BYTES" in detail


def test_request_body_without_length_header_is_counted(client, monkeypatch):
    monkeypatch.setenv("FLEXURE_MAX_REQUEST_BYTES", "2000")

    def chunks(total):
        for _ in range(total // 100):
            yield b" " * 100

    resp = client.post("/api/builder/validate", content=chunks(2000),
                       headers={"content-type": "application/json"})
    assert resp.status_code != 413
    resp = client.post("/api/builder/validate", content=chunks(2100),
                       headers={"content-type": "application/json"})
    assert resp.status_code == 413
    assert "FLEXURE_MAX_REQUEST_BYTES" in resp.json()["detail"]


def test_default_request_cap_allows_the_largest_shipped_composition(client):
    from pathlib import Path
    example = Path(srv.__file__).parent / "static" / "tuning-example.json"
    assert example.stat().st_size < LIMITS.max_request_bytes
