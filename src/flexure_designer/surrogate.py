"""Gaussian-process surrogate screening tier for the GA fitness loop.

Why this module exists
----------------------
A single FEA evaluation costs ~0.5–2 s; a surrogate GP prediction is ~0.1 ms.
For production runs (population × generations >> warmup), training a cheap
regressor on real FEA observations and then *skipping* FEA on candidates the
surrogate is highly confident will score below the current best is a big
throughput win.

The screening rule is **conservative on purpose** — we only reject candidates
whose lower-confidence-bound prediction is well below the current best:

    mean + sigma_threshold * stdev  <  best_seen * score_floor_ratio

with defaults ``sigma_threshold=2.0`` (2σ) and ``score_floor_ratio=0.5``
(a candidate has to be predicted to come in below 50 % of the best seen so
far, even after adding 2σ slack, to be skipped). When in doubt we run FEA;
ground truth is the FEA solver and the GA cannot afford a surrogate that
silently rejects good candidates.

Featurization (47-dim)
----------------------
For a ``Candidate`` we build a fixed-length numeric vector:

* 1 float — ``len(candidate.cuts)``.
* 40 floats — first 8 cuts, zero-padded, each emitting ``(center_x, center_y,
  length_or_radius, width, angle_deg)``. ``Hole`` cuts contribute
  ``(cx, cy, radius, 0.0, 0.0)``; ``Slot`` cuts contribute
  ``(cx, cy, length, width, angle_deg)``.
* 6 floats — one-hot over a fixed topology vocabulary
  (ParallelBladeParams, CompoundParallelogramParams, BridgeAmplifierParams,
  LeverArmParams, CrossPivotParams, "untagged").

Total = 47 floats. Geometrically similar candidates with different cut
orderings produce different vectors; this is rough by design — the GP is
just a screening tier and FEA is the ground truth.

Public API
----------
``SurrogateModel`` exposes ``featurize``, ``update``, ``predict``, and
``should_skip_fea``. Auto-trains after every ``update()`` while the
observation count is small (cheap), then drops to retraining every
``retrain_every`` updates once it has learned enough.

scikit-learn is imported lazily so a missing dependency does not break the
GA when surrogate screening is disabled.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from flexure_designer.encoding import Candidate

# Lazy import — scikit-learn is optional.
try:
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel
    _SKLEARN_AVAILABLE = True
except Exception:  # pragma: no cover - exercised when sklearn missing
    GaussianProcessRegressor = None  # type: ignore[assignment,misc]
    RBF = ConstantKernel = WhiteKernel = None  # type: ignore[assignment,misc]
    _SKLEARN_AVAILABLE = False


# Feature dimensionality — keep in sync with featurize().
_MAX_CUTS = 8
_PER_CUT_DIMS = 5
_TOPOLOGY_VOCAB: tuple[str, ...] = (
    "ParallelBladeParams",
    "CompoundParallelogramParams",
    "BridgeAmplifierParams",
    "LeverArmParams",
    "CrossPivotParams",
    "untagged",
)
FEATURE_DIM = 1 + _MAX_CUTS * _PER_CUT_DIMS + len(_TOPOLOGY_VOCAB)  # 47


class SurrogateModel:
    """Online-trained GP screening tier.

    Parameters
    ----------
    warmup_evals:
        Minimum number of real FEA observations before ``should_skip_fea``
        will ever return ``True``. Below this threshold the model has
        nothing meaningful to say.
    retrain_threshold:
        Up to this many observations, retrain on every ``update()``. Cheap
        because the GP is tiny.
    retrain_every:
        Past ``retrain_threshold``, only retrain every Nth update.
    """

    def __init__(
        self,
        warmup_evals: int = 20,
        retrain_threshold: int = 50,
        retrain_every: int = 10,
    ) -> None:
        self.warmup_evals = warmup_evals
        self.retrain_threshold = retrain_threshold
        self.retrain_every = max(1, retrain_every)
        self._features: list[np.ndarray] = []
        self._scores: list[float] = []
        self._model: GaussianProcessRegressor | None = None
        self._updates_since_train: int = 0
        self.skip_count: int = 0
        self.eval_count: int = 0

    # ------------------------------------------------------------------ feat
    @staticmethod
    def featurize(candidate: Candidate) -> np.ndarray:
        """Return the fixed-length feature vector for a Candidate."""
        from flexure_designer.encoding import Hole, Slot

        feat = np.zeros(FEATURE_DIM, dtype=float)
        feat[0] = float(len(candidate.cuts))

        for i, cut in enumerate(candidate.cuts[:_MAX_CUTS]):
            base = 1 + i * _PER_CUT_DIMS
            cx, cy = cut.center
            if isinstance(cut, Slot):
                feat[base + 0] = float(cx)
                feat[base + 1] = float(cy)
                feat[base + 2] = float(cut.length)
                feat[base + 3] = float(cut.width)
                feat[base + 4] = float(cut.angle_deg)
            elif isinstance(cut, Hole):
                feat[base + 0] = float(cx)
                feat[base + 1] = float(cy)
                feat[base + 2] = float(cut.radius)
                # width and angle remain 0.0
            # Unknown cut types: leave zeros.

        # One-hot topology
        onehot_base = 1 + _MAX_CUTS * _PER_CUT_DIMS
        topo = candidate.topology
        if topo is None:
            tag = "untagged"
        else:
            tag = type(topo).__name__
        try:
            idx = _TOPOLOGY_VOCAB.index(tag)
        except ValueError:
            idx = _TOPOLOGY_VOCAB.index("untagged")
        feat[onehot_base + idx] = 1.0

        # Defensive: NaN / inf guard.
        if not np.all(np.isfinite(feat)):
            feat = np.nan_to_num(feat, nan=0.0, posinf=1e6, neginf=-1e6)
        return feat

    # ------------------------------------------------------------------ train
    def _train(self) -> None:
        if not _SKLEARN_AVAILABLE or len(self._scores) < 2:
            return
        X = np.array(self._features, dtype=float)
        y = np.array(self._scores, dtype=float)
        kernel = (
            ConstantKernel(1.0, (1e-3, 1e3))
            * RBF(length_scale=1.0, length_scale_bounds=(1e-2, 1e3))
            + WhiteKernel(noise_level=1.0, noise_level_bounds=(1e-6, 1e3))
        )
        try:
            gpr = GaussianProcessRegressor(
                kernel=kernel,
                normalize_y=True,
                n_restarts_optimizer=1,
                alpha=1e-6,
            )
            gpr.fit(X, y)
            self._model = gpr
        except Exception:
            # Training can fail on degenerate data — keep the previous model.
            pass

    def update(self, features: np.ndarray, score: float) -> None:
        """Append a (features, score) observation and (re)train as needed."""
        if not math.isfinite(score):
            return  # don't poison the GP with -1e6 sentinels
        self._features.append(np.asarray(features, dtype=float))
        self._scores.append(float(score))
        self._updates_since_train += 1

        n = len(self._scores)
        if n <= self.retrain_threshold:
            self._train()
            self._updates_since_train = 0
        elif self._updates_since_train >= self.retrain_every:
            self._train()
            self._updates_since_train = 0

    # ------------------------------------------------------------------ pred
    def predict(self, features: np.ndarray) -> tuple[float, float]:
        """Return ``(mean, stdev)`` predicted score for the candidate.

        When the model is untrained, returns ``(0.0, +inf)`` — i.e. maximally
        uncertain, which causes ``should_skip_fea`` to keep evaluating.
        """
        if self._model is None:
            return 0.0, float("inf")
        X = np.asarray(features, dtype=float).reshape(1, -1)
        try:
            mean, stdev = self._model.predict(X, return_std=True)
            return float(mean[0]), float(stdev[0])
        except Exception:
            return 0.0, float("inf")

    def should_skip_fea(
        self,
        candidate: Candidate,
        current_best: float,
        sigma_threshold: float = 2.0,
        score_floor_ratio: float = 0.5,
    ) -> tuple[bool, str]:
        """Return ``(skip, reason)`` — conservative LCB rejection rule.

        Skip iff:

        * model has at least ``warmup_evals`` observations, AND
        * ``mean + sigma_threshold * stdev < current_best * score_floor_ratio``.

        ``current_best`` should be the best *real* (non-skipped) score seen so
        far. If the best is still effectively zero/negative we never skip —
        the GA hasn't found anything yet and the surrogate has no anchor.
        """
        self.eval_count += 1
        if len(self._scores) < self.warmup_evals or self._model is None:
            return False, "warmup"
        if not math.isfinite(current_best) or current_best <= 0.0:
            return False, "no-positive-best"
        feat = self.featurize(candidate)
        mean, stdev = self.predict(feat)
        ucb = mean + sigma_threshold * stdev
        floor = current_best * score_floor_ratio
        if ucb < floor:
            self.skip_count += 1
            return True, f"lcb-reject mean={mean:.3g} std={stdev:.3g} ucb={ucb:.3g} floor={floor:.3g}"
        return False, f"keep mean={mean:.3g} std={stdev:.3g}"

    # ------------------------------------------------------------------ stats
    @property
    def n_observations(self) -> int:
        return len(self._scores)

    def stats(self) -> dict[str, float | int]:
        skip_rate = self.skip_count / self.eval_count if self.eval_count else 0.0
        return {
            "n_observations": self.n_observations,
            "skip_count": self.skip_count,
            "eval_count": self.eval_count,
            "skip_rate": skip_rate,
        }
