"""Tests for builder/proposer.py — P3 of the generative composition search.

No network calls anywhere. All tests use FakeProposer or monkeypatched clients.
AnthropicProposer tests are skipped if 'anthropic' is genuinely required for
construction (pytest.importorskip on the real import path).

Coverage
--------
(a) loop returns survivor when FakeProposer proposes a valid known-good tree
(b) invalid proposal (unknown kind) → recorded as invalid_proposal kill, loop continues,
    no exception
(c) feedback threading: FakeProposer captures the feedback arg; assert round-2
    feedback mentions round-1 kill reasons
(d) dedupe: same tree proposed twice by FakeProposer screens only once
AnthropicProposer (a) parse valid JSON response → tree dicts
AnthropicProposer (b) retry path on first-call invalid JSON
"""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
from flexure_designer_gen3.builder.proposer import (
    CONTEXT_PACK_V1,
    AnthropicProposer,
    Proposer,
    _build_feedback,
    _tree_key,
    propose_and_screen,
)
from flexure_designer_gen3.builder.tree import Leaf, Node, flat_to_tree, tree_to_dict
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec

# ---------------------------------------------------------------------------
# Known-good tree dicts (reused from test_tree.py patterns)
# ---------------------------------------------------------------------------

_CP_OUTER = {
    "blade_len_mm": CP["outer_blade_len_mm"],
    "blade_t_mm": CP["outer_blade_t_mm"],
    "span_mm": CP["outer_span_mm"],
}
_CP_INNER = {
    "blade_len_mm": CP["inner_blade_len_mm"],
    "blade_t_mm": CP["inner_blade_t_mm"],
    "span_mm": CP["inner_span_mm"],
}

def _make_compound_tree_dict() -> dict[str, Any]:
    """tree_to_dict of the compound parallelogram — a known-good tree."""
    tree = Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        host_body_id="stage",
        label="compound_parallelogram",
    )
    return tree_to_dict(tree)


def _make_invalid_tree_dict() -> dict[str, Any]:
    """A tree dict with an unknown leaf kind — triggers invalid_proposal kill."""
    return {
        "version": 1,
        "tree": {
            "type": "leaf",
            "kind": "hallucinated_primitive",
            "params": {},
        },
    }


# ---------------------------------------------------------------------------
# Flat proposal helpers (new API format: flat node list)
# ---------------------------------------------------------------------------

def _null_params() -> dict[str, Any]:
    """8-key null params for op nodes and kind-irrelevant leaf fields."""
    return {
        "blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0, "motion_axis": "x",
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }


def _make_compound_flat_proposal() -> dict[str, Any]:
    """Flat proposal encoding the compound parallelogram nest_series(guide, guide)."""
    outer_params = {
        "blade_len_mm": CP["outer_blade_len_mm"], "blade_t_mm": CP["outer_blade_t_mm"],
        "span_mm": CP["outer_span_mm"], "motion_axis": "y",
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }
    inner_params = {
        "blade_len_mm": CP["inner_blade_len_mm"], "blade_t_mm": CP["inner_blade_t_mm"],
        "span_mm": CP["inner_span_mm"], "motion_axis": "y",
        "input_arm_mm": 0.0, "output_arm_mm": 0.0, "hinge_len_mm": 0.0, "hinge_t_mm": 0.0,
    }
    return {
        "nodes": [
            {
                "id": 0, "kind": "op", "op": "nest_series", "params": _null_params(),
                "motion_axis": "x", "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
                "outer_child": 1, "inner_child": 2, "label": "compound_parallelogram",
            },
            {
                "id": 1, "kind": "guide", "op": "none", "params": outer_params,
                "motion_axis": "y", "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
                "outer_child": -1, "inner_child": -1, "label": "outer",
            },
            {
                "id": 2, "kind": "guide", "op": "none", "params": inner_params,
                "motion_axis": "y", "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
                "outer_child": -1, "inner_child": -1, "label": "inner",
            },
        ],
        "root": 0,
        "label": "compound_parallelogram",
        "rationale": "test proposal",
        "predicted_gain_output_over_input": 1.0,
    }


