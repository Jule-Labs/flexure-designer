from __future__ import annotations

import pytest

from flexure_designer_gen3.architecture import (
    COMPOSITE_FAMILIES,
    PRIMITIVE_FAMILIES,
    compatible_primitives,
    validate_candidate,
)
from flexure_designer_gen3.families import (
    build_composite_candidate,
    build_primitive_candidate,
    swap_primitive_in_slot,
)
from flexure_designer_gen3.schemas import sample_default_params


@pytest.mark.parametrize("family", sorted(PRIMITIVE_FAMILIES))
def test_primitive_factory_outputs_valid_candidate(family):
    params = sample_default_params(family)
    candidate = build_primitive_candidate(family, params)
    validate_candidate(candidate)
    assert candidate.family_id == family
    assert len(candidate.flexures) >= 1
    assert any(b.role == "mount" for b in candidate.bodies)
    assert any(b.role == "output" for b in candidate.bodies)


@pytest.mark.parametrize("family_id", sorted(COMPOSITE_FAMILIES))
def test_composite_factory_outputs_valid_candidate(family_id):
    # Day 81 Q49 (b): parallel_guide requires a spec for layout (motion_axis
    # is read from spec.motion_transforms[0].input_dof). Pass parallel_guide_v0
    # spec for that family.
    # Day 90: bridge_amplifier likewise requires a spec — the layout
    # validates the spec has perpendicular input/output DOFs.
    # Day 93: scott_russell requires a spec for the same reason.
    if family_id == "parallel_guide":
        from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec
        candidate = build_composite_candidate(family_id, spec=parallel_guide_v0_spec())
    elif family_id == "bridge_amplifier":
        from flexure_designer_gen3.bridge_amplifier_v0 import bridge_amplifier_v0_spec
        candidate = build_composite_candidate(family_id, spec=bridge_amplifier_v0_spec())
    elif family_id == "scott_russell":
        from flexure_designer_gen3.scott_russell_v0 import scott_russell_v0_spec
        candidate = build_composite_candidate(family_id, spec=scott_russell_v0_spec())
    else:
        candidate = build_composite_candidate(family_id)
    validate_candidate(candidate)
    assert candidate.family_id == family_id
    assert any(b.role == "mount" for b in candidate.bodies)
    assert any(b.role == "output" for b in candidate.bodies)
    # compound_only and compound_parallelogram are single-stage families that
    # produce no carrier body (the single compound_parallelogram primitive
    # connects mount → input → output directly). All other composite families
    # are multi-stage and must have at least one carrier.
    _single_stage_families = {"compound_only", "compound_parallelogram"}
    if family_id not in _single_stage_families:
        # composite families >1 stage have at least one carrier
        assert any(b.role == "carrier" for b in candidate.bodies)
        assert len(candidate.flexures) >= 2


def test_lever_then_compound_has_lever_first():
    candidate = build_composite_candidate("lever_then_compound")
    families = [edge.family for edge in candidate.flexures]
    assert families[0] == "lever"
    assert families[1] in {"compound_parallelogram", "folded_beam"}


def test_lever_then_lever_has_two_levers():
    candidate = build_composite_candidate("lever_then_lever")
    families = [edge.family for edge in candidate.flexures]
    assert families.count("lever") == 2


def test_stacked_compound_has_two_translational():
    candidate = build_composite_candidate("stacked_compound")
    families = [edge.family for edge in candidate.flexures]
    # Two main stages + mount_anchor (parallel_blade)
    assert families[0] in {"compound_parallelogram", "folded_beam", "double_compound"}
    assert families[1] in {"compound_parallelogram", "folded_beam", "double_compound"}
    assert families[2] == "parallel_blade"  # mount_anchor
    assert len(families) == 3


def test_compatible_primitives_translational():
    compat = compatible_primitives("compound_parallelogram")
    assert "folded_beam" in compat
    assert "lever" not in compat


def test_compatible_primitives_rotational():
    compat = compatible_primitives("lever")
    assert compat == frozenset({"lever"})


def test_swap_primitive_replaces_only_target_edge():
    candidate = build_composite_candidate("stacked_compound")
    swapped = swap_primitive_in_slot(
        candidate, slot_index=1, new_family="folded_beam"
    )
    assert swapped.flexures[1].family == "folded_beam"
    assert swapped.flexures[0].family == candidate.flexures[0].family


def test_swap_primitive_rejects_incompatible():
    candidate = build_composite_candidate("stacked_compound")
    with pytest.raises(ValueError, match="incompatible"):
        swap_primitive_in_slot(candidate, slot_index=1, new_family="lever")


