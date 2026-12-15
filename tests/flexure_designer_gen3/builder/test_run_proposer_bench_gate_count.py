"""Phase 3a: second, informational manufacturability count via the full gate.

`_count_gate_manufacturable` mirrors `_count_manufacturable`'s record filtering
(verified + audit-valid) but decides via `gate_manufacturability(...).passed`
instead of the 0-fusing-gaps proxy. It is persisted ALONGSIDE the proxy so the
gate vs proxy can be compared on real runs before Phase 3b flips authority.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO / "src"))
sys.path.insert(0, str(_REPO / "scripts"))

import flexure_designer_gen3.builder  # noqa: F401,E402 — registers modules
import run_proposer_bench as bench  # noqa: E402


@dataclass
class _FakeVR:
    """Minimal stand-in for a VerifyRecord (the counter uses getattr + .tree_dict)."""

    tree_dict: dict
    tier: str = "verified"
    badge: str = "audit-valid"


def _guide_tree_dict() -> dict:
    """A full versioned tree dict whose comp PASSES the wire_edm gate.

    A single parallel-guide leaf — a known gate-passing mechanism — encoded the
    same way the pipeline stores trees ({"version":1,"tree":{...}}) so the
    counter can expand it via tree_from_dict.
    """
    from flexure_designer_gen3.builder.tree import Leaf, tree_to_dict  # noqa: PLC0415

    leaf = Leaf(kind="guide", params={"blade_len_mm": 30.0, "blade_t_mm": 1.0, "span_mm": 20.0})
    return tree_to_dict(leaf)


def _p11_tree_dict() -> dict:
    """The saved p11 winner — a full versioned tree dict that FAILS the gate."""
    path = _REPO / "docs/experiments/artifacts/proposer-gym-fixtures/p11_2dof_mirrored_winner.json"
    return json.loads(path.read_text())


def test_gate_passes_helper_on_known_good_and_p11():
    """The per-comp gate check: parallel_guide example passes, p11 fails."""
    from flexure_designer_gen3.builder.examples import get_example  # noqa: PLC0415
    from flexure_designer_gen3.builder.tree import (  # noqa: PLC0415
        tree_from_dict,
        expand_tree,
    )

    pg = get_example("parallel_guide")
    p11 = expand_tree(tree_from_dict(_p11_tree_dict()))

    assert bench._gate_passes(pg) is True
    assert bench._gate_passes(p11) is False


def test_count_gate_manufacturable_tallies_only_passing_verified():
    """Mixed list: one gate-passing + one gate-failing verified record → count 1."""
    records = [
        _FakeVR(tree_dict=_guide_tree_dict()),
        _FakeVR(tree_dict=_p11_tree_dict()),
    ]
    assert bench._count_gate_manufacturable(records) == 1


def test_count_gate_manufacturable_skips_unverified_records():
    """Records that are not verified+audit-valid are not counted (same gating)."""
    records = [
        _FakeVR(tree_dict=_guide_tree_dict(), tier="verify_failed"),
        _FakeVR(tree_dict=_guide_tree_dict(), badge="audit-failed"),
    ]
    assert bench._count_gate_manufacturable(records) == 0
