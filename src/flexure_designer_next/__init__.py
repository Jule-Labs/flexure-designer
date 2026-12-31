"""Gen 2 research solver — density-first 2D flexure stage synthesis.

The historical "next" import path is retained for existing Gen 2 studies.
"""
from flexure_designer_next.problem import (
    Material2D,
    Port,
    PrecisionStageProblem,
    Region,
)

__all__ = ["Material2D", "Port", "PrecisionStageProblem", "Region"]
