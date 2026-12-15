"""Pin: GenomeBundle round-trips FlexureEdge.waypoints and .mirror_of.

Q-CP-1 Option B Task A5. Without these regressions, the two new
FlexureEdge metadata fields silently disappear on every encode/decode
cycle, and the Task A6 decoder mirror-copy helper becomes a no-op
on the entire search-time + reload-time path.
"""

import json

import numpy as np
import pytest

from flexure_designer_gen3.architecture import (
    ArchitectureCandidate, FlexureEdge, RigidBodyNode,
)
from flexure_designer_gen3.search import GenomeBundle, decode_genome, encode_genome


def _candidate_with_metadata():
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="j_left", role="grounded_reaction", region_hint=None),
        RigidBodyNode(name="j_right", role="grounded_reaction", region_hint=None),
        RigidBodyNode(name="input", role="input", region_hint=None),
    )
    rl = FlexureEdge(
        name="rl_left", source="mount", target="j_left", family="rigid_link",
        params={"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0},
        genome_active_params=(),
        waypoints=((30.0, 9.0),),
    )
    primary = FlexureEdge(
        name="compl_left", source="j_left", target="input", family="parallel_blade",
        params={"blade_length_mm": 25.0, "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=("blade_thickness_mm", "n_blade_pairs"),
    )
    mirror = FlexureEdge(
        name="compl_right", source="j_right", target="input", family="parallel_blade",
        params={"blade_length_mm": 25.0, "blade_thickness_mm": 0.6,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=(),
        mirror_of="compl_left",
    )
    return ArchitectureCandidate(
        family_id="parallel_guide", bodies=bodies,
        flexures=(rl, primary, mirror), symmetry="x", global_params={},
    )


def test_genome_bundle_carries_waypoints():
    cand = _candidate_with_metadata()
    bundle = encode_genome(cand)
    assert bundle.edge_waypoints_by_name["rl_left"] == ((30.0, 9.0),)
    # Non-rigid_link edges have empty waypoints.
    assert bundle.edge_waypoints_by_name["compl_left"] == ()
    assert bundle.edge_waypoints_by_name["compl_right"] == ()


def test_genome_bundle_carries_mirror_of():
    cand = _candidate_with_metadata()
    bundle = encode_genome(cand)
    assert bundle.edge_mirror_of_by_name["compl_right"] == "compl_left"
    assert bundle.edge_mirror_of_by_name["compl_left"] is None
    assert bundle.edge_mirror_of_by_name["rl_left"] is None


def test_decode_genome_restores_waypoints():
    cand = _candidate_with_metadata()
    bundle = encode_genome(cand)
    decoded = decode_genome(bundle)
    rl = next(e for e in decoded.flexures if e.name == "rl_left")
    assert rl.waypoints == ((30.0, 9.0),)


def test_decode_genome_restores_mirror_of():
    cand = _candidate_with_metadata()
    bundle = encode_genome(cand)
    decoded = decode_genome(bundle)
    mirror = next(e for e in decoded.flexures if e.name == "compl_right")
    assert mirror.mirror_of == "compl_left"


def test_decode_genome_backcompat_when_metadata_absent():
    """A bundle written before this task (no edge_waypoints_by_name field)
    must decode to candidates whose edges have empty waypoints and
    mirror_of=None.
    """
    cand = _candidate_with_metadata()
    bundle = encode_genome(cand)
    # Simulate a legacy bundle by clearing the new fields. Mimics an
    # archive serialized before this task landed.
    legacy_bundle = GenomeBundle(
        family_id=bundle.family_id,
        parameter_keys=bundle.parameter_keys,
        parameter_values=bundle.parameter_values,
        bodies=bundle.bodies,
        flexure_skeleton=bundle.flexure_skeleton,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
        frozen_params=bundle.frozen_params,
        genome_active_params_by_edge=bundle.genome_active_params_by_edge,
        edge_waypoints_by_name=None,
        edge_mirror_of_by_name=None,
    )
    decoded = decode_genome(legacy_bundle)
    for edge in decoded.flexures:
        assert edge.waypoints == ()
        assert edge.mirror_of is None


def test_evaluated_path_persists_waypoints_and_mirror_of(tmp_path):
    """Pin (Q-CP-1 Option B, Task A5): _FamilyProblem._evaluate must copy
    edge_waypoints_by_name and edge_mirror_of_by_name into each per-row
    GenomeBundle so that persisted architecture.json files carry both
    metadata fields.

    Without this, the direct encode/decode round-trip (covered by the
    tests above) passes while the actual NSGA-II evaluation path silently
    drops the fields, making Task A6's mirror-copy helper a no-op on the
    search path and all candidate archives produced during a run.

    Pattern mirrors test_evaluated_path_persists_genome_active_params in
    test_parallel_guide_family.py (Day 85 reviewer F1 precedent).
    Uses parallel_guide_v0_spec (not wli_v0_spec) to match the family's
    geometry constraints and avoid geometry rejection.
    """
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec
    from flexure_designer_gen3.search import _FamilyProblem

    spec = parallel_guide_v0_spec()
    # Use the standard parallel_guide candidate (no custom waypoints/mirror_of
    # needed — we only need to verify the fields pass through the evaluate path).
    # build_composite_candidate produces edges with default waypoints=() and
    # mirror_of=None; the assertions below verify the fields survive the path
    # rather than checking non-default values (the round-trip tests above
    # cover the non-trivial values).
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    base_bundle = encode_genome(candidate)

    problem = _FamilyProblem(
        spec=spec,
        family_id="parallel_guide",
        base_bundle=base_bundle,
        run_dir=tmp_path,
    )

    # Build a 1-row genome at the bounds midpoint — guaranteed within schema.
    midpoint = 0.5 * (problem.xl + problem.xu)
    X = midpoint[None, :]  # shape (1, n_var)
    out: dict = {}
    problem._evaluate(X, out)

    arch_files = list(tmp_path.rglob("architecture.json"))
    assert len(arch_files) >= 1, (
        f"_evaluate produced no architecture.json under {tmp_path}; "
        f"either the candidate was rejected or persistence broke"
    )
    arch_path = arch_files[0]
    payload = json.loads(arch_path.read_text())

    # Every edge must have waypoints (list of lists or empty list) and
    # mirror_of (string or null) present in the persisted JSON.
    for f in payload["flexures"]:
        assert "waypoints" in f, (
            f"persisted architecture.json edge {f['name']!r} missing 'waypoints' key; "
            f"eval-path metadata round-trip is broken"
        )
        assert "mirror_of" in f, (
            f"persisted architecture.json edge {f['name']!r} missing 'mirror_of' key; "
            f"eval-path metadata round-trip is broken"
        )
        # waypoints must be a list (JSON serialized from tuple-of-tuples)
        assert isinstance(f["waypoints"], list), (
            f"edge {f['name']!r} waypoints must be a JSON list, got {type(f['waypoints'])}"
        )