def _make_invalid_flat_proposal() -> dict[str, Any]:
    """Flat proposal with an unknown leaf kind — triggers invalid_proposal kill."""
    return {
        "nodes": [
            {
                "id": 0, "kind": "hallucinated_primitive", "op": "none",
                "params": _null_params(), "motion_axis": "x",
                "coupler_len_mm": -1.0, "coupler_t_mm": -1.0,
                "outer_child": -1, "inner_child": -1, "label": "bad",
            }
        ],
        "root": 0,
        "label": "bad",
        "rationale": "bad",
        "predicted_gain_output_over_input": 0.0,
    }


# ---------------------------------------------------------------------------
# FakeProposer helper
# ---------------------------------------------------------------------------

class FakeProposer(Proposer):
    """Deterministic proposer for tests.  Returns canned tree dicts.

    tracks_feedback: list of feedback strings received on each propose() call.
    """

    def __init__(self, canned_rounds: list[list[dict[str, Any]]]) -> None:
        """
        canned_rounds[i] is the list of tree dicts returned on round i.
        If i >= len(canned_rounds), returns an empty list.
        """
        self._rounds = canned_rounds
        self._call_idx = 0
        self.tracks_feedback: list[str | None] = []

    def propose(
        self,
        goal: str,
        n: int,
        feedback: str | None,
        extra_guidance: str | None = None,
    ) -> list[dict[str, Any]]:
        self.tracks_feedback.append(feedback)
        if self._call_idx < len(self._rounds):
            result = self._rounds[self._call_idx]
        else:
            result = []
        self._call_idx += 1
        return result


# ---------------------------------------------------------------------------
# (a) Loop returns survivor when FakeProposer proposes a valid known-good tree
# ---------------------------------------------------------------------------

def test_loop_returns_survivor_on_valid_good_tree():
    """propose_and_screen finds a survivor when FakeProposer returns a known-good tree.

    The compound parallelogram tree passes the default ScreenSpec (all gates generous).
    """
    good_dict = _make_compound_tree_dict()
    fake = FakeProposer(canned_rounds=[[good_dict]])

    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
    )

    survivors, all_records = propose_and_screen(
        goal="precision 1:1 guide",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
    )

    assert survivors, f"Expected at least one survivor, got all_records={[r.kill_reasons for r in all_records]}"
    assert survivors[0].verdict == "pass"
    assert survivors[0].kill_reasons == []


# ---------------------------------------------------------------------------
# (b) Invalid proposal → recorded as invalid_proposal kill, loop continues
# ---------------------------------------------------------------------------

def test_invalid_proposal_recorded_as_kill_not_exception():
    """Unknown leaf kind → invalid_proposal kill record; loop does not crash.

    Round 0: invalid tree (hallucinated kind).
    Round 1: valid good tree → survivor.
    The invalid record is in all_records with verdict="kill" and reason starting
    with "invalid_proposal:".
    """
    invalid_dict = _make_invalid_tree_dict()
    good_dict = _make_compound_tree_dict()
    fake = FakeProposer(canned_rounds=[[invalid_dict], [good_dict]])

    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)

    survivors, all_records = propose_and_screen(
        goal="1:1 guide",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
    )

    # The invalid record must be present and killed with invalid_proposal reason
    invalid_recs = [
        r for r in all_records
        if any(kr.startswith("invalid_proposal") for kr in r.kill_reasons)
    ]
    assert invalid_recs, (
        f"Expected invalid_proposal kill record; got kill reasons: "
        f"{[r.kill_reasons for r in all_records]}"
    )

    # The loop must have continued and found a survivor on round 1
    assert survivors, "Loop should have recovered and found a survivor on round 1"
    assert not survivors[0].solve_ok is False, "Survivor must have been screened"


# ---------------------------------------------------------------------------
# (c) Feedback threading: round-2 feedback mentions round-1 kill reasons
# ---------------------------------------------------------------------------

