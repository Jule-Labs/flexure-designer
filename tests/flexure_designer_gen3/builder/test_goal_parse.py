"""parse_target_ratio must recover the |input/output| anchor from prose goals."""
from __future__ import annotations

import pytest

from flexure_designer_gen3.builder.goal_parse import parse_target_ratio


@pytest.mark.parametrize(
    "goal, expected",
    [
        # Reducers / unqualified pairs: magnitude as written.
        ("100:1 motion reducer for a Z stage, compact", 100.0),
        ("10:1 reduction", 10.0),
        ("a 50 to 1 reducer", 50.0),
        ("build a 25-to-1 reducer", 25.0),
        ("1:1 parallel guide", 1.0),
        # Amplifiers: >1 magnitude inverts to the screen convention (<1).
        ("Clean 3x amplifier with vertical output", pytest.approx(1.0 / 3.0)),
        ("100:1 amplifier", pytest.approx(0.01)),
        ("9x amplification stage", pytest.approx(1.0 / 9.0)),
        # Factor form for reducers stays as written.
        ("100x motion reducer", 100.0),
        ("10X reducer", 10.0),
        # No ratio token → None (caller keeps its own default).
        ("a compact flexure for a Z stage", None),
        ("low parasitic motion, high stiffness", None),
        ("", None),
        (None, None),
        # Dimensions must NOT be mistaken for a ratio factor.
        ("fit a 120×25 mm plate, minimise parasitic", None),
        ("envelope 80 x 80 mm guide", None),
    ],
)
def test_parse_target_ratio(goal, expected):
    assert parse_target_ratio(goal) == expected
