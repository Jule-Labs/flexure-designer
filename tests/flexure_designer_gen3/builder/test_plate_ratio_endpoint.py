"""Tests for POST /api/builder/plate_ratio (builder shows plate-FEA ratio beside the beam ratio).

The handler is ``async`` because gmsh needs the interpreter main thread, which the FastAPI
TestClient (threadpool/portal thread) is not. So the real-solve tests call the handler
coroutine directly with ``asyncio.run`` on the main thread, and the TestClient is used only
for the routing / 400 contract.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import server
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS, build_compact_reducer

client = TestClient(server.app)


def _reducer_dict():
    return composition_to_dict(build_compact_reducer(dict(DEFAULT_PARAMS)))


def test_route_rejects_invalid_composition():
    r = client.post("/api/builder/plate_ratio", json={"composition": {"not": "a composition"}})
    assert r.status_code == 400


def test_real_solve_returns_both_ratios_and_difference():
    d = asyncio.run(server.builder_plate_ratio({"composition": _reducer_dict(), "process": "wire_edm"}))
    assert d["ok"] is True, d
    assert d["process"] == "wire_edm"
    assert d["beam_ratio"] is not None and d["plate_ratio"] is not None
    assert d["difference_pct"] == pytest.approx(
        100.0 * (abs(d["plate_ratio"]) - abs(d["beam_ratio"])) / abs(d["beam_ratio"]))
    # The documented disagreement for the default 100:1 reducer (beam ~100, plate ~200).
    assert abs(d["difference_pct"]) > 10.0
    assert d["reason"] is None
    # The default reducer reads not_articulating at the verdict level but still has a solved ratio:
    # shown, with the gate reason carried as a warning rather than hidden.
    assert d["gate_warning"] in (None, "not_articulating")


def test_plate_fea_rejection_is_a_visible_failure_not_a_number(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf
    monkeypatch.setattr(rf, "verify_realized", lambda comp, process, **k: rf.RealizedVerdict(
        process=process, ok=False, reason=rf.REASON_GEOMETRY_UNREALIZABLE,
        realized_ratio_in_over_out_signed=123.0))   # a leaked number must NOT be shown
    d = asyncio.run(server.builder_plate_ratio({"composition": _reducer_dict(), "process": "fdm"}))
    assert d["ok"] is False
    assert d["plate_ratio"] is None and d["difference_pct"] is None
    assert d["reason"] == rf.REASON_GEOMETRY_UNREALIZABLE
    assert d["process"] == "fdm"


def test_solver_exception_fails_closed(monkeypatch):
    from flexure_designer_gen3.builder import realized_fea as rf

    def boom(comp, process, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(rf, "verify_realized", boom)
    d = asyncio.run(server.builder_plate_ratio(_reducer_dict()))
    assert d["ok"] is False and d["plate_ratio"] is None
    assert "boom" in d["reason"]
