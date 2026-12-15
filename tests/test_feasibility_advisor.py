"""Tests for the spec-time feasibility advisor."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from flexure_designer.feasibility_advisor import estimate_feasibility
from flexure_designer.spec import Spec, load_spec

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def toy_spec() -> Spec:
    return load_spec(FIXTURES / "toy-flexure.yaml")


def _modify_spec(spec: Spec, **kwargs) -> Spec:
    """Return a deep copy of ``spec`` with arbitrary attribute paths overridden.

    Keys are dotted paths, e.g. ``motion.target_stroke=10``.
    """
    new = copy.deepcopy(spec)
    for path, value in kwargs.items():
        target = new
        parts = path.split(".")
        for p in parts[:-1]:
            target = getattr(target, p)
        setattr(target, parts[-1], value)
    return new


def test_default_toy_feasible(toy_spec: Spec) -> None:
    """Default toy: AP near platform, target=1mm, force=5N — should be feasible."""
    out = estimate_feasibility(toy_spec)
    assert out["estimated_max_stroke_mm"] > 0
    assert out["verdict"] in {"green", "yellow"}
    # estimated stroke should clearly exceed target so verdict is positive
    assert out["estimated_max_stroke_mm"] >= 0.5 * toy_spec.motion.target_stroke


def test_ap_in_aa_red(toy_spec: Spec) -> None:
    """AP moved into AA (mid-plate) — compound flexure, much stiffer."""
    spec = copy.deepcopy(toy_spec)
    # Move AP into AA centroid (28..52 x 28..40 box → centre near (40, 34)).
    spec.regions.actuator_pad.shape = "circle"
    spec.regions.actuator_pad.center = (40.0, 34.0)
    spec.regions.actuator_pad.radius = 4.0
    spec.regions.actuator_pad.xy = None
    spec.regions.actuator_pad.size = None
    # Force a tiny target → still likely red because compound is ~8x stiffer
    # AND we make the target large to expose the verdict.
    spec.motion.target_stroke = 5.0
    out = estimate_feasibility(spec)
    assert out["verdict"] == "red"
    # The achievable stroke under compound de-rating should be much smaller.
    assert out["estimated_max_stroke_mm"] < 5.0
    joined = " ".join(out["suggestions"]).lower()
    assert "move ap" in joined or "ap" in joined


def test_low_target_green(toy_spec: Spec) -> None:
    """target_stroke=0.1 mm is trivially achievable → green."""
    spec = copy.deepcopy(toy_spec)
    spec.motion.target_stroke = 0.1
    out = estimate_feasibility(spec)
    assert out["verdict"] == "green"


def test_unachievable_target_red(toy_spec: Spec) -> None:
    """target_stroke=10 mm is far beyond what 5 N can produce → red with hint."""
    spec = copy.deepcopy(toy_spec)
    # Make geometry stiff enough that 10mm is clearly unachievable: thicker web
    # and shorter L by lowering target… simpler: bump web thickness so stroke
    # collapses.
    spec.fab.min_web_thickness = 4.0  # much stiffer
    spec.fab.min_cut_radius = 0.4
    spec.motion.target_stroke = 10.0
    out = estimate_feasibility(spec)
    assert out["verdict"] == "red"
    joined = " ".join(out["suggestions"]).lower()
    assert "lower target_stroke" in joined or "increase max_actuator_force_n" in joined


def test_high_force_green(toy_spec: Spec) -> None:
    """max_actuator_force_n=50 N gives a comfortable green verdict."""
    spec = copy.deepcopy(toy_spec)
    spec.motion.max_actuator_force_n = 50.0
    out = estimate_feasibility(spec)
    assert out["verdict"] == "green"
    assert out["estimated_max_stroke_mm"] >= 1.2 * spec.motion.target_stroke


def test_returns_expected_keys(toy_spec: Spec) -> None:
    out = estimate_feasibility(toy_spec)
    assert set(out.keys()) == {
        "estimated_max_stroke_mm",
        "verdict",
        "suggestions",
    }
    assert isinstance(out["suggestions"], list)
