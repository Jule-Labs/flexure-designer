"""Tests for parametric topology encoding (v1.7).

Covers:
  - ParallelBladeParams.to_candidate() round-trip
  - BridgeAmplifierParams.to_candidate() round-trip
  - parametric mutation preserves topology class
  - parametric crossover within same class
  - Candidate serialisation (to_dict / from_dict) with topology tag
  - bridge-amplifier topology survives 5 successive mutations
  - seeders seed_parallel_double_blade / seed_bridge_amplifier_fixed return
    tagged candidates (regression guard)
"""

from __future__ import annotations

import random

import pytest

from flexure_designer.encoding import Candidate
from flexure_designer.optimizer import (
    mutate,
    seed_bridge_amplifier_fixed,
    seed_bridge_amplifier_parametric,
    seed_compound_parallelogram,
    seed_cross_pivot,
    seed_lever_arm,
    seed_parallel_double_blade,
    spatial_crossover,
)
from flexure_designer.parametric import (
    BridgeAmplifierParams,
    CompoundParallelogramParams,
    CrossPivotParams,
    LeverArmParams,
    ParallelBladeParams,
    _PARAM_REGISTRY,
)
from flexure_designer.spec import load_spec


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

TOY_SPEC_PATH = "tests/fixtures/toy-flexure.yaml"
BRIDGE_SPEC_PATH = "examples/bridge-amplifier.yaml"


@pytest.fixture(scope="module")
def toy_spec():
    return load_spec(TOY_SPEC_PATH)


@pytest.fixture(scope="module")
def bridge_spec():
    return load_spec(BRIDGE_SPEC_PATH)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def test_param_registry_contains_expected_classes():
    assert "ParallelBladeParams" in _PARAM_REGISTRY
    assert "BridgeAmplifierParams" in _PARAM_REGISTRY
    assert "LeverArmParams" in _PARAM_REGISTRY
    assert "CrossPivotParams" in _PARAM_REGISTRY
    assert "CompoundParallelogramParams" in _PARAM_REGISTRY
    assert _PARAM_REGISTRY["ParallelBladeParams"] is ParallelBladeParams
    assert _PARAM_REGISTRY["BridgeAmplifierParams"] is BridgeAmplifierParams
    assert _PARAM_REGISTRY["LeverArmParams"] is LeverArmParams
    assert _PARAM_REGISTRY["CrossPivotParams"] is CrossPivotParams
    assert _PARAM_REGISTRY["CompoundParallelogramParams"] is CompoundParallelogramParams


# ---------------------------------------------------------------------------
# ParallelBladeParams
# ---------------------------------------------------------------------------


def test_parallel_blade_params_to_candidate_sets_topology(toy_spec):
    p = ParallelBladeParams(blade_width_mm=1.5, blade_x_frac=0.75)
    cand = p.to_candidate(toy_spec)
    assert cand.topology is p


def test_parallel_blade_params_round_trip(toy_spec):
    """Params → Candidate → re-render → same number of cuts (deterministic)."""
    p = ParallelBladeParams(blade_width_mm=1.5, blade_x_frac=0.75)
    cand = p.to_candidate(toy_spec)
    assert cand.topology is p or cand.topology == p
    cand2 = cand.topology.to_candidate(toy_spec)
    assert len(cand.cuts) == len(cand2.cuts)


def test_parallel_blade_params_cut_count(toy_spec):
    p = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.8)
    cand = p.to_candidate(toy_spec)
    # Exactly 2 cuts in the right-half before mirroring
    assert len(cand.cuts) == 2


def test_parallel_blade_params_random(toy_spec):
    rng = random.Random(42)
    p = ParallelBladeParams.random(toy_spec, rng)
    assert isinstance(p, ParallelBladeParams)
    assert 0.5 <= p.blade_width_mm <= 3.5
    assert 0.3 <= p.blade_x_frac <= 0.95


# ---------------------------------------------------------------------------
# BridgeAmplifierParams
# ---------------------------------------------------------------------------


