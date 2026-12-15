"""Tests for the GP surrogate screening tier."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from flexure_designer.encoding import Candidate, Hole, Slot
from flexure_designer.optimizer import run_ga, seed_parallel_double_blade
from flexure_designer.spec import load_spec
from flexure_designer.surrogate import FEATURE_DIM, SurrogateModel

FIXTURES = Path(__file__).parent / "fixtures"


def _make_candidate(n_cuts: int = 3) -> Candidate:
    cuts: list = []
    for i in range(n_cuts):
        cuts.append(
            Slot(
                center=(float(i), float(i + 1)),
                length=10.0 + i,
                width=1.0,
                angle_deg=90.0 if i % 2 == 0 else 0.0,
            )
        )
    cuts.append(Hole(center=(5.0, 5.0), radius=1.5))
    return Candidate(cuts=cuts)


def test_featurize_shape_and_finite():
    c = _make_candidate(n_cuts=3)
    feat = SurrogateModel.featurize(c)
    assert feat.shape == (FEATURE_DIM,)
    assert FEATURE_DIM == 47
    assert np.all(np.isfinite(feat))
    # First slot's center.x should land in slot 1 of the feature vector.
    assert feat[1] == 0.0  # slot 0 cx
    # Cut count (n_cuts=3 slots + 1 hole = 4 total)
    assert feat[0] == 4.0


def test_featurize_topology_onehot_untagged():
    c = _make_candidate()
    feat = SurrogateModel.featurize(c)
    # Last six elements are the topology one-hot; "untagged" is the last entry.
    onehot = feat[-6:]
    assert onehot.sum() == 1.0
    assert onehot[-1] == 1.0


def test_predict_within_2x_on_synthetic_relationship():
    """Train on 30 (feature, score) pairs from a simple linear function;
    predict on a held-out point and assert error is within 2× of true."""
    rng = np.random.default_rng(0)
    model = SurrogateModel(warmup_evals=5)

    # True relationship: score = 2.0 * feat[0] (cut count) + small noise.
    for _ in range(30):
        n = int(rng.integers(1, 6))
        c = _make_candidate(n_cuts=n)
        feat = SurrogateModel.featurize(c)
        true = 2.0 * feat[0] + rng.normal(0, 0.05)
        model.update(feat, float(true))

    # Held-out point with n_cuts known.
    held = _make_candidate(n_cuts=3)
    feat_held = SurrogateModel.featurize(held)
    true_held = 2.0 * feat_held[0]  # = 2 * 4 = 8
    mean, stdev = model.predict(feat_held)
    assert np.isfinite(mean)
    assert np.isfinite(stdev)
    # Within 2x of the actual.
    assert abs(mean - true_held) <= 2.0 * abs(true_held) + 1.0


def test_should_skip_returns_false_during_warmup():
    model = SurrogateModel(warmup_evals=20)
    c = _make_candidate()
    skip, reason = model.should_skip_fea(c, current_best=10.0)
    assert skip is False
    assert "warmup" in reason


def test_should_skip_returns_true_for_clearly_bad_after_warmup():
    """Train the GP on many high-scoring 'good' candidates plus a few low-scoring
    'bad' ones, then ask it to evaluate a candidate from the bad cluster."""
    model = SurrogateModel(warmup_evals=10)

    # Good cluster: 1-2 cuts, score ~ 100.
    for n in (1, 2) * 10:
        c = _make_candidate(n_cuts=n)
        feat = SurrogateModel.featurize(c)
        model.update(feat, 100.0 + np.random.normal(0, 0.1))

    # Bad cluster: 6 cuts, score ~ 1.
    for _ in range(10):
        c = _make_candidate(n_cuts=6)
        feat = SurrogateModel.featurize(c)
        model.update(feat, 1.0 + np.random.normal(0, 0.1))

    # Probe a fresh "bad-cluster" candidate.
    bad = _make_candidate(n_cuts=6)
    skip, reason = model.should_skip_fea(
        bad,
        current_best=100.0,
        sigma_threshold=2.0,
        score_floor_ratio=0.5,
    )
    assert skip is True, f"expected skip on bad cluster, got reason={reason}"
    assert "lcb-reject" in reason


def test_update_ignores_non_finite_scores():
    model = SurrogateModel()
    c = _make_candidate()
    feat = SurrogateModel.featurize(c)
    model.update(feat, float("nan"))
    model.update(feat, float("-inf"))
    assert model.n_observations == 0


def test_predict_untrained_returns_inf_stdev():
    model = SurrogateModel()
    c = _make_candidate()
    feat = SurrogateModel.featurize(c)
    mean, stdev = model.predict(feat)
    assert stdev == float("inf")


@pytest.mark.slow
def test_run_ga_with_surrogate_smoke():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 12
    spec.optimizer.generations = 4
    spec.optimizer.surrogate_enabled = True
    # Lower warmup so screening can engage in this tiny run.
    spec.optimizer.surrogate_warmup_evals = 8
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert "best_score_per_gen" in log
    assert "best_feasible" in log
    assert "surrogate_skip_count" in log
    # Skip count is >= 0; the surrogate may or may not engage on a 12×4 toy
    # spec depending on the score distribution, but the field must exist.
    assert log["surrogate_skip_count"] >= 0


def test_run_ga_default_no_surrogate_field():
    """Default behaviour (surrogate_enabled=False) must not change."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 6
    spec.optimizer.generations = 1
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert "best_score_per_gen" in log
    assert "surrogate_skip_count" not in log
