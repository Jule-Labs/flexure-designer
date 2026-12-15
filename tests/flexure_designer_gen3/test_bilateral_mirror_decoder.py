"""Pin B9 regression — bilateral mirror invariant on all decode/realize paths.

Q-CP-1 Option B Task A6. The mirror-copy helper must keep primary and
mirror compliant edges in sync at every parameter-realization site:
factory output, JSON encode/decode round-trip, _FamilyProblem._evaluate
post-decode, and archive reload.
"""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.architecture import (
    ArchitectureCandidate, FlexureEdge, RigidBodyNode,
)
from flexure_designer_gen3.search import decode_genome, encode_genome


def _make_candidate_with_mirror_pair(primary_thickness=0.5, primary_n=2,
                                       mirror_thickness=0.5, mirror_n=2):
    """Build a minimal candidate with a mirror-pair pattern.

    primary = parallel_blade compliant with searchable blade_thickness_mm +
    n_blade_pairs. mirror = parallel_blade with mirror_of="primary",
    genome_active_params=().

    If primary_thickness != mirror_thickness, the mirror-copy helper must
    overwrite the mirror's value with the primary's value.
    """
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="j_left", role="grounded_reaction", region_hint=None),
        RigidBodyNode(name="j_right", role="grounded_reaction", region_hint=None),
        RigidBodyNode(name="input", role="input", region_hint=None),
    )
    primary = FlexureEdge(
        name="primary", source="j_left", target="input", family="parallel_blade",
        params={"blade_thickness_mm": primary_thickness, "blade_length_mm": 25.0,
                "n_blade_pairs": primary_n, "blade_spacing_mm": 4.0},
        genome_active_params=("blade_thickness_mm", "n_blade_pairs"),
    )
    mirror = FlexureEdge(
        name="mirror", source="j_right", target="input", family="parallel_blade",
        params={"blade_thickness_mm": mirror_thickness, "blade_length_mm": 25.0,
                "n_blade_pairs": mirror_n, "blade_spacing_mm": 4.0},
        genome_active_params=(),
        mirror_of="primary",
    )
    return ArchitectureCandidate(
        family_id="parallel_guide",  # any composite that exists
        bodies=bodies, flexures=(primary, mirror),
        symmetry="x", global_params={},
    )


def test_mirror_copy_clones_primary_active_params_onto_mirror():
    """Path 0: helper invoked directly. Mirror's value 2.0 must be
    overwritten by primary's value 0.4."""
    from flexure_designer_gen3.search import _apply_mirror_copy
    cand = _make_candidate_with_mirror_pair(
        primary_thickness=0.4, primary_n=3,
        mirror_thickness=2.0, mirror_n=2,  # deliberately wrong
    )
    out = _apply_mirror_copy(cand)
    primary = next(e for e in out.flexures if e.name == "primary")
    mirror = next(e for e in out.flexures if e.name == "mirror")
    assert primary.params["blade_thickness_mm"] == 0.4
    assert mirror.params["blade_thickness_mm"] == 0.4, (
        "mirror's blade_thickness must be cloned from primary, not retained"
    )
    assert mirror.params["n_blade_pairs"] == 3, (
        "mirror's n_blade_pairs must be cloned from primary"
    )
    # Non-active params (blade_length_mm, blade_spacing_mm) NOT cloned.
    assert mirror.params["blade_length_mm"] == 25.0
    assert mirror.params["blade_spacing_mm"] == 4.0