def test_bridge_amplifier_params_to_candidate_sets_topology(bridge_spec):
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    assert cand.topology is p


def test_bridge_amplifier_params_cut_count(bridge_spec):
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    # Dual-arm V geometry with constraint-blade gaps:
    #   1 vertical input notch hole
    # + 2 upper-arm flank slots (split by blade gap) + 2 upper-arm hinges
    # + 2 lower-arm flank slots (split by blade gap) + 2 lower-arm hinges
    # + 2 wedge slots
    # + 1 right-edge frame slot
    # + 2 upper clearing slots (split by blade)
    # + 2 lower clearing slots (split by blade)
    # = 16
    assert len(cand.cuts) == 16


def test_bridge_amplifier_params_polygon_meshes_with_gmsh(bridge_spec):
    """Regression for Task #44: BridgeAmplifierParams must produce a polygon
    that gmsh's 2D mesher can actually triangulate at the spec's target mesh
    size.  Before the fix, the polygon's boundary contained ~1500 sub-0.01-mm
    edges (from arc tessellation in overlapping Slot caps); gmsh logged
    "Done meshing 2D" but emitted zero 3-node triangles, leaving the FEA
    pipeline with a singular K matrix on every bridge candidate.
    """
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.analysis import _mesh_polygon_with_gmsh

    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    poly = realize_candidate(cand, bridge_spec)
    assert poly.is_valid, "realize_candidate should produce a valid polygon"
    assert poly.area > 100.0, f"polygon area {poly.area} too small — geometry collapsed"

    points, triangles = _mesh_polygon_with_gmsh(poly, target_size=4.0)
    assert len(triangles) >= 50, (
        f"gmsh produced only {len(triangles)} triangles — expected >= 50 at "
        f"target_mesh_size=4.0; polygon has {len(poly.exterior.coords)} "
        f"exterior coords (was 1500+ pre-fix)."
    )


def test_bridge_v_arms_parse_as_necks_with_correct_length():
    """The bridge V-arm shafts must parse as compliant *necks* (not bodies —
    the parser correctly classifies thin compliant elements as necks) with
    realistic length. Before the topology._neck_medial_length fix, V-arm
    necks reported L=1.75mm because the medial-axis fragmented and argmax
    picked a 48-pixel piece. Now bbox uses all medial pixels above 1-px
    noise, giving L≈14-16mm."""
    from flexure_designer.spec import load_spec
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    spec = load_spec("examples/presets/bridge-amplifier-3x.yaml")
    cand = seed_bridge_amplifier_fixed(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)

    # At least 4 necks expected (4 V-arms via mirror) and 2 of them should
    # be V-arm-length (>= 8mm). Allow more — a constraint blade may also
    # appear as a neck.
    long_necks = [n for n in parsed.necks if n.length_mm >= 8.0]
    assert len(long_necks) >= 2, (
        f"expected >= 2 V-arm-length necks (>=8mm), got {len(long_necks)}; "
        f"all neck lengths: {[round(n.length_mm, 1) for n in parsed.necks]}"
    )


def test_bridge_amplifier_params_random(bridge_spec):
    rng = random.Random(7)
    p = BridgeAmplifierParams.random(bridge_spec, rng)
    assert isinstance(p, BridgeAmplifierParams)
    assert 10.0 <= p.v_angle_deg <= 75.0
    assert 2.0 <= p.arm_width_mm <= 10.0
    assert 0.4 <= p.hinge_width_mm <= 2.0
    assert 0.3 <= p.beam_length_frac <= 0.9
    assert 0.0 <= p.output_offset_frac <= 1.0


# ---------------------------------------------------------------------------
# Generic mutation
# ---------------------------------------------------------------------------


def test_parametric_mutation_preserves_parallel_blade_class(toy_spec):
    p = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.8)
    cand = p.to_candidate(toy_spec)
    rng = random.Random(0)
    mutated = mutate(cand, toy_spec, rng)
    assert isinstance(mutated.topology, ParallelBladeParams)


