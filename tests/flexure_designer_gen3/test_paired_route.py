import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.server import app

client = TestClient(app)
_EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "paired-actuator.json"
_COMPOSITION = json.loads(_EXAMPLE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("stroke", [0.1, -0.1])
def test_paired_response_route_accepts_signed_strokes(stroke):
    response = client.post(
        "/api/builder/paired-response",
        json={"composition": _COMPOSITION, "stroke_mm": stroke},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["relative_stroke_mm"] == pytest.approx(stroke)
    assert result["signed_displacement_gain"] == pytest.approx(0.5)
    assert result["inputs"][0]["force_n"] == pytest.approx(-result["inputs"][1]["force_n"])


@pytest.mark.parametrize("force", [0.1, -0.1])
def test_paired_response_route_accepts_signed_forces(force):
    response = client.post(
        "/api/builder/paired-response",
        json={"composition": _COMPOSITION, "force_n": force},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["inputs"][0]["force_n"] == pytest.approx(-force)
    assert result["inputs"][1]["force_n"] == pytest.approx(force)
    assert result["relative_stroke_mm"] * force > 0


@pytest.mark.parametrize(
    "body",
    [
        {"composition": _COMPOSITION},
        {"composition": _COMPOSITION, "stroke_mm": 0.1, "force_n": 0.1},
        {"composition": _COMPOSITION, "stroke_mm": 0.1, "extra": True},
        {"composition": _COMPOSITION, "free_stroke_mm": 0.1},
        {"composition": _COMPOSITION, "stroke_mm": 0},
        {"composition": _COMPOSITION, "stroke_mm": True},
        {"composition": _COMPOSITION, "stroke_mm": "0.1"},
        {"composition": _COMPOSITION, "force_n": 0},
        {"composition": _COMPOSITION, "force_n": True},
        {"composition": {"bad": "composition"}, "force_n": 0.1},
    ],
)
def test_paired_response_route_rejects_invalid_input_with_plain_detail(body):
    response = client.post("/api/builder/paired-response", json=body)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)