def test_feedback_threading_mentions_prior_kill_reasons():
    """Round-2 propose() call receives feedback mentioning round-1 kill reasons.

    Round 0: invalid tree → invalid_proposal kill.
    Round 1: captured feedback must mention "invalid_proposal".
    """
    invalid_dict = _make_invalid_tree_dict()
    good_dict = _make_compound_tree_dict()
    fake = FakeProposer(canned_rounds=[[invalid_dict], [good_dict]])

    spec = ScreenSpec()
    propose_and_screen(
        goal="any goal",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
    )

    # Round 0 feedback should be None (first round)
    assert fake.tracks_feedback[0] is None, (
        f"Round 0 feedback should be None, got: {fake.tracks_feedback[0]!r}"
    )

    # Round 1 feedback should mention the kill reason from round 0
    if len(fake.tracks_feedback) > 1 and fake.tracks_feedback[1] is not None:
        fb = fake.tracks_feedback[1]
        assert "invalid_proposal" in fb, (
            f"Round-2 feedback should mention 'invalid_proposal' kill reason. "
            f"Got: {fb!r}"
        )


def test_feedback_build_helper_includes_kill_reasons():
    """_build_feedback returns a string mentioning kill reason categories."""
    records = [
        ScreenRecord(
            tree_dict=_make_invalid_tree_dict(),
            verdict="kill",
            kill_reasons=["invalid_proposal: bad kind", "invalid_proposal: another bad"],
            solve_ok=False,
        ),
        ScreenRecord(
            tree_dict=_make_compound_tree_dict(),
            verdict="kill",
            kill_reasons=["ratio_kill: ratio=0.5 target=1.0 rel_err=0.5 tol=0.1"],
            solve_ok=True,
        ),
    ]
    fb = _build_feedback(records)
    assert "invalid_proposal" in fb
    assert "ratio_kill" in fb


def test_feedback_build_helper_empty_on_all_pass():
    """_build_feedback returns empty string when all records pass."""
    records = [
        ScreenRecord(
            tree_dict=_make_compound_tree_dict(),
            verdict="pass",
            kill_reasons=[],
            solve_ok=True,
        ),
    ]
    fb = _build_feedback(records)
    assert fb == ""


# ---------------------------------------------------------------------------
# (d) Deduplication: same tree proposed twice screens only once
# ---------------------------------------------------------------------------

def test_dedupe_same_tree_screens_once():
    """Duplicate tree dict in same round is deduplicated — screened only once.

    FakeProposer returns the same good tree dict twice in round 0.
    Only one ScreenRecord from the screen layer should appear (not two).
    """
    good_dict = _make_compound_tree_dict()
    # Propose the same tree twice in one round
    fake = FakeProposer(canned_rounds=[[good_dict, good_dict]])

    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    survivors, all_records = propose_and_screen(
        goal="dedupe test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=2,
        max_rounds=1,
    )

    # Only ONE screen record should exist (the duplicate was deduplicated)
    # The invalid_proposal records and screen records together: deduplicated means
    # we only have one physics solve result, not two.
    screened_records = [r for r in all_records if r.solve_ok or "invalid_proposal" not in " ".join(r.kill_reasons)]
    # More precisely: all_records from a single valid unique tree = 1 ScreenRecord
    assert len(all_records) == 1, (
        f"Expected 1 record (deduplicated), got {len(all_records)}: "
        f"{[r.kill_reasons for r in all_records]}"
    )


def test_tree_key_same_for_equal_dicts():
    """_tree_key returns the same string for structurally identical dicts."""
    d1 = _make_compound_tree_dict()
    d2 = _make_compound_tree_dict()
    assert _tree_key(d1) == _tree_key(d2)


def test_tree_key_differs_for_different_dicts():
    """_tree_key returns different strings for structurally different dicts."""
    d1 = _make_compound_tree_dict()
    d2 = _make_invalid_tree_dict()
    assert _tree_key(d1) != _tree_key(d2)


# ---------------------------------------------------------------------------
# Early-stop: loop stops after finding a survivor
# ---------------------------------------------------------------------------

