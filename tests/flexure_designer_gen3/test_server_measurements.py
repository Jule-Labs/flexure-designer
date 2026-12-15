"""TestClient regression for the sim-to-real measurement HTTP endpoints (Task 6).

Covers the thin server layer over `builder/measurements.py` (Task 3's scaffold):
  - POST /api/builder/measurements/capture  — snapshot predicted metrics, persist record
  - POST /api/builder/measurements/submit   — fill in measured values, honoring the
    overwrite guard and rejecting non-finite values
  - GET  /api/builder/measurements/summary  — records + predicted-vs-measured deltas

All tests redirect MEASUREMENTS_BASE_DIR to a pytest tmp_path — never the real
repo-root `measurements/` dir.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration
from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.composition import composition_to_dict


def _comp_dict() -> dict:
    comp = get_builder("fact_y_guide")({})
    return composition_to_dict(comp)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    try:
        from fastapi.testclient import TestClient
        from flexure_designer_gen3 import server as srv
    except ImportError:
        pytest.skip("fastapi.testclient not available")
    monkeypatch.setattr(srv, "MEASUREMENTS_BASE_DIR", tmp_path / "measurements")
    return TestClient(srv.app)


# ---------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------


def test_capture_returns_predicted_with_empty_measured(client) -> None:
    resp = client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "probe_1",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    rec = data["record"]
    assert rec["label"] == "probe_1"
    assert rec["process"] == "fdm"
    assert rec["predicted"]["reduction_ratio"] is not None
    assert all(v is None for v in rec["measured"].values())


def test_capture_twice_without_force_rejected_with_force_succeeds(client) -> None:
    """Codex H2: a prediction record must not silently drift once captured -- re-capturing
    the SAME label+process without force is rejected (even though nothing has been measured
    yet); force=true recaptures."""
    first = client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "recapture_probe",
    }).json()
    assert first["ok"] is True

    second = client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "recapture_probe",
    })
    assert second.status_code == 200
    second_data = second.json()
    assert second_data["ok"] is False
    assert "recapture_probe-fdm" in second_data["error"]
    assert "force" in second_data["error"]

    # a rejected recapture must not have overwritten anything on disk.
    summ = client.get("/api/builder/measurements/summary").json()
    assert len([r for r in summ["records"] if r["label"] == "recapture_probe"]) == 1

    third = client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "recapture_probe",
        "force": True,
    }).json()
    assert third["ok"] is True, third


def test_capture_invalid_composition_is_ok_false_not_500(client) -> None:
    resp = client.post("/api/builder/measurements/capture", json={
        "composition": {"not": "a composition"}, "label": "bad",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "error" in data


# ---------------------------------------------------------------------------
# capture -> submit -> summary round trip
# ---------------------------------------------------------------------------


def test_capture_submit_summary_round_trip(client) -> None:
    cap = client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "roundtrip",
    }).json()
    assert cap["ok"] is True
    predicted_ratio = cap["record"]["predicted"]["reduction_ratio"]
    assert predicted_ratio

    sub = client.post("/api/builder/measurements/submit", json={
        "label": "roundtrip", "process": "fdm",
        "measured": {"reduction_ratio": predicted_ratio * 1.1},
    }).json()
    assert sub["ok"] is True, sub
    assert sub["record"]["measured"]["reduction_ratio"] == pytest.approx(predicted_ratio * 1.1)

    summ = client.get("/api/builder/measurements/summary").json()
    assert summ["ok"] is True
    assert len(summ["records"]) == 1
    assert summ["summary"]["n_with_measured"] == 1
    m = summ["summary"]["by_metric"]["reduction_ratio"]
    assert m["n"] == 1
    assert m["mean_pct_error"] == pytest.approx(10.0, rel=1e-6)


def test_submit_unknown_label_is_ok_false(client) -> None:
    resp = client.post("/api/builder/measurements/submit", json={
        "label": "never_captured", "process": "fdm",
        "measured": {"reduction_ratio": 5.0},
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "error" in data


# ---------------------------------------------------------------------------
# fail-closed: NaN / inf rejected
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_submit_rejects_non_finite_measured_value(client, bad_value) -> None:
    client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "nan_probe",
    })
    # httpx's `json=` kwarg encodes with allow_nan=False (strict JSON) and would raise
    # client-side before the request is even sent — send raw content (stdlib json.dumps
    # allows NaN/Infinity by default) so the SERVER's rejection is what's under test.
    body = {"label": "nan_probe", "process": "fdm", "measured": {"reduction_ratio": bad_value}}
    resp = client.post("/api/builder/measurements/submit",
                       content=json.dumps(body, allow_nan=True).encode(),
                       headers={"Content-Type": "application/json"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "error" in data

    # rejected submit must not have written anything measured to disk
    summ = client.get("/api/builder/measurements/summary").json()
    assert summ["summary"]["n_with_measured"] == 0


def test_submit_rejects_non_numeric_measured_value(client) -> None:
    client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "string_probe",
    })
    resp = client.post("/api/builder/measurements/submit", json={
        "label": "string_probe", "process": "fdm",
        "measured": {"reduction_ratio": "not a number"},
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False


# ---------------------------------------------------------------------------
# overwrite guard: double submit of the SAME metric without force
# ---------------------------------------------------------------------------


def test_double_submit_same_metric_without_force_rejected_with_force_recovers(client) -> None:
    client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "double",
    })
    first = client.post("/api/builder/measurements/submit", json={
        "label": "double", "process": "fdm",
        "measured": {"reduction_ratio": 12.3},
    }).json()
    assert first["ok"] is True

    # second submit of the SAME metric, no force -> rejected, names the conflicting key
    second = client.post("/api/builder/measurements/submit", json={
        "label": "double", "process": "fdm",
        "measured": {"reduction_ratio": 99.0},
    })
    assert second.status_code == 200
    second_data = second.json()
    assert second_data["ok"] is False
    assert "reduction_ratio" in second_data["error"]

    # the first measured value survives the rejected second submit
    summ = client.get("/api/builder/measurements/summary").json()
    rec = next(r for r in summ["records"] if r["label"] == "double")
    assert rec["measured"]["reduction_ratio"] == pytest.approx(12.3)

    third = client.post("/api/builder/measurements/submit", json={
        "label": "double", "process": "fdm", "force": True,
        "measured": {"reduction_ratio": 99.0},
    }).json()
    assert third["ok"] is True
    assert third["record"]["measured"]["reduction_ratio"] == pytest.approx(99.0)


# ---------------------------------------------------------------------------
# incremental submits: a DIFFERENT metric always merges in without force
# ---------------------------------------------------------------------------


def test_incremental_submit_of_different_metric_succeeds_without_force(client) -> None:
    client.post("/api/builder/measurements/capture", json={
        "composition": _comp_dict(), "process": "fdm", "label": "incremental",
    })
    first = client.post("/api/builder/measurements/submit", json={
        "label": "incremental", "process": "fdm",
        "measured": {"reduction_ratio": 12.3},
    }).json()
    assert first["ok"] is True

    # second submit, a metric that hasn't been measured yet, no force -> succeeds
    second = client.post("/api/builder/measurements/submit", json={
        "label": "incremental", "process": "fdm",
        "measured": {"peak_stress_mpa": 250.0},
    }).json()
    assert second["ok"] is True, second

    # both values persist on disk
    summ = client.get("/api/builder/measurements/summary").json()
    rec = next(r for r in summ["records"] if r["label"] == "incremental")
    assert rec["measured"]["reduction_ratio"] == pytest.approx(12.3)
    assert rec["measured"]["peak_stress_mpa"] == pytest.approx(250.0)


# ---------------------------------------------------------------------------
# summary on an empty dir
# ---------------------------------------------------------------------------


def test_summary_empty_dir(client) -> None:
    resp = client.get("/api/builder/measurements/summary")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["records"] == []
    assert data["summary"]["n_records"] == 0
    assert data["summary"]["n_with_measured"] == 0


# ---------------------------------------------------------------------------
# summary sanitizes non-finite predicted values (Finding 1)
# ---------------------------------------------------------------------------


def test_summary_sanitizes_infinite_predicted_fatigue_life(client) -> None:
    # fatigue_life_cycles: inf is a NORMAL predicted value for a below-endurance-limit design
    # (capture_prediction) — it must serialize as an explicit JSON null, never as a bare
    # "Infinity" token, and that must hold regardless of incidental FastAPI/Pydantic behavior.
    from flexure_designer_gen3 import server as srv
    from flexure_designer_gen3.builder.measurements import PREDICTED_METRICS, save_record

    record = {
        "schema_version": 2,
        "kind": "flexure_measurement_record",
        "label": "inf_probe",
        "process": "fdm",
        "payload_kg": 0.5,
        "rated_stroke_mm": 1.0,
        "material": "pla",
        "density_kg_m3": 1250.0,
        "fidelity_note": "",
        "predicted": {k: None for k, _ in PREDICTED_METRICS},
        "measured": {k: None for k, _ in PREDICTED_METRICS},
        "captured_at": None,
        "notes": "",
    }
    record["predicted"]["fatigue_life_cycles"] = float("inf")
    save_record(record, base=srv.MEASUREMENTS_BASE_DIR)

    resp = client.get("/api/builder/measurements/summary")
    assert resp.status_code == 200
    assert "Infinity" not in resp.text
    assert "NaN" not in resp.text

    data = resp.json()
    rec = next(r for r in data["records"] if r["label"] == "inf_probe")
    assert rec["predicted"]["fatigue_life_cycles"] is None