def test_compound_parallelogram_mount_anchor_gap_survives_null_reload(tmp_path):
    """Gap-policy regression pin (Finding 4, M4.1 reviewer packet 2026-05-13).

    A compound_parallelogram archive written with genome_active_params: null
    on mount_anchor (a pre-Day-98 archive) must have its mount_anchor
    genome_active_params restored to () by _load_architecture_candidate via
    _CANONICAL_GAP_POLICY. Without the policy entry, the loader would leave
    genome_active_params=None, silently re-enabling mutation of the frozen
    rigid coupler on the next search run.
    """
    import json
    from dataclasses import asdict

    from flexure_designer_gen3.compound_parallelogram_v0 import (
        compound_parallelogram_v0_spec,
    )
    from flexure_designer_gen3.search import _load_architecture_candidate

    spec = compound_parallelogram_v0_spec()
    candidate0 = build_composite_candidate("compound_parallelogram", spec=spec)

    # Confirm the factory sets genome_active_params=() on mount_anchor.
    mount_anchor_fresh = next(
        f for f in candidate0.flexures if f.name == "mount_anchor"
    )
    assert mount_anchor_fresh.genome_active_params == (), (
        f"fresh compound_parallelogram mount_anchor should have "
        f"genome_active_params=(), got {mount_anchor_fresh.genome_active_params!r}"
    )

    # Simulate a pre-Day-98 archive: persist with genome_active_params=null
    # on mount_anchor (other edges serialized normally).
    flexures_payload = []
    for f in candidate0.flexures:
        f_dict = asdict(f)
        if f.name == "mount_anchor":
            # Inject null as if written by an old serializer.
            f_dict["genome_active_params"] = None
        flexures_payload.append(f_dict)

    arch_payload = {
        "family_id": candidate0.family_id,
        "bodies": [asdict(b) for b in candidate0.bodies],
        "flexures": flexures_payload,
        "symmetry": candidate0.symmetry,
        "global_params": dict(candidate0.global_params),
    }
    arch_path = tmp_path / "architecture.json"
    arch_path.write_text(json.dumps(arch_payload))

    # Load: _load_architecture_candidate must re-apply the gap policy.
    candidate1 = _load_architecture_candidate(arch_path)
    mount_anchor_loaded = next(
        f for f in candidate1.flexures if f.name == "mount_anchor"
    )
    assert mount_anchor_loaded.genome_active_params == (), (
        f"after reload of null-genome_active_params archive, mount_anchor "
        f"genome_active_params should be () (restored by _CANONICAL_GAP_POLICY), "
        f"got {mount_anchor_loaded.genome_active_params!r}"
    )