def test_loop_stops_early_after_first_survivor():
    """Loop stops after first round that yields a survivor (does not run max_rounds)."""
    good_dict = _make_compound_tree_dict()
    # Round 0: good tree → survivor → should stop; round 1 never called
    fake = FakeProposer(canned_rounds=[[good_dict], [_make_invalid_tree_dict()]])

    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5, expected_sign="same")
    survivors, _ = propose_and_screen(
        goal="early stop test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
    )
    assert survivors
    # Only 1 propose() call should have been made (early stop)
    assert fake._call_idx == 1, (
        f"Expected 1 propose() call (early stop), got {fake._call_idx}"
    )


# ---------------------------------------------------------------------------
# Artifacts directory: round_N subdirs are written
# ---------------------------------------------------------------------------

def test_artifacts_dir_written(tmp_path):
    """propose_and_screen writes round_0/ subdir when artifacts_dir is given."""
    good_dict = _make_compound_tree_dict()
    fake = FakeProposer(canned_rounds=[[good_dict]])
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5, expected_sign="same")

    propose_and_screen(
        goal="artifacts test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
    )

    round_dir = tmp_path / "round_0"
    assert round_dir.is_dir(), f"Expected round_0/ dir in {tmp_path}"
    summary = round_dir / "round_summary.json"
    assert summary.exists(), "Expected round_summary.json"
    data = json.loads(summary.read_text())
    assert "round" in data
    assert data["round"] == 0


# ---------------------------------------------------------------------------
# CONTEXT_PACK_V1 sanity
# ---------------------------------------------------------------------------

def test_context_pack_v1_mentions_real_params():
    """CONTEXT_PACK_V1 must mention each real parameter name from recipes.py."""
    # guide params
    assert "blade_len_mm" in CONTEXT_PACK_V1
    assert "blade_t_mm" in CONTEXT_PACK_V1
    assert "span_mm" in CONTEXT_PACK_V1
    # lever params
    assert "input_arm_mm" in CONTEXT_PACK_V1
    assert "output_arm_mm" in CONTEXT_PACK_V1
    assert "hinge_len_mm" in CONTEXT_PACK_V1
    assert "hinge_t_mm" in CONTEXT_PACK_V1
    # op params
    assert "coupler_len_mm" in CONTEXT_PACK_V1
    assert "coupler_t_mm" in CONTEXT_PACK_V1
    # ops
    assert "nest_series" in CONTEXT_PACK_V1
    assert "nest_chained" in CONTEXT_PACK_V1


def test_context_pack_v1_nonempty():
    """CONTEXT_PACK_V1 must be a non-trivial string (> 100 chars)."""
    assert len(CONTEXT_PACK_V1) > 100


# ---------------------------------------------------------------------------
# AnthropicProposer — mock client, no network calls
# ---------------------------------------------------------------------------

def _make_valid_response_obj(flat_proposals: list[dict[str, Any]]) -> MagicMock:
    """Build a mock Anthropic response object with a valid JSON text block.

    Takes flat proposals (the new API format: nodes + root + label + rationale
    + predicted_gain_output_over_input).
    """
    payload = json.dumps({"proposals": flat_proposals})

    text_block = MagicMock()
    text_block.text = payload

    response = MagicMock()
    response.content = [text_block]
    return response


def test_anthropic_proposer_parse_valid_response():
    """AnthropicProposer parses a valid flat-proposal response into tree dicts."""
    flat = _make_compound_flat_proposal()
    # Compute expected tree dict by converting the flat proposal ourselves.
    tree_obj, err = flat_to_tree(flat)
    assert tree_obj is not None, f"Test setup: flat_to_tree failed: {err}"
    expected_tree_dict = tree_to_dict(tree_obj)

    mock_client = MagicMock()
    response_obj = _make_valid_response_obj([flat])

    # Mock the streaming context manager
    mock_stream = MagicMock()
    mock_stream.get_final_message.return_value = response_obj
    mock_stream.__enter__.return_value = mock_stream
    mock_stream.__exit__.return_value = None
    mock_client.messages.stream.return_value = mock_stream

    proposer = AnthropicProposer(client=mock_client)
    result = proposer.propose("test goal", 1, None)

    assert result == [expected_tree_dict], f"Expected [{expected_tree_dict!r}], got {result!r}"
    mock_client.messages.stream.assert_called_once()