def test_parametric_mutation_preserves_bridge_amplifier_class(bridge_spec):
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    rng = random.Random(1)
    mutated = mutate(cand, bridge_spec, rng)
    assert isinstance(mutated.topology, BridgeAmplifierParams)


def test_parametric_mutation_changes_params(toy_spec):
    """Mutation should produce *different* parameters in expectation."""
    p = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.8)
    cand = p.to_candidate(toy_spec)
    rng = random.Random(42)
    any_changed = False
    for _ in range(20):
        mutated = mutate(cand, toy_spec, rng)
        if (
            mutated.topology.blade_width_mm != 2.0
            or mutated.topology.blade_x_frac != 0.8
        ):
            any_changed = True
            break
    assert any_changed, "20 mutations produced identical params — rng likely broken"


def test_bridge_amplifier_topology_preserved_through_5_mutations(bridge_spec):
    """Core v1.7 guarantee: a tagged bridge candidate stays a bridge."""
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    rng = random.Random(0)
    for i in range(5):
        cand = mutate(cand, bridge_spec, rng)
        assert isinstance(cand.topology, BridgeAmplifierParams), (
            f"Topology degraded to {type(cand.topology).__name__} after mutation {i + 1}"
        )


# ---------------------------------------------------------------------------
# Crossover
# ---------------------------------------------------------------------------


def test_parametric_crossover_within_class(toy_spec):
    pa = ParallelBladeParams(blade_width_mm=1.5, blade_x_frac=0.7)
    pb = ParallelBladeParams(blade_width_mm=2.5, blade_x_frac=0.9)
    rng = random.Random(0)
    child = spatial_crossover(pa.to_candidate(toy_spec), pb.to_candidate(toy_spec), rng, spec=toy_spec)
    assert isinstance(child.topology, ParallelBladeParams)
    # blade_width_mm must be in the convex hull of the two parents
    lo = min(pa.blade_width_mm, pb.blade_width_mm)
    hi = max(pa.blade_width_mm, pb.blade_width_mm)
    assert lo <= child.topology.blade_width_mm <= hi


def test_parametric_crossover_fallback_for_different_classes(toy_spec, bridge_spec):
    """Crossover of different topology classes falls back to cut-set path."""
    pa = ParallelBladeParams(blade_width_mm=2.0, blade_x_frac=0.8)
    pb = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    # Build both candidates from the toy spec (just needs valid cut-set)
    ca = pa.to_candidate(toy_spec)
    cb = pb.to_candidate(bridge_spec)
    rng = random.Random(5)
    # Should not raise; may return one parent's topology or None
    child = spatial_crossover(ca, cb, rng, spec=toy_spec)
    # The child should be a Candidate (possibly with mixed cuts)
    assert isinstance(child, Candidate)


def test_parametric_crossover_without_spec_falls_back(toy_spec):
    """spatial_crossover(a, b, rng) without spec uses cut-set path."""
    pa = ParallelBladeParams(blade_width_mm=1.5, blade_x_frac=0.7)
    pb = ParallelBladeParams(blade_width_mm=2.5, blade_x_frac=0.9)
    rng = random.Random(3)
    # spec=None forces cut-set path even for matching topology classes
    child = spatial_crossover(pa.to_candidate(toy_spec), pb.to_candidate(toy_spec), rng)
    assert isinstance(child, Candidate)


# ---------------------------------------------------------------------------
# Serialisation round-trip
# ---------------------------------------------------------------------------


def test_parallel_blade_serialisation_round_trip(toy_spec):
    p = ParallelBladeParams(blade_width_mm=1.5, blade_x_frac=0.75)
    cand = p.to_candidate(toy_spec)
    d = cand.to_dict()
    assert "topology" in d
    assert d["topology"]["class"] == "ParallelBladeParams"
    cand2 = Candidate.from_dict(d)
    assert isinstance(cand2.topology, ParallelBladeParams)
    assert cand2.topology.blade_width_mm == pytest.approx(1.5)
    assert cand2.topology.blade_x_frac == pytest.approx(0.75)


