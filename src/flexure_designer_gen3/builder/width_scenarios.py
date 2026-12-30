"""Deterministic width perturbation plans for robustness studies."""

from __future__ import annotations

import random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WidthPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    unit: Literal["mm"] = "mm"
    bias_mm: float = 0.0
    variation_mm: float = Field(default=0.0, ge=0.0)
    distribution: Literal["bounds", "uniform"] = "bounds"
    samples: int | None = None
    seed: int | None = None

    @model_validator(mode="after")
    def validate_sampling(self):
        if self.distribution == "uniform":
            if self.samples is None or self.seed is None:
                raise ValueError("uniform distribution requires samples and seed")
            if self.samples < 1:
                raise ValueError("samples must be positive")
        elif self.samples is not None or self.seed is not None:
            raise ValueError("samples and seed are only valid for uniform distribution")
        return self


def scenarios(plan: WidthPlan, feature_ids: list[str]) -> list[tuple[str, dict[str, float]]]:
    """Return independent width offsets, excluding nominal width and plan bias."""
    if plan.variation_mm == 0:
        return []
    if plan.distribution == "bounds":
        rows = [
            ("all_low", dict.fromkeys(feature_ids, -plan.variation_mm)),
            ("all_high", dict.fromkeys(feature_ids, plan.variation_mm)),
        ]
        for key in feature_ids:
            for sign, label in ((-1, "low"), (1, "high")):
                rows.append((f"{key}_{label}", {key: sign * plan.variation_mm}))
        seen: set[tuple[tuple[str, float], ...]] = set()
        unique = []
        for name, offsets in rows:
            signature = tuple(sorted(offsets.items()))
            if signature not in seen:
                seen.add(signature)
                unique.append((name, offsets))
        return unique
    rng = random.Random(plan.seed)
    return [
        (
            f"sample_{i + 1}",
            {key: rng.uniform(-plan.variation_mm, plan.variation_mm) for key in feature_ids},
        )
        for i in range(plan.samples or 0)
    ]