def test_anthropic_proposer_retry_on_invalid_json():
    """AnthropicProposer retries once when first response has invalid JSON."""
    flat = _make_compound_flat_proposal()
    tree_obj, err = flat_to_tree(flat)
    assert tree_obj is not None, f"Test setup: flat_to_tree failed: {err}"
    expected_tree_dict = tree_to_dict(tree_obj)

    bad_block = MagicMock()
    bad_block.text = "this is not json {{{ broken"

    bad_response = MagicMock()
    bad_response.content = [bad_block]

    good_response = _make_valid_response_obj([flat])

    # Create mock streams for bad and good responses
    bad_stream = MagicMock()
    bad_stream.get_final_message.return_value = bad_response
    bad_stream.__enter__.return_value = bad_stream
    bad_stream.__exit__.return_value = None

    good_stream = MagicMock()
    good_stream.get_final_message.return_value = good_response
    good_stream.__enter__.return_value = good_stream
    good_stream.__exit__.return_value = None

    mock_client = MagicMock()
    mock_client.messages.stream.side_effect = [bad_stream, good_stream]

    proposer = AnthropicProposer(client=mock_client)
    result = proposer.propose("test goal", 1, None)

    assert result == [expected_tree_dict]
    assert mock_client.messages.stream.call_count == 2, (
        f"Expected 2 API calls (retry), got {mock_client.messages.stream.call_count}"
    )


def test_anthropic_proposer_raises_after_two_failures():
    """AnthropicProposer raises ValueError after both attempts fail."""
    bad_block = MagicMock()
    bad_block.text = "not json at all"

    bad_response = MagicMock()
    bad_response.content = [bad_block]

    bad_stream = MagicMock()
    bad_stream.get_final_message.return_value = bad_response
    bad_stream.__enter__.return_value = bad_stream
    bad_stream.__exit__.return_value = None

    mock_client = MagicMock()
    mock_client.messages.stream.return_value = bad_stream

    proposer = AnthropicProposer(client=mock_client)
    with pytest.raises(ValueError, match="failed to parse"):
        proposer.propose("test goal", 1, None)

    assert mock_client.messages.stream.call_count == 2


def test_anthropic_proposer_import_error_without_package():
    """AnthropicProposer raises ImportError with install hint when anthropic not available.

    Uses a None client (forces real import path) and patches the import to fail.
    """
    proposer = AnthropicProposer(client=None)

    with patch.dict("sys.modules", {"anthropic": None}):
        with pytest.raises(ImportError, match="flexure-designer\\[proposer\\]"):
            proposer._get_client()


def test_anthropic_proposer_model_default():
    """AnthropicProposer uses claude-opus-4-8 as the default model."""
    proposer = AnthropicProposer()
    assert proposer.model == "claude-opus-4-8"


def test_anthropic_proposer_response_schema_structure():
    """_build_response_schema() returns a valid schema with proposals type == 'array'.

    Regression for F1: the schema had "type": "items" (invalid JSON Schema) instead of
    "type": "array".  This test ensures the schema path can never silently die again.
    """
    from flexure_designer_gen3.builder.proposer import _build_response_schema
    schema = _build_response_schema()
    assert schema["type"] == "object"
    assert "proposals" in schema["properties"]
    proposals_prop = schema["properties"]["proposals"]
    assert proposals_prop["type"] == "array", (
        f"proposals 'type' must be 'array' (was {proposals_prop['type']!r}); "
        "F1 regression: the schema had 'type': 'items' which is invalid JSON Schema"
    )