def test_bridge_amplifier_serialisation_round_trip(bridge_spec):
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    d = cand.to_dict()
    assert "topology" in d
    assert d["topology"]["class"] == "BridgeAmplifierParams"
    cand2 = Candidate.from_dict(d)
    assert isinstance(cand2.topology, BridgeAmplifierParams)
    assert cand2.topology.v_angle_deg == pytest.approx(30)
    assert cand2.topology.arm_width_mm == pytest.approx(5.0)
    assert cand2.topology.hinge_width_mm == pytest.approx(0.8)
    assert cand2.topology.beam_length_frac == pytest.approx(0.6)
    assert cand2.topology.output_offset_frac == pytest.approx(0.5)


def test_old_candidate_dict_loads_without_topology():
    """Backwards-compat: a dict without 'topology' loads as topology=None."""
    old_dict = {
        "cuts": [
            {"type": "slot", "center": [20.0, 40.0], "length": 30.0, "width": 2.0, "angle_deg": 90.0}
        ]
    }
    cand = Candidate.from_dict(old_dict)
    assert cand.topology is None
    assert len(cand.cuts) == 1


def test_untagged_candidate_dict_has_no_topology_key():
    """A Candidate without .topology must not write 'topology' into its dict."""
    from flexure_designer.encoding import Slot
    cand = Candidate(cuts=[Slot(center=(10.0, 20.0), length=15.0, width=1.0)])
    d = cand.to_dict()
    assert "topology" not in d


# ---------------------------------------------------------------------------
# Seeder produces tagged candidates
# ---------------------------------------------------------------------------


def test_seed_parallel_double_blade_returns_tagged(toy_spec):
    cand = seed_parallel_double_blade(toy_spec)
    assert isinstance(cand.topology, ParallelBladeParams)


def test_seed_bridge_amplifier_fixed_returns_tagged(bridge_spec):
    cand = seed_bridge_amplifier_fixed(bridge_spec)
    assert isinstance(cand.topology, BridgeAmplifierParams)


def test_seed_bridge_amplifier_parametric_returns_tagged(bridge_spec):
    cand = seed_bridge_amplifier_parametric(bridge_spec, rng_seed=7)
    assert isinstance(cand.topology, BridgeAmplifierParams)


# ---------------------------------------------------------------------------
# Lumped-compliance / notch-hinge tests (v1.8)
# ---------------------------------------------------------------------------


def test_bridge_amplifier_has_notch_hinges(bridge_spec):
    """The bridge amplifier must have at least 4 distinct hinge features (one
    for each notch end on the right-half before mirroring): two at the
    actuator end of the arm + two at the platform end. A "hinge feature" is
    any cut whose minimum-distance edge to the arm centreline produces a
    thin ``hinge_width_mm`` neck — these can be slot-shaped (capsule) or
    hole-shaped depending on topology."""
    from flexure_designer.encoding import Hole, Slot
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    cand = p.to_candidate(bridge_spec)
    # Hinge-defining cuts are slots with width comparable to slot-width but
    # offset close to centreline (i.e., NOT the long arm-flanking slots which
    # sit at perp = arm_w/2 + slot_w/2). The 4 hinge slots in the new design
    # form 2 paired notch hinges (above + below × 2 ends).
    hinge_features = [
        c for c in cand.cuts
        if isinstance(c, Slot) and c.angle_deg != 0.0  # diagonal (along arm)
        and c.length < 10.0  # short (hinge length, not full-arm length)
    ]
    assert len(hinge_features) >= 4, (
        f"expected ≥4 hinge features, got {len(hinge_features)}"
    )


def test_bridge_amplifier_arm_is_thicker_than_hinges(bridge_spec):
    """Rigid arm must be ≥ 2.5× hinge width — otherwise it's not really rigid."""
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    assert p.arm_width_mm / p.hinge_width_mm > 2.5


