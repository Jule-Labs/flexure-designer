"""Pilot requirement files (JSON under specs/pilot/) + loader. Frozen: the sha256 of each file is pinned in the test.

Thresholds were set from measured baselines (docs/experiments/2026-11-10-design-agent-v0.md,
"Pilot specs and baselines"); changing a file requires re-measuring and re-pinning the hash.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from flexure_designer_gen3.builder.design_bench.requirements import Requirements

SPEC_DIR = Path(__file__).parent / "specs" / "pilot"
GUIDE_SPEC_IDS = ("S1_guide_y_1to1", "S4_guide_compact")
REDUCER_SPEC_IDS = ("S3_reducer_10x", "S6_reducer_100x_edm")
PILOT_SPEC_IDS = GUIDE_SPEC_IDS + REDUCER_SPEC_IDS


def spec_path(spec_id: str) -> Path:
    if spec_id not in PILOT_SPEC_IDS:
        raise ValueError(f"unknown pilot spec {spec_id!r}; expected one of {PILOT_SPEC_IDS}")
    return SPEC_DIR / f"{spec_id}.json"


def spec_sha256(spec_id: str) -> str:
    return hashlib.sha256(spec_path(spec_id).read_bytes()).hexdigest()


def load_pilot_spec(spec_id: str) -> Requirements:
    return Requirements.from_json(spec_path(spec_id).read_text())
