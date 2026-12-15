"""Recover a target |input/output| ratio from a natural-language design goal.

The Generate UI lets the user state a goal in prose ("100:1 motion reducer for a
Z stage, compact") and *optionally* fill a separate numeric ratio field.  When
the ratio field is left blank the run used to be UNANCHORED — ``target_ratio is
None`` means the cheap screen, the footprint-weighted polish, and the on-target
ranking have no ratio to hold.  With compactness pressure on, the polish then
freely collapses lever arms to shrink the footprint and the surviving ratio
drifts far off the stated goal (observed: a "100:1" goal yielding 162:1 and 7:1
"passing" survivors).  This helper recovers the target from the goal text as a
fallback so the whole pipeline stays anchored.

Convention (matches ``ScreenSpec.target_ratio`` / ``run_tree_proposer
--target-ratio``): ``target_ratio`` is ``|input / output|``.  A reducer that
turns 100 units of input into 1 of output has ``target_ratio = 100``; a 3x
amplifier has ``target_ratio = 0.333``.
"""
from __future__ import annotations

import re

# "100:1", "100 : 1", "100 to 1", "100-to-1"
_PAIR_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?::|-?to-?)\s*(\d+(?:\.\d+)?)(?![\d.])",
    re.IGNORECASE,
)
# "100x", "100×", "100X amplifier" — but NOT a dimension like "120×25 mm"
# (negative lookahead rejects a digit following the x/×).
_FACTOR_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*[x×](?!\s*\d)",
    re.IGNORECASE,
)


def parse_target_ratio(goal: str | None) -> float | None:
    """Best-effort target ``|input/output|`` ratio from a prose goal.

    Returns ``None`` when no ratio-like token is found, so the caller keeps its
    own default (typically an unanchored, parasitic-minimising run).

    Direction handling: the magnitude is read as written (``N:M`` → ``N/M``,
    ``Nx`` → ``N``).  An *amplifier* goal inverts a >1 magnitude, because
    "100:1 amplifier" / "100x amplifier" colloquially means 100x amplification
    (output moves 100x the input → ``|input/output| = 0.01``).  A reducer or an
    unqualified ratio keeps the magnitude as written (the WLI-style primary use).
    """
    if not goal:
        return None
    text = goal.lower()
    is_amp = "amplif" in text  # amplifier / amplification / amplify

    m = _PAIR_RE.search(text)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        if b == 0:
            return None
        ratio = a / b
        if is_amp and ratio > 1:
            ratio = 1.0 / ratio
        return ratio if ratio > 0 else None

    m = _FACTOR_RE.search(text)
    if m:
        n = float(m.group(1))
        if n <= 0:
            return None
        return (1.0 / n) if is_amp else n

    return None