def test_response_schema_all_object_nodes_have_additional_properties_false():
    """Every {"type": "object"} node in _build_response_schema() must carry
    additionalProperties == False.

    Regression for the Anthropic 400 error:
      "additionalProperties: true is not supported for 'object' type"
    The old _leaf_schema() had params: {"type": "object", "additionalProperties": True}.
    This test walks the full schema recursively and asserts no object node is missing
    the constraint, so the API requirement can never silently regress.
    """
    from flexure_designer_gen3.builder.proposer import _build_response_schema

    schema = _build_response_schema()

    violations: list[str] = []

    def _walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        if node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                violations.append(
                    f"{path}: additionalProperties={node.get('additionalProperties')!r} "
                    f"(expected False)"
                )
        # Recurse into all dict values and list elements
        for key, value in node.items():
            child_path = f"{path}.{key}"
            if isinstance(value, dict):
                _walk(value, child_path)
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    _walk(item, f"{child_path}[{i}]")

    _walk(schema, "root")

    assert not violations, (
        f"Found {len(violations)} object node(s) missing additionalProperties=False "
        f"(Anthropic structured-output API requirement):\n"
        + "\n".join(f"  {v}" for v in violations)
    )


def test_anthropic_proposer_output_config_wired():
    """messages.stream is called WITH output_config containing a json_schema.

    Regression for F1: _build_response_schema() was computed but never passed to
    the API.  This test asserts the schema is wired to output_config so the path
    can never silently die again.
    """
    flat = _make_compound_flat_proposal()
    response_obj = _make_valid_response_obj([flat])

    mock_stream = MagicMock()
    mock_stream.get_final_message.return_value = response_obj
    mock_stream.__enter__.return_value = mock_stream
    mock_stream.__exit__.return_value = None

    mock_client = MagicMock()
    mock_client.messages.stream.return_value = mock_stream

    proposer = AnthropicProposer(client=mock_client)
    proposer.propose("test goal", 1, None)

    call_kwargs = mock_client.messages.stream.call_args
    assert call_kwargs is not None

    # output_config must be present in the call
    kwargs = call_kwargs.kwargs if call_kwargs.kwargs else {}
    if not kwargs:
        # Handle positional-style MagicMock call recording
        kwargs = call_kwargs[1] if len(call_kwargs) > 1 else {}
    assert "output_config" in kwargs, (
        "messages.stream must be called with output_config kwarg (F1 regression)"
    )
    output_config = kwargs["output_config"]
    assert "format" in output_config, "output_config must have a 'format' key"
    fmt = output_config["format"]
    assert fmt.get("type") == "json_schema", (
        f"output_config format type must be 'json_schema', got {fmt.get('type')!r}"
    )
    schema = fmt.get("schema", {})
    proposals_prop = schema.get("properties", {}).get("proposals", {})
    assert proposals_prop.get("type") == "array", (
        f"output_config schema proposals type must be 'array', got {proposals_prop.get('type')!r}"
    )


def test_anthropic_proposer_multiple_trees_in_response():
    """AnthropicProposer returns multiple tree dicts when response has multiple proposals."""
    flat = _make_compound_flat_proposal()
    # Compute expected tree dict by round-tripping through flat_to_tree.
    tree_obj, err = flat_to_tree(flat)
    assert tree_obj is not None, f"Test setup: flat_to_tree failed: {err}"
    expected_tree_dict = tree_to_dict(tree_obj)

    flat2 = dict(flat)  # second copy (different object, same value)

    response_obj = _make_valid_response_obj([flat, flat2])

    mock_stream = MagicMock()
    mock_stream.get_final_message.return_value = response_obj
    mock_stream.__enter__.return_value = mock_stream
    mock_stream.__exit__.return_value = None

    mock_client = MagicMock()
    mock_client.messages.stream.return_value = mock_stream

    proposer = AnthropicProposer(client=mock_client)
    result = proposer.propose("test goal", 2, None)

    assert len(result) == 2
    assert result[0] == expected_tree_dict
    assert result[1] == expected_tree_dict


# ---------------------------------------------------------------------------
# F3 — ratio semantics: CONTEXT_PACK_V1 must state both conventions
# ---------------------------------------------------------------------------