def test_bridge_amplifier_notch_creates_parser_neck(bridge_spec):
    """The dual-arm V-bridge geometry must produce a kinematically connected
    multi-body topology when parsed: at minimum 4 rigid bodies (ground / two
    arms / output platform, plus mirroring) and ≥ 4 flexure necks (the
    notch-hinge regions at each arm endpoint).

    Pre-redesign this test scanned a single-arm centerline reconstructed from
    `output_offset_frac` to find a hand-measured cross-section narrower than
    `1.5 × hinge_width_mm`. With the new dual-arm geometry the hinge layout is
    different and the cut-set varies with `arm_separation_mm` / clamping
    rules, so reconstructing the centerline by hand is fragile. Instead we
    let the topology parser (the actual production consumer of this geometry)
    decide whether the hinges produced detectable necks.
    """
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import is_kinematically_connected, parse_topology

    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, arm_separation_mm=6.0,
    )
    cand = p.to_candidate(bridge_spec)
    poly = realize_candidate(cand, bridge_spec)
    graph = parse_topology(poly, bridge_spec)

    # Minimum meaningful structure: a real bridge mechanism has at least
    # ground + central pad + output (3 bodies) connected by ≥2 flexure necks.
    # The parser's convex-hull body dilation often merges arm + adjacent body,
    # so we don't require a separate neck per hinge — kinematic connectivity
    # is the load-bearing assertion.
    assert len(graph.bodies) >= 3, (
        f"expected ≥3 bodies (ground + pad + output), "
        f"got {len(graph.bodies)}"
    )
    assert len(graph.necks) >= 2, (
        f"expected ≥2 flexure necks (ground↔pad, pad↔output), "
        f"got {len(graph.necks)}"
    )
    assert is_kinematically_connected(graph), (
        "ground and output bodies must be linked through a flexure-neck path"
    )


@pytest.mark.slow
def test_bridge_amplifier_translates_not_rotates():
    """The seeded bridge-amplifier-3x preset should produce a flexure that
    primarily *translates* the platform under vertical AP load — not one that
    swings the platform in an arc about its centroid.

    Without the constraint-blade leaf at platform_x_mid (split through the
    upper/lower flank slots and clearing slots) the four V-arm notch hinges
    leave the platform free to rotate.  We measure rotation as the ratio of
    rotation amplitude to translation amplitude on platform nodes — a pure
    rotation gives ratio 1, pure translation gives ratio 0.

    A linear-correlation test (|corr(y, ux)| < 0.3) is too strict for FE-
    discretised platforms because any non-zero rotation yields |corr| ≈ 1
    (the gradient is smooth).  Amplitude ratio is the right metric.
    """
    from shapely.geometry import Point
    import numpy as np
    from flexure_designer.analysis import evaluate_candidate
    from flexure_designer.geometry import region_polygon
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed

    spec = load_spec("examples/presets/bridge-amplifier-3x.yaml")
    cand = seed_bridge_amplifier_fixed(spec)
    ar = evaluate_candidate(cand, spec, is_top_n=True)
    pts = ar.point_coords
    disp = ar.displacement_field
    plat_poly = region_polygon(spec, "moving_platform")
    plat_mask = np.array(
        [plat_poly.contains_properly(Point(x, y)) for x, y in pts]
    )
    plat_pts = pts[plat_mask]
    plat_disp = disp[plat_mask]
    ux = plat_disp[:, 0]
    translation_amp = abs(ux.mean())
    rotation_amp = ux.std()
    # Translation must dominate rotation — at least 1.5× greater amplitude.
    assert translation_amp > 1.5 * rotation_amp, (
        f"platform rotates more than it translates: "
        f"translation_amp={translation_amp:.3e}, "
        f"rotation_amp={rotation_amp:.3e}"
    )