def test_compound_only_passes_triage_against_wli_v0():
    """Post-rebuild: compound_only must have an 'input' body that triage's connectivity check accepts."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.triage import triage, TriageVerdict
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    candidate = build_composite_candidate("compound_only")
    # Must have an input body (the broken old version did not)
    assert any(b.name == "input" for b in candidate.bodies), "compound_only must have an input body"
    # Compile + triage
    spec = wli_v0_spec()
    compiled = compile_candidate(spec, candidate)
    result = triage(spec, compiled)
    # Should ACCEPT (or at worst REJECT for a non-disconnected reason like high stress)
    if result.verdict == TriageVerdict.REJECT:
        assert "disconnected" not in result.reason.lower(), \
            f"compound_only still disconnected: {result.reason}"
        assert "no load path" not in result.reason.lower(), \
            f"compound_only still has no load path: {result.reason}"


def test_canonical_mirror_policy_records_compound_parallelogram_pair():
    """The compound_parallelogram canonical-mirror policy must declare the
    bilateral mirror pair so pre-attribute archives regenerate the mirror
    edge from the primary when mirror_of is absent on legacy disk forms.
    """
    from flexure_designer_gen3.families import (
        _CANONICAL_MIRROR_POLICY,
        get_canonical_mirror_pairs,
    )
    pairs = get_canonical_mirror_pairs("compound_parallelogram")
    assert ("mount_anchor_compliant_left", "mount_anchor_compliant_right") in pairs


def test_canonical_mirror_policy_unknown_family_returns_empty():
    from flexure_designer_gen3.families import get_canonical_mirror_pairs
    assert get_canonical_mirror_pairs("does_not_exist") == ()


def test_canonical_gap_policy_unchanged_back_compat():
    """The existing flat _CANONICAL_GAP_POLICY entries must keep their
    shape and resolve unchanged under get_canonical_genome_active_params.
    Adding _CANONICAL_MIRROR_POLICY as a sibling must NOT introduce a
    nested key on the existing flat lookup."""
    from flexure_designer_gen3.families import (
        _CANONICAL_GAP_POLICY,
        get_canonical_genome_active_params,
    )
    # Spot-check three existing flat entries.
    assert get_canonical_genome_active_params("lever_then_lever", "mount_anchor") == ()
    assert get_canonical_genome_active_params("parallel_guide", "mount_anchor") == ()
    assert get_canonical_genome_active_params("compound_parallelogram", "mount_anchor") == ()
    # The new Option B v0b edges also resolve correctly under the flat policy.
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_compliant_left"
    ) == ("blade_thickness_mm", "n_blade_pairs")
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_compliant_right"
    ) == ()
    # _CANONICAL_GAP_POLICY values are still flat dicts (no "mirror_pair" key).
    pol = _CANONICAL_GAP_POLICY["compound_parallelogram"]
    assert all(isinstance(v, tuple) for v in pol.values()), \
        "_CANONICAL_GAP_POLICY values must stay tuple[str, ...] (flat shape)"


def test_legacy_v0b_archive_reload_stamps_mirror_of_from_canonical_policy(tmp_path):
    """Pin: when a legacy archive carries the new v0b edge names but lacks
    the post-Option-B `mirror_of` attribute, _load_architecture_candidate
    must stamp `mirror_of` using get_canonical_mirror_pairs(
    "compound_parallelogram") BEFORE _apply_mirror_copy runs. Otherwise
    the mirror clone is silently skipped.

    Use distinct primary (0.4) and mirror (2.0) values to verify clone.
    """
    import json
    from flexure_designer_gen3.search import _load_architecture_candidate

    arch = {
        "family_id": "compound_parallelogram",
        "bodies": [
            {"name": "mount", "role": "mount", "region_hint": None},
            {"name": "junction_left", "role": "grounded_reaction", "region_hint": None},
            {"name": "junction_right", "role": "grounded_reaction", "region_hint": None},
            {"name": "input", "role": "input", "region_hint": None},
            {"name": "output", "role": "output", "region_hint": None},
        ],
        "flexures": [
            {
                "name": "mount_anchor_compliant_left",
                "source": "junction_left", "target": "input",
                "family": "parallel_blade",
                "params": {
                    "blade_thickness_mm": 0.4, "blade_length_mm": 25.0,
                    "n_blade_pairs": 2, "blade_spacing_mm": 4.0,
                },
                "genome_active_params": ["blade_thickness_mm", "n_blade_pairs"],
                # No mirror_of — legacy on-disk form.
            },
            {
                "name": "mount_anchor_compliant_right",
                "source": "junction_right", "target": "input",
                "family": "parallel_blade",
                "params": {
                    "blade_thickness_mm": 2.0, "blade_length_mm": 25.0,
                    "n_blade_pairs": 5, "blade_spacing_mm": 4.0,
                },
                "genome_active_params": [],
                # No mirror_of — legacy on-disk form.
            },
        ],
        "symmetry": "x",
        "global_params": {},
    }
    arch_path = tmp_path / "architecture.json"
    arch_path.write_text(json.dumps(arch))
    candidate = _load_architecture_candidate(arch_path)

    right = next(e for e in candidate.flexures if e.name == "mount_anchor_compliant_right")
    # After load + canonical-policy stamping + _apply_mirror_copy:
    # - mirror_of is now "mount_anchor_compliant_left"
    # - blade_thickness_mm is cloned from primary (0.4, NOT the legacy 2.0)
    # - n_blade_pairs is cloned from primary (2, NOT the legacy 5)
    assert right.mirror_of == "mount_anchor_compliant_left", (
        "_load_architecture_candidate must stamp mirror_of from "
        "_CANONICAL_MIRROR_POLICY for legacy archives lacking the field"
    )
    assert right.params["blade_thickness_mm"] == 0.4, (
        "post-load mirror params must match the primary, not the persisted legacy value"
    )
    assert right.params["n_blade_pairs"] == 2, (
        "post-load mirror n_blade_pairs must match the primary"
    )


def test_compound_parallelogram_v0b_canonical_policy_lookups_complete():
    """C3 sanity confirmation: every Option B-v0b edge resolves via the
    flat canonical-gap policy lookup helper, and the bilateral mirror
    pair resolves via the sibling canonical-mirror policy lookup helper.

    If A7's policy edits regressed during C2's factory work (e.g., the
    flat dict was accidentally restructured into a nested shape), this
    test catches it. Otherwise C3 is a no-op pass — the policy tables
    are already populated; we're just confirming they survive.
    """
    from flexure_designer_gen3.families import (
        _CANONICAL_GAP_POLICY,
        get_canonical_genome_active_params,
        get_canonical_mirror_pairs,
    )
    # Flat canonical-gap policy (extended by Task A7) exposes all four
    # v0b mount_anchor edges.
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_rigid_left"
    ) == ()
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_rigid_right"
    ) == ()
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_compliant_left"
    ) == ("blade_thickness_mm", "n_blade_pairs")
    assert get_canonical_genome_active_params(
        "compound_parallelogram", "mount_anchor_compliant_right"
    ) == ()  # frozen mirror; primary copy via _CANONICAL_MIRROR_POLICY
    # Sibling canonical-mirror policy (Task A7) exposes the bilateral pair.
    assert ("mount_anchor_compliant_left", "mount_anchor_compliant_right") in (
        get_canonical_mirror_pairs("compound_parallelogram")
    )
    # Flat-shape preservation: every value must be a tuple (not a dict
    # with nested "edges" or "mirror_pair" keys).
    pol = _CANONICAL_GAP_POLICY["compound_parallelogram"]
    assert all(isinstance(v, tuple) for v in pol.values()), (
        "_CANONICAL_GAP_POLICY values must stay tuple[str, ...] (flat shape); "
        "mirror metadata belongs in the sibling _CANONICAL_MIRROR_POLICY"
    )