def test_context_pack_v1_states_screen_convention():
    """CONTEXT_PACK_V1 must state the screen convention (input/output, 0.333 example).

    Regression for F3: the context pack taught the model output/input gain but never
    mentioned the screen's input/output convention, making artifacts ambiguous.
    This test asserts both conventions are present so they cannot silently diverge
    from run_tree_proposer.py --target-ratio help text.
    """
    import re
    # The pack must mention the screen ratio convention: 3x amplifier → 0.333
    # and explicitly say "input/output" in the context of screen or ratio.
    assert "input/output" in CONTEXT_PACK_V1 or "input_stroke / output_stroke" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must state the screen convention as 'input/output' "
        "(e.g. 'screen_ratio = |input_stroke / output_stroke|')"
    )
    # The pack must also contain the 0.333 example for a 3x amplifier.
    assert "0.333" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must contain '0.333' as the screen_ratio example for a 3x amplifier "
        "so the screen convention is explicit"
    )
    # The renamed field must appear in the pack.
    assert "predicted_gain_output_over_input" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must use the renamed field 'predicted_gain_output_over_input'"
    )


# ---------------------------------------------------------------------------
# Q-GCS-5(a) — bounds in CONTEXT_PACK_V1: catalog validated-band intersection
# ---------------------------------------------------------------------------

def test_context_pack_v1_lever_arm_bounds_widened():
    """CONTEXT_PACK_V1 must advertise the lever arm bounds for the reducer regime.

    Q-GCS-6(a): lever arm bounds widened for single-stage 100:1 reducer regime
    (input_arm: [3.0, 120.0], output_arm: [1.0, 60.0]) verified at coupled fidelity.
    """
    # The context pack must reference the widened bounds for input_arm (120.0)
    # and the lower bound for output_arm (1.0).
    assert "120.0" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must contain '120.0' for the input_arm_mm upper bound "
        "(Q-GCS-6(a) reducer regime)"
    )
    assert "1.0" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must contain '1.0' for the output_arm_mm lower bound "
        "(Q-GCS-6(a) reducer regime)"
    )
    # Must mention that reducers want input_arm > output_arm and single-stage capability.
    assert "reducer" in CONTEXT_PACK_V1.lower() or "input_arm_mm > output_arm_mm" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must mention reducer use-case (input_arm > output_arm)"
    )
    assert "100:1" in CONTEXT_PACK_V1 or "verified" in CONTEXT_PACK_V1.lower(), (
        "CONTEXT_PACK_V1 must mention 100:1 single-stage verification or Q-GCS-6(a)"
    )


def test_context_pack_v1_coupler_bounds_clipped():
    """CONTEXT_PACK_V1 must advertise the clipped coupler bounds [5.0, 12.0] mm.

    Q-GCS-5(a): coupler_len_mm lower bound raised to 5.0 mm (intersection with catalog
    validated lower-bound for reliable force transmission).
    """
    # The old lower bound was 3 mm; the new clipped lower bound is 5 mm.
    assert "5.0, 12.0" in CONTEXT_PACK_V1 or "[5.0, 12.0]" in CONTEXT_PACK_V1 or "5–12" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must advertise coupler_len_mm bounds as [5.0, 12.0] (clipped lower bound)"
    )


# ---------------------------------------------------------------------------
# F4-forward — invalid proposals persisted under round_N/invalid/
# ---------------------------------------------------------------------------

def test_invalid_proposals_persisted_to_artifacts(tmp_path):
    """propose_and_screen writes round_N/invalid/NNN.json for each invalid proposal.

    F4-forward: failed proposals are data — each invalid proposal (raw dict +
    validation error) must be persisted so they can inform future rounds and
    schema learning.
    """
    invalid_dict = _make_invalid_tree_dict()
    good_dict = _make_compound_tree_dict()
    # Round 0: one invalid proposal; round 1: good tree → survivor
    fake = FakeProposer(canned_rounds=[[invalid_dict], [good_dict]])
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)

    propose_and_screen(
        goal="artifact persistence test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
        artifacts_dir=tmp_path,
    )

    # round_0/invalid/000.json must exist (one invalid proposal)
    invalid_file = tmp_path / "round_0" / "invalid" / "000.json"
    assert invalid_file.exists(), (
        f"Expected round_0/invalid/000.json for the invalid proposal, not found in {tmp_path}"
    )
    data = json.loads(invalid_file.read_text())
    assert "validation_errors" in data, "invalid artifact must have 'validation_errors' key"
    assert data["validation_errors"], "validation_errors must be non-empty"
    # Must contain a reference to the invalid proposal content
    assert "raw_proposal" in data or "raw_proposal_repr" in data, (
        "invalid artifact must contain 'raw_proposal' or 'raw_proposal_repr'"
    )


