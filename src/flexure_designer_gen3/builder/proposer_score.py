"""Proposer benchmark scorer.

Weight-free, lexicographic scoring of a proposer variant against one benchmark
goal. `best_partial_credit` gives gradient even when nothing passes the screen
(the BEST killed tree's proximity to passing). Pure functions of records; no I/O.

Spec: docs/superpowers/specs/2026-06-13-proposer-gym-iterative-improvement-design.md
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from flexure_designer_gen3.builder.tree_screen import ScreenRecord

_OVERLAP_RE = re.compile(r"overlap=([0-9]*\.?[0-9]+)mm2")


def _total_interference_overlap_mm2(record: ScreenRecord) -> float:
    """Sum the overlap areas parsed from a record's interference_kill reasons.

    Returns 0.0 when the record has no interference kills.
    """
    total = 0.0
    for reason in record.kill_reasons:
        if reason.startswith("interference_kill"):
            for m in _OVERLAP_RE.finditer(reason):
                total += float(m.group(1))
    return total


def record_partial_credit(record: ScreenRecord, target_ratio: float | None) -> float:
    """Credit in [0, 1] for a single KILLED record: how close it got to passing.

    Two modeled dimensions, multiplied (a tree must be close on ALL of them):
      - interference: c_interf = 1 / (1 + total_overlap_mm2)   (1.0 if none)
      - ratio:        c_ratio  = 1 / (1 + ratio_rel_err)        (1.0 if N/A)

    Returns 0.0 when neither dimension has data (an opaque kill we can't grade).
    """
    overlap = _total_interference_overlap_mm2(record)
    has_interf = overlap > 0.0
    c_interf = 1.0 / (1.0 + overlap) if has_interf else 1.0

    has_ratio = target_ratio is not None and record.ratio is not None and target_ratio != 0.0
    if has_ratio:
        rel_err = abs(record.ratio - target_ratio) / abs(target_ratio)
        c_ratio = 1.0 / (1.0 + rel_err)
    else:
        c_ratio = 1.0

    if not has_interf and not has_ratio:
        return 0.0
    return c_interf * c_ratio


def best_partial_credit(
    killed_records: list[ScreenRecord], target_ratio: float | None
) -> float:
    """Max record_partial_credit over killed records; 0.0 if none gradeable."""
    if not killed_records:
        return 0.0
    return max(
        (record_partial_credit(r, target_ratio) for r in killed_records),
        default=0.0,
    )


@dataclass(frozen=True)
class RungScore:
    """Weight-free lexicographic score for one goal.

    Compared via key(), best-first:
      (manufacturable_verified, verified, survivors, best_partial_credit)

    The top two components require full-depth (verify + manufacturability)
    evaluation; at screen-only depth they are None and key() maps them to -1 so
    a measured 0 always outranks an unmeasured slot. ALWAYS compare scores
    produced at the SAME depth.
    """

    goal_id: str
    manufacturable_verified: int | None   # Phase 3b: the FULL manufacturability-gate count
    verified: int | None
    survivors: int
    best_partial_credit: float
    # Phase 3b: manufacturable_verified is now the count of verified+audit-valid
    # candidates that PASS the full rendered-geometry manufacturability gate (it
    # drives key()). The old fusing-gaps proxy is demoted to a provenance/
    # comparison column below — NOT part of key().
    fusing_gaps_manufacturable: int | None = None

    def key(self) -> tuple[int, int, int, float]:
        m = self.manufacturable_verified if self.manufacturable_verified is not None else -1
        v = self.verified if self.verified is not None else -1
        return (m, v, self.survivors, round(self.best_partial_credit, 6))

    def to_dict(self) -> dict:
        return {
            "goal_id": self.goal_id,
            "manufacturable_verified": self.manufacturable_verified,
            "verified": self.verified,
            "survivors": self.survivors,
            "best_partial_credit": round(self.best_partial_credit, 6),
            "fusing_gaps_manufacturable": self.fusing_gaps_manufacturable,
        }


def score_goal(
    goal_id: str,
    target_ratio: float | None,
    survivors: list[ScreenRecord],
    all_records: list[ScreenRecord],
    verified_records: "list | None" = None,
    manufacturable_count: int | None = None,
    gate_manufacturable_count: int | None = None,
) -> RungScore:
    """Compute a RungScore for one goal.

    verified_records=None → screen-only depth (top two components are None).
    When provided, `verified_records` is the list of VerifyRecords for the
    survivors. Phase 3b: `gate_manufacturable_count` (verified+audit-valid
    candidates that PASS the full rendered-geometry gate) is the AUTHORITATIVE
    `manufacturable_verified` that drives key(); `manufacturable_count` (the old
    zero-fusing-gaps proxy) is demoted to the `fusing_gaps_manufacturable`
    provenance column.
    """
    killed = [r for r in all_records if r.verdict == "kill"]
    credit = best_partial_credit(killed, target_ratio)

    if verified_records is None:
        return RungScore(goal_id, None, None, len(survivors), credit,
                         fusing_gaps_manufacturable=manufacturable_count)

    verified = sum(
        1 for vr in verified_records
        if getattr(vr, "tier", None) == "verified"
        and getattr(vr, "badge", None) == "audit-valid"
    )
    manuf = gate_manufacturable_count if gate_manufacturable_count is not None else 0
    return RungScore(goal_id, manuf, verified, len(survivors), credit,
                     fusing_gaps_manufacturable=manufacturable_count)
