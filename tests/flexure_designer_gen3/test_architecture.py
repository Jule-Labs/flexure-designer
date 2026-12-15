from __future__ import annotations

import pytest

from flexure_designer_gen3.architecture import (
    PRIMITIVE_FAMILIES,
    COMPOSITE_FAMILIES,
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
    validate_candidate,
)


def test_primitive_families_count():
    assert set(PRIMITIVE_FAMILIES) == {
        "parallel_blade",
        "folded_beam",
        "compound_parallelogram",
        "double_compound",
        "bridge",
        "lever",
        "rigid_link",
    }


def test_composite_families_count():
    assert set(COMPOSITE_FAMILIES) == {
        "compound_only",
        "lever_then_compound",
        "compound_then_lever",
        "lever_then_lever",
        "stacked_compound",
        "parallel_guide",           # Day 81 Q49 (b)
        "bridge_amplifier",         # Day 90 first-experiment scaffold
        "scott_russell",            # Day 93 first-experiment scaffold
        "compound_parallelogram",   # Day 97+ M4.1 first-class carrier flexure
        "bridge_compound",          # 2026-05-15 M5 v0 (captured-negative, unsupported by current primitives)
        "bridge_compound_v1",       # 2026-05-15 M5 v1 P-α (captured-negative, unsupported by current primitives)
    }


def _minimal_compound_candidate() -> ArchitectureCandidate:
    return ArchitectureCandidate(
        family_id="compound_only",
        bodies=(
            RigidBodyNode(name="mount", role="mount", region_hint=None),
            RigidBodyNode(name="output", role="output", region_hint=None),
        ),
        flexures=(
            FlexureEdge(
                name="cp_main",
                source="mount",
                target="output",
                family="compound_parallelogram",
                params={"blade_length_mm": 30.0, "blade_thickness_mm": 0.8},
            ),
        ),
        symmetry="x",
        global_params={},
    )


def test_validate_candidate_accepts_minimal():
    validate_candidate(_minimal_compound_candidate())  # no exception


def test_validate_candidate_rejects_disconnected_edge():
    candidate = ArchitectureCandidate(
        family_id="compound_only",
        bodies=(RigidBodyNode("mount", "mount", None), RigidBodyNode("output", "output", None)),
        flexures=(
            FlexureEdge("ghost", "missing", "output", "compound_parallelogram", {}),
        ),
        symmetry="x",
        global_params={},
    )
    with pytest.raises(ValueError, match="references unknown body 'missing'"):
        validate_candidate(candidate)


def test_validate_candidate_rejects_unknown_family():
    candidate = ArchitectureCandidate(
        family_id="unknown_family",
        bodies=(RigidBodyNode("mount", "mount", None),),
        flexures=(),
        symmetry="none",
        global_params={},
    )
    with pytest.raises(ValueError, match="unknown family_id"):
        validate_candidate(candidate)


def test_rigid_link_in_primitive_families():
    assert "rigid_link" in PRIMITIVE_FAMILIES


def test_validate_candidate_accepts_rigid_link_edge():
    candidate = ArchitectureCandidate(
        family_id="parallel_guide",
        bodies=(
            RigidBodyNode(name="mount", role="mount", region_hint=None),
            RigidBodyNode(name="j", role="grounded_reaction", region_hint=None),
        ),
        flexures=(
            FlexureEdge(
                name="rl1",
                source="mount",
                target="j",
                family="rigid_link",
                params={"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0},
                genome_active_params=(),
            ),
        ),
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)  # should not raise


def test_flexure_edge_waypoints_default_empty():
    edge = FlexureEdge(
        name="e", source="a", target="b", family="rigid_link",
        params={"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0},
        genome_active_params=(),
    )
    assert edge.waypoints == ()


def test_flexure_edge_waypoints_non_empty():
    edge = FlexureEdge(
        name="e", source="a", target="b", family="rigid_link",
        params={"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0},
        genome_active_params=(),
        waypoints=((30.0, 9.0),),
    )
    assert edge.waypoints == ((30.0, 9.0),)


def test_flexure_edge_mirror_of_default_none():
    from flexure_designer_gen3.architecture import FlexureEdge
    edge = FlexureEdge(
        name="e", source="a", target="b", family="parallel_blade",
        params={"blade_thickness_mm": 0.5, "blade_length_mm": 25.0,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=("blade_thickness_mm", "n_blade_pairs"),
    )
    assert edge.mirror_of is None


def test_flexure_edge_mirror_of_named_primary():
    from flexure_designer_gen3.architecture import FlexureEdge
    edge = FlexureEdge(
        name="mirror", source="j_right", target="input",
        family="parallel_blade",
        params={"blade_thickness_mm": 0.5, "blade_length_mm": 25.0,
                "n_blade_pairs": 2, "blade_spacing_mm": 4.0},
        genome_active_params=(),
        mirror_of="primary",
    )
    assert edge.mirror_of == "primary"