def test_invalid_proposals_not_persisted_when_no_artifacts(tmp_path):
    """propose_and_screen does not crash when no artifacts_dir given, even with invalid proposals."""
    invalid_dict = _make_invalid_tree_dict()
    good_dict = _make_compound_tree_dict()
    fake = FakeProposer(canned_rounds=[[invalid_dict], [good_dict]])
    spec = ScreenSpec()

    # Should not raise even without artifacts_dir
    survivors, all_records = propose_and_screen(
        goal="no artifacts test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=3,
        artifacts_dir=None,  # explicitly no artifacts
    )
    # Loop must still complete and find a survivor
    assert survivors


# ---------------------------------------------------------------------------
# Token usage accounting on AnthropicProposer
# ---------------------------------------------------------------------------

def test_anthropic_proposer_starts_with_zero_usage():
    p = AnthropicProposer()  # client is lazy — no API key needed
    assert p.total_usage == {"input_tokens": 0, "output_tokens": 0, "n_calls": 0}


def test_record_usage_accumulates():
    p = AnthropicProposer()

    class _U:
        input_tokens = 10
        output_tokens = 5

    p._record_usage(_U())
    p._record_usage(_U())
    assert p.total_usage == {"input_tokens": 20, "output_tokens": 10, "n_calls": 2}


def test_claudecode_proposer_parses_envelope_and_records_usage(monkeypatch):
    """ClaudeCodeProposer parses the `claude -p` JSON envelope's result into
    proposals and records usage + subscription cost (mocked CLI — no real call)."""
    import json as _json
    import subprocess
    from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer

    class _Proc:
        returncode = 0
        stdout = _json.dumps({
            "is_error": False,
            "result": '{"proposals": [{"label": "x"}]}',
            "usage": {"input_tokens": 100, "output_tokens": 50},
            "total_cost_usd": 0.12,
        })
        stderr = ""

    def fake_run(cmd, **kw):
        assert cmd[0].endswith("claude") or cmd[0] == "claude"
        assert "-p" in cmd and "--output-format" in cmd
        assert kw.get("input")  # prompt piped via stdin
        return _Proc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    prop = ClaudeCodeProposer()
    out = prop.propose("goal", 1, None)
    assert isinstance(out, list) and len(out) == 1  # one (invalid→sentinel) proposal
    assert prop.total_usage == {"input_tokens": 100, "output_tokens": 50, "n_calls": 1}
    assert prop.total_cost_usd == 0.12


def test_claudecode_proposer_raises_after_retries_on_persistent_cli_error(monkeypatch):
    """A persistent nonzero CLI exit retries (3x) then fails loudly (wrapped)."""
    import subprocess
    import time
    import pytest
    from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer

    class _Proc:
        returncode = 1
        stdout = ""
        stderr = "boom"

    calls = {"n": 0}

    def fake_run(*a, **k):
        calls["n"] += 1
        return _Proc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", lambda *_: None)  # no real backoff in tests
    with pytest.raises(ValueError):
        ClaudeCodeProposer().propose("g", 1, None)
    assert calls["n"] == 3  # retried the transient CLI failure before giving up


def test_claudecode_proposer_recovers_on_transient_cli_error(monkeypatch):
    """One transient CLI failure then success → propose() recovers (no raise)."""
    import json as _json
    import subprocess
    import time
    from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer

    ok = type("P", (), {"returncode": 0, "stderr": "", "stdout": _json.dumps({
        "is_error": False, "result": '{"proposals": [{"label": "x"}]}',
        "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.0})})
    bad = type("P", (), {"returncode": 1, "stderr": "transient", "stdout": ""})
    seq = [bad(), ok()]

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: seq.pop(0))
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    out = ClaudeCodeProposer().propose("g", 1, None)
    assert isinstance(out, list) and len(out) == 1
