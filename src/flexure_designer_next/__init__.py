"""Gen 2 research solver — density-first 2D flexure stage synthesis.

Decisions and architecture: docs/superpowers/specs/2026-05-03-gen2-design.md
"""
from flexure_designer_next.problem import (
    Material2D,
    Port,
    PrecisionStageProblem,
    Region,
)

__all__ = ["Material2D", "Port", "PrecisionStageProblem", "Region"]