def test_mirror_copy_is_no_op_when_no_mirror_edges():
    """A candidate without any mirror_of edges is returned unchanged."""
    from flexure_designer_gen3.search import _apply_mirror_copy
    bodies = (
        RigidBodyNode(name="m", role="mount", region_hint=None),
        RigidBodyNode(name="i", role="input", region_hint=None),
    )
    edge = FlexureEdge(
        name="e", source="m", target="i", family="parallel_blade",
        params={"blade_thickness_mm": 0.5, "blade_length_mm": 25.0,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=("blade_thickness_mm", "n_blade_pairs"),
    )
    cand = ArchitectureCandidate(
        family_id="parallel_guide",
        bodies=bodies, flexures=(edge,), symmetry="none", global_params={},
    )
    out = _apply_mirror_copy(cand)
    e = out.flexures[0]
    assert e.params["blade_thickness_mm"] == 0.5


def test_mirror_copy_raises_on_unknown_primary():
    """Helper rejects mirror_of pointing at a nonexistent edge."""
    from flexure_designer_gen3.search import _apply_mirror_copy
    bodies = (
        RigidBodyNode(name="m", role="mount", region_hint=None),
        RigidBodyNode(name="j", role="grounded_reaction", region_hint=None),
        RigidBodyNode(name="i", role="input", region_hint=None),
    )
    bad_mirror = FlexureEdge(
        name="bad", source="j", target="i", family="parallel_blade",
        params={"blade_thickness_mm": 0.5, "blade_length_mm": 25.0,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=(),
        mirror_of="does_not_exist",
    )
    cand = ArchitectureCandidate(
        family_id="parallel_guide",
        bodies=bodies, flexures=(bad_mirror,), symmetry="none", global_params={},
    )
    with pytest.raises(ValueError, match="mirror_of"):
        _apply_mirror_copy(cand)


def test_decode_genome_applies_mirror_copy():
    """Path 1: JSON encode → decode round-trip on the candidate.

    Even when the JSON stored the mirror's wrong value 2.0, the post-decode
    candidate must show mirror.params == primary.params on active fields.
    """
    cand = _make_candidate_with_mirror_pair(
        primary_thickness=0.4, primary_n=3,
        mirror_thickness=2.0, mirror_n=2,
    )
    bundle = encode_genome(cand)
    decoded = decode_genome(bundle)
    primary = next(e for e in decoded.flexures if e.name == "primary")
    mirror = next(e for e in decoded.flexures if e.name == "mirror")
    assert primary.params["blade_thickness_mm"] == 0.4
    assert mirror.params["blade_thickness_mm"] == 0.4, (
        "decode_genome must invoke _apply_mirror_copy so the mirror clones "
        "the primary's realized params"
    )
    assert mirror.params["n_blade_pairs"] == 3


def test_family_problem_evaluate_applies_mirror_copy(tmp_path):
    """Path 2: _FamilyProblem._evaluate per-row decode.

    Use the standard parallel_guide skeleton so compilation succeeds.
    Designate blade_top as a mirror of blade_bottom by:
      - Removing blade_top from the genome active params (genome_active_params=())
      - Moving its blade_thickness_mm to frozen at 2.0 (deliberately desynced)
      - Setting edge_mirror_of_by_name["blade_top"] = "blade_bottom"
    At decode time, blade_bottom picks up its value from the genome vector,
    blade_top picks up 2.0 from frozen. Then _apply_mirror_copy must
    overwrite blade_top's blade_thickness_mm with blade_bottom's value.
    The persisted architecture.json must show them equal.
    """
    import numpy as np
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec
    from flexure_designer_gen3.search import GenomeBundle, _FamilyProblem

    spec = parallel_guide_v0_spec()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    base_bundle = encode_genome(candidate)

    # Construct a modified bundle where blade_top is a mirror of blade_bottom.
    # Remove blade_top's active params from the genome vector; move them to
    # frozen with blade_thickness_mm=2.0 (the deliberately desynced value).
    # Inject mirror_of into edge_mirror_of_by_name.
    new_keys = tuple(
        k for k in base_bundle.parameter_keys if k[0] != "blade_top"
    )
    new_values = tuple(
        v for (name, _), v in zip(base_bundle.parameter_keys, base_bundle.parameter_values)
        if name != "blade_top"
    )
    # Frozen: blade_top gets blade_thickness_mm=2.0 (desynced) and all other
    # blade_top params that were active (n_blade_pairs=3.0).
    new_frozen = dict(base_bundle.frozen_params or {})
    # blade_top was active with blade_thickness_mm and n_blade_pairs.
    new_frozen["blade_top"] = {
        "blade_length_mm": 35.0,
        "blade_thickness_mm": 2.0,  # deliberately desynced
        "n_blade_pairs": 1.0,       # deliberately desynced
        "blade_spacing_mm": 4.0,
    }
    # Update genome_active_params_by_edge for blade_top to empty tuple (mirror).
    new_active_by_edge = dict(base_bundle.genome_active_params_by_edge or {})
    new_active_by_edge["blade_top"] = ()
    # Inject mirror_of relation.
    new_mirror_by_edge = dict(base_bundle.edge_mirror_of_by_name or {})
    new_mirror_by_edge["blade_top"] = "blade_bottom"

    modified_bundle = GenomeBundle(
        family_id=base_bundle.family_id,
        parameter_keys=new_keys,
        parameter_values=new_values,
        bodies=base_bundle.bodies,
        flexure_skeleton=base_bundle.flexure_skeleton,
        symmetry=base_bundle.symmetry,
        global_params=base_bundle.global_params,
        frozen_params=new_frozen,
        genome_active_params_by_edge=new_active_by_edge,
        edge_waypoints_by_name=base_bundle.edge_waypoints_by_name,
        edge_mirror_of_by_name=new_mirror_by_edge,
    )

    problem = _FamilyProblem(
        spec=spec,
        family_id="parallel_guide",
        base_bundle=modified_bundle,
        run_dir=tmp_path,
    )

    # Use the midpoint of the (now 2-param) genome.
    midpoint = 0.5 * (problem.xl + problem.xu)
    X = midpoint[None, :]
    out_dict: dict = {}
    problem._evaluate(X, out_dict)

    arch_files = list(tmp_path.rglob("architecture.json"))
    assert len(arch_files) >= 1, (
        f"_evaluate produced no architecture.json under {tmp_path}; "
        f"either the candidate was rejected or persistence broke. "
        f"Check that the bundle's genome_active_params for blade_top was "
        f"correctly set to () and that the frozen fallback params are valid."
    )
    arch_path = arch_files[0]
    payload = json.loads(arch_path.read_text())

    bottom_f = next(
        (f for f in payload["flexures"] if f["name"] == "blade_bottom"), None
    )
    top_f = next(
        (f for f in payload["flexures"] if f["name"] == "blade_top"), None
    )
    if bottom_f is None or top_f is None:
        all_names = [f["name"] for f in payload.get("flexures", [])]
        pytest.fail(
            f"blade_bottom or blade_top not found in persisted architecture.json; "
            f"found edges: {all_names}"
        )

    bottom_thickness = bottom_f["params"]["blade_thickness_mm"]
    top_thickness = top_f["params"]["blade_thickness_mm"]
    assert bottom_thickness == top_thickness, (
        f"After _evaluate, mirror blade_top.blade_thickness_mm ({top_thickness}) "
        f"must equal primary blade_bottom.blade_thickness_mm ({bottom_thickness}); "
        f"_apply_mirror_copy must run inside decode_genome which _evaluate calls"
    )
    assert top_f["params"]["n_blade_pairs"] == bottom_f["params"]["n_blade_pairs"], (
        "mirror blade_top.n_blade_pairs must be cloned from blade_bottom after _evaluate"
    )


def test_load_archive_applies_mirror_copy(tmp_path):
    """Path 3: archive reload re-hydrates per-edge params, then mirror-copy
    must run so the on-disk mirror.params get cloned from on-disk primary.params.
    """
    from flexure_designer_gen3.search import _load_architecture_candidate

    # Build a fake architecture.json with the shape _load_architecture_candidate expects.
    # Deliberately put blade_thickness_mm: 2.0 on the mirror (desynced).
    payload = {
        "family_id": "parallel_guide",
        "symmetry": "x",
        "global_params": {},
        "bodies": [
            {"name": "mount", "role": "mount", "region_hint": None},
            {"name": "j_left", "role": "grounded_reaction", "region_hint": None},
            {"name": "j_right", "role": "grounded_reaction", "region_hint": None},
            {"name": "input", "role": "input", "region_hint": None},
        ],
        "flexures": [
            {
                "name": "primary",
                "source": "j_left",
                "target": "input",
                "family": "parallel_blade",
                "params": {
                    "blade_thickness_mm": 0.4,
                    "blade_length_mm": 25.0,
                    "n_blade_pairs": 3,
                    "blade_spacing_mm": 4.0,
                },
                "genome_active_params": ["blade_thickness_mm", "n_blade_pairs"],
                "waypoints": [],
                "mirror_of": None,
            },
            {
                "name": "mirror",
                "source": "j_right",
                "target": "input",
                "family": "parallel_blade",
                "params": {
                    "blade_thickness_mm": 2.0,  # deliberately desynced
                    "blade_length_mm": 25.0,
                    "n_blade_pairs": 2,          # deliberately desynced
                    "blade_spacing_mm": 4.0,
                },
                "genome_active_params": [],
                "waypoints": [],
                "mirror_of": "primary",
            },
        ],
    }
    arch_path = tmp_path / "architecture.json"
    arch_path.write_text(json.dumps(payload))

    loaded = _load_architecture_candidate(arch_path)
    primary = next(e for e in loaded.flexures if e.name == "primary")
    mirror = next(e for e in loaded.flexures if e.name == "mirror")

    assert primary.params["blade_thickness_mm"] == 0.4
    assert mirror.params["blade_thickness_mm"] == 0.4, (
        "_load_architecture_candidate must invoke _apply_mirror_copy so "
        "the on-disk desynced mirror value 2.0 is overwritten with 0.4"
    )
    assert mirror.params["n_blade_pairs"] == 3, (
        "mirror n_blade_pairs must be cloned from primary after archive reload"
    )
    # Non-active params must NOT be overwritten.
    assert mirror.params["blade_length_mm"] == 25.0
    assert mirror.params["blade_spacing_mm"] == 4.0