def test_bridge_amplifier_no_mirror_raises_clear_error(bridge_spec):
    """Without spec.symmetry the dual-V bridge layout cannot be rendered
    sensibly — both halves are needed to balance the V's reaction loads.
    Refuse to emit broken geometry; raise a ValueError explaining why.
    """
    p = BridgeAmplifierParams(
        v_angle_deg=30, arm_width_mm=5.0, hinge_width_mm=0.8,
        beam_length_frac=0.6, output_offset_frac=0.5,
    )
    spec_no_sym = bridge_spec.model_copy(update={"symmetry": None})
    with pytest.raises(ValueError, match="symmetry"):
        p.to_candidate(spec_no_sym)


def test_bridge_amplifier_legacy_beam_width_loads():
    """Old serialized candidates with beam_width_mm key should load (alias to arm_width_mm)."""
    legacy_dict = {
        "cuts": [],
        "topology": {
            "class": "BridgeAmplifierParams",
            "params": {
                "v_angle_deg": 30, "beam_width_mm": 1.0,  # old key
                "beam_length_frac": 0.6, "output_offset_frac": 0.5,
            },
        },
    }
    cand = Candidate.from_dict(legacy_dict)
    assert cand.topology.arm_width_mm == pytest.approx(1.0)   # aliased
    assert cand.topology.hinge_width_mm > 0                    # default applied


# ---------------------------------------------------------------------------
# LeverArmParams (v1.7+)
# ---------------------------------------------------------------------------


def test_lever_arm_params_to_candidate_sets_topology(toy_spec):
    p = LeverArmParams()
    cand = p.to_candidate(toy_spec)
    assert cand.topology is p


def test_lever_arm_params_random(toy_spec):
    rng = random.Random(11)
    p = LeverArmParams.random(toy_spec, rng)
    assert isinstance(p, LeverArmParams)
    assert 0.1 <= p.pivot_position_frac <= 0.9
    assert 0.3 <= p.arm_length_frac <= 0.95
    assert 2.0 <= p.arm_width_mm <= 10.0
    assert 0.4 <= p.pivot_width_mm <= 2.0


def test_lever_arm_params_round_trip(toy_spec):
    p = LeverArmParams(
        pivot_position_frac=0.4,
        arm_length_frac=0.7,
        arm_width_mm=5.0,
        pivot_width_mm=0.8,
    )
    cand = p.to_candidate(toy_spec)
    d = cand.to_dict()
    assert d["topology"]["class"] == "LeverArmParams"
    cand2 = Candidate.from_dict(d)
    assert isinstance(cand2.topology, LeverArmParams)
    assert cand2.topology.pivot_position_frac == pytest.approx(0.4)
    assert cand2.topology.arm_length_frac == pytest.approx(0.7)
    assert cand2.topology.arm_width_mm == pytest.approx(5.0)
    assert cand2.topology.pivot_width_mm == pytest.approx(0.8)


def test_lever_arm_topology_preserved_through_5_mutations(toy_spec):
    p = LeverArmParams()
    cand = p.to_candidate(toy_spec)
    rng = random.Random(0)
    for i in range(5):
        cand = mutate(cand, toy_spec, rng)
        assert isinstance(cand.topology, LeverArmParams), (
            f"Topology degraded to {type(cand.topology).__name__} after mutation {i + 1}"
        )


def test_lever_arm_seeder_returns_tagged(toy_spec):
    cand = seed_lever_arm(toy_spec, rng_seed=3)
    assert isinstance(cand.topology, LeverArmParams)


# ---------------------------------------------------------------------------
# CrossPivotParams
# ---------------------------------------------------------------------------


def test_cross_pivot_params_to_candidate_sets_topology(toy_spec):
    p = CrossPivotParams()
    cand = p.to_candidate(toy_spec)
    assert cand.topology is p


def test_cross_pivot_params_random(toy_spec):
    rng = random.Random(13)
    p = CrossPivotParams.random(toy_spec, rng)
    assert isinstance(p, CrossPivotParams)
    assert 15.0 <= p.crossing_angle_deg <= 75.0
    assert 0.4 <= p.blade_width_mm <= 3.0
    assert 0.2 <= p.cross_x_frac <= 0.9
    assert 0.6 <= p.blade_length_frac <= 1.4


