"""Template-constrained compact generation engine (Q-COMPACT-GRAMMAR option E)."""
from __future__ import annotations

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
from flexure_designer_gen3.builder.template_generate import (
    generate_compact, list_templates,
)


def test_registry_has_compound():
    assert "compound_parallelogram" in list_templates()


def test_generate_compact_returns_ranked_verified_guides():
    cands = generate_compact(target_ratio=1.0, budget=24, seed=1)
    assert cands, "expected at least one audit-valid on-ratio compact candidate"
    # every returned candidate must be audit-valid, on-ratio, and compact
    for c in cands:
        assert c.badge == "audit-valid" and c.converged
        assert abs(abs(c.signed_ratio) - 1.0) <= 0.02
        assert c.aspect is not None and c.aspect <= 2.0
    # ranked best-first (ascending score)
    scores = [c.score for c in cands]
    assert scores == sorted(scores)
    # the best one should have small parasitic (sub-micron) — it's a real guide
    assert abs(cands[0].parasitic_mm) < 1e-3


# --- contract hardening (reviewer template-engine-nrrr F2 + F3) ---

def test_wrong_sign_candidate_rejected():
    from flexure_designer_gen3.builder.template_generate import Candidate, _score
    # an inverted (-1.0) mechanism must NOT satisfy a 'same'-sign 1:1 guide request
    inv = Candidate(template="x", params={}, badge="audit-valid", converged=True,
                    signed_ratio=-1.0, parasitic_mm=1e-9, aspect=1.2, wraps_output=True,
                    bbox_w_mm=40, bbox_h_mm=40)
    assert _score(inv, 1.0, 0.02, 2.0, "same", None) is None
    # same magnitude, correct sign -> accepted
    pos = Candidate(template="x", params={}, badge="audit-valid", converged=True,
                    signed_ratio=1.0, parasitic_mm=1e-9, aspect=1.2, wraps_output=True,
                    bbox_w_mm=40, bbox_h_mm=40)
    assert _score(pos, 1.0, 0.02, 2.0, "same", None) is not None
    # 'either' accepts the inverted one
    assert _score(inv, 1.0, 0.02, 2.0, "either", None) is not None


def test_envelope_fit_gate():
    from flexure_designer_gen3.builder.template_generate import Candidate, _score
    big = Candidate(template="x", params={}, badge="audit-valid", converged=True,
                    signed_ratio=1.0, parasitic_mm=1e-9, aspect=1.2, wraps_output=True,
                    bbox_w_mm=120, bbox_h_mm=40)
    # exceeds an 80x80 envelope -> rejected
    assert _score(big, 1.0, 0.02, 2.0, "same", (80.0, 80.0)) is None
    # fits -> accepted
    assert _score(big, 1.0, 0.02, 2.0, "same", (130.0, 80.0)) is not None


def test_generate_compact_respects_envelope():
    cands = generate_compact(target_ratio=1.0, budget=24, seed=2, envelope_mm=(70.0, 70.0))
    for c in cands:
        assert c.bbox_w_mm <= 70.0 and c.bbox_h_mm <= 70.0


def test_local_refinement_improves_or_holds_best():
    base = generate_compact(target_ratio=1.0, budget=18, seed=8, refine=0)
    ref = generate_compact(target_ratio=1.0, budget=18, seed=8, refine=2)
    assert base and ref
    # refinement may only improve (lower score) the best, never worsen it
    assert ref[0].score <= base[0].score + 1e-9


def test_reducer_100_to_1_is_reachable_relative_tolerance():
    # reviewer F1: absolute ratio_tol rejected the 100:1 reducer (measured ~100.8);
    # relative tolerance must accept it. Must return >=1 compact_reducer candidate.
    cands = generate_compact(target_ratio=100.0, budget=18, seed=0, refine=0)
    red = [c for c in cands if c.template == "compact_reducer"]
    assert red, "expected >=1 compact_reducer candidate for target_ratio=100"
    for c in red:
        assert abs(abs(c.signed_ratio) - 100.0) / 100.0 <= 0.02  # within 2%
