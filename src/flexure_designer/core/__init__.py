"""Core abstractions used by the flexure-designer engine.

Currently exposes the `Port` and `AnalysisCase` dataclasses that explicitly
wire FEA boundary conditions and measurement degrees of freedom.
"""

from flexure_designer.core.contract import AnalysisCase, Port

__all__ = ["AnalysisCase", "Port"]