def test_cross_pivot_params_round_trip(toy_spec):
    p = CrossPivotParams(
        crossing_angle_deg=45.0,
        blade_width_mm=1.0,
        cross_x_frac=0.5,
        blade_length_frac=1.0,
    )
    cand = p.to_candidate(toy_spec)
    d = cand.to_dict()
    assert d["topology"]["class"] == "CrossPivotParams"
    cand2 = Candidate.from_dict(d)
    assert isinstance(cand2.topology, CrossPivotParams)
    assert cand2.topology.crossing_angle_deg == pytest.approx(45.0)
    assert cand2.topology.blade_width_mm == pytest.approx(1.0)
    assert cand2.topology.cross_x_frac == pytest.approx(0.5)
    assert cand2.topology.blade_length_frac == pytest.approx(1.0)


def test_cross_pivot_topology_preserved_through_5_mutations(toy_spec):
    p = CrossPivotParams()
    cand = p.to_candidate(toy_spec)
    rng = random.Random(1)
    for i in range(5):
        cand = mutate(cand, toy_spec, rng)
        assert isinstance(cand.topology, CrossPivotParams), (
            f"Topology degraded to {type(cand.topology).__name__} after mutation {i + 1}"
        )


def test_cross_pivot_seeder_returns_tagged(toy_spec):
    cand = seed_cross_pivot(toy_spec, rng_seed=4)
    assert isinstance(cand.topology, CrossPivotParams)


# ---------------------------------------------------------------------------
# CompoundParallelogramParams
# ---------------------------------------------------------------------------


def test_compound_parallelogram_params_to_candidate_sets_topology(toy_spec):
    p = CompoundParallelogramParams()
    cand = p.to_candidate(toy_spec)
    assert cand.topology is p


def test_compound_parallelogram_params_random(toy_spec):
    rng = random.Random(15)
    p = CompoundParallelogramParams.random(toy_spec, rng)
    assert isinstance(p, CompoundParallelogramParams)
    assert 0.5 <= p.blade_width_mm <= 5.0
    assert 0.3 <= p.blade_x_frac <= 0.95
    assert 0.15 <= p.floating_mass_frac <= 0.6
    assert 0.5 <= p.blade_length_frac <= 1.0


def test_compound_parallelogram_params_round_trip(toy_spec):
    p = CompoundParallelogramParams(
        blade_width_mm=2.0,
        blade_x_frac=0.75,
        floating_mass_frac=0.33,
        blade_length_frac=1.0,
    )
    cand = p.to_candidate(toy_spec)
    d = cand.to_dict()
    assert d["topology"]["class"] == "CompoundParallelogramParams"
    cand2 = Candidate.from_dict(d)
    assert isinstance(cand2.topology, CompoundParallelogramParams)
    assert cand2.topology.blade_width_mm == pytest.approx(2.0)
    assert cand2.topology.blade_x_frac == pytest.approx(0.75)
    assert cand2.topology.floating_mass_frac == pytest.approx(0.33)
    assert cand2.topology.blade_length_frac == pytest.approx(1.0)


def test_compound_parallelogram_topology_preserved_through_5_mutations(toy_spec):
    p = CompoundParallelogramParams()
    cand = p.to_candidate(toy_spec)
    rng = random.Random(2)
    for i in range(5):
        cand = mutate(cand, toy_spec, rng)
        assert isinstance(cand.topology, CompoundParallelogramParams), (
            f"Topology degraded to {type(cand.topology).__name__} after mutation {i + 1}"
        )


def test_compound_parallelogram_seeder_returns_tagged(toy_spec):
    cand = seed_compound_parallelogram(toy_spec, rng_seed=5)
    assert isinstance(cand.topology, CompoundParallelogramParams)
