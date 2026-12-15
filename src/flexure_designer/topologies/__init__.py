"""Topology seeder modules for flexure-designer.

Each sub-module exports a single ``seed(spec, rng_seed, **params) -> Candidate``
function that produces a deterministic cut-set for a given topology class.
"""

from flexure_designer.topologies import cross_pivot, double_parallelogram, lever_arm

__all__ = ["cross_pivot", "lever_arm", "double_parallelogram"]
