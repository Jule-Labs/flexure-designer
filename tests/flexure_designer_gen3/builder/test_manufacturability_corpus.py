"""The corpus harness: the gate must classify every labeled entry correctly."""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder.manufacturability_corpus import load_corpus
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability


@pytest.mark.parametrize("entry", load_corpus(), ids=lambda e: e.id)
def test_gate_matches_corpus_label(entry):
    comp = entry.build_comp()  # dispatches on entry.format (tree | composition)
    res = gate_manufacturability(comp, process=entry.process, make_overlay=False)
    if entry.label == "VALID":
        assert res.passed, (
            f"{entry.id} expected VALID, failed: "
            f"{[(f.check_id, f.severity) for f in res.failures if f.severity in ('fail','error')]}")
    else:
        assert not res.passed, f"{entry.id} expected INVALID but passed"
        got = {f.check_id for f in res.failures}
        for c in entry.expected_checks:
            assert c in got, f"{entry.id}: expected check {c!r} in {got}"
