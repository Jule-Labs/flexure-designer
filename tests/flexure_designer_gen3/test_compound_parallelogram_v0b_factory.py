"""Q-CP-1 Option B: factory emits expected body + edge inventory."""


def _build():
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
    spec = compound_parallelogram_v0b_spec()
    return build_composite_candidate("compound_parallelogram", spec=spec), spec


def test_factory_emits_five_bodies():
    cand, _ = _build()
    body_names = {b.name for b in cand.bodies}
    # Body name "input" matches the spec's PassiveBodySpec("input", ...) +
    # MotionTransform(input_port="input", ...). Gen 3 transform/load
    # plumbing is name-keyed so mismatched names would silently break.
    assert body_names == {"mount", "junction_left", "junction_right", "input", "output"}


def test_factory_emits_two_rigid_link_edges_with_waypoints():
    cand, _ = _build()
    rl_edges = [e for e in cand.flexures if e.family == "rigid_link"]
    assert len(rl_edges) == 2
    for e in rl_edges:
        assert e.waypoints == ((30.0, 9.0),)
        assert e.genome_active_params == ()


def test_factory_emits_compliant_mirror_pair():
    cand, _ = _build()
    left = next(e for e in cand.flexures if e.name == "mount_anchor_compliant_left")
    right = next(e for e in cand.flexures if e.name == "mount_anchor_compliant_right")
    assert left.family == "parallel_blade"
    assert right.family == "parallel_blade"
    # Left is the primary; right is the frozen mirror.
    assert left.genome_active_params == ("blade_thickness_mm", "n_blade_pairs")
    assert right.genome_active_params == ()
    assert right.mirror_of == "mount_anchor_compliant_left"


def test_factory_stage_edge_present():
    """Pin B7 helper: stage edge between input and output is present + carries
    family='compound_parallelogram'. This mirrors the existing _single_stage
    M4.2 stage edge — the v0b factory delegates that part unchanged."""
    cand, _ = _build()
    cp_edges = [e for e in cand.flexures if e.family == "compound_parallelogram"]
    assert len(cp_edges) >= 1
    # The compound_parallelogram stage edge connects input → output.
    stage = cp_edges[0]
    assert stage.source == "input"
    assert stage.target == "output"
