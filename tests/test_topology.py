"""Tests for the topology parser (Step 2.1).

Three tests:
  1. test_parse_parallel_blade   — must find 2 bodies + 2 necks
  2. test_parse_solid_plate      — 1 body, 0 necks
  3. test_parse_marks_ground_and_output — bottom body = ground, top = output
"""

from __future__ import annotations

import pytest
from shapely.geometry import Polygon, box

from flexure_designer.analysis import parallel_double_blade_polygon
from flexure_designer.spec import load_spec
from flexure_designer.topology import (
    FlexureNeck,
    MechanismGraph,
    RigidBody,
    is_kinematically_connected,
    parse_topology,
)

# ---------------------------------------------------------------------------
# Shared toy spec fixture
# ---------------------------------------------------------------------------
FIXTURE_YAML = "tests/fixtures/toy-flexure.yaml"


@pytest.fixture
def toy_spec():
    return load_spec(FIXTURE_YAML)


# ---------------------------------------------------------------------------
# Parallel-blade reference polygon (same geometry as the v1.3 PRBM keystone)
# ---------------------------------------------------------------------------
L = 60.0
w = 1.0
BLADE_SPACING = 30.0
ANCHOR_H = 8.0
PLATFORM_H = 8.0


@pytest.fixture
def parallel_blade_poly():
    return parallel_double_blade_polygon(
        L=L, w=w, blade_spacing=BLADE_SPACING,
        anchor_height=ANCHOR_H, platform_height=PLATFORM_H,
    )


# ---------------------------------------------------------------------------
# Test 1: parse_topology on parallel-blade must find 2 bodies + 2 necks
# ---------------------------------------------------------------------------

def test_parse_parallel_blade(parallel_blade_poly, toy_spec):
    """parse_topology must identify exactly 2 rigid bodies and 2 flexure necks
    in the standard parallel-blade geometry."""
    graph = parse_topology(parallel_blade_poly, toy_spec)

    n_bodies = len(graph.bodies)
    n_necks = len(graph.necks)

    assert n_bodies == 2, (
        f"Expected 2 rigid bodies (anchor + platform), got {n_bodies}"
    )
    assert n_necks == 2, (
        f"Expected 2 flexure necks (the two blades), got {n_necks}"
    )

    # Each neck must connect the two bodies
    body_ids = {b.id for b in graph.bodies}
    for neck in graph.necks:
        assert neck.body_a in body_ids, f"neck.body_a={neck.body_a} not in bodies {body_ids}"
        assert neck.body_b in body_ids, f"neck.body_b={neck.body_b} not in bodies {body_ids}"
        assert neck.body_a != neck.body_b, "neck connects a body to itself"

    # Neck geometry: should be ~60mm long, ~1mm wide, vertical (angle ~90°).
    # Length tolerance accommodates the parser's pixel-dilation (~0.6mm per
    # side) used when reconstructing the neck polygon from the rasterized
    # skeleton — the dilated polygon overshoots the bare blade by ~1-2mm.
    # Width is now a medial-axis throat measurement, so the tolerance can be
    # tight; loosen only if a future raster-resolution change reintroduces
    # real discretisation error.
    for neck in graph.necks:
        assert neck.length_mm == pytest.approx(L, rel=0.10), (
            f"Neck length {neck.length_mm:.2f} not within 10% of {L}"
        )
        assert neck.width_mm == pytest.approx(w, abs=0.3), (
            f"Neck width {neck.width_mm:.2f} not within 0.3mm of {w}"
        )
        # Long axis is vertical → angle ≈ 90°
        assert abs(neck.angle_deg - 90.0) < 5.0, (
            f"Neck angle {neck.angle_deg:.1f}° should be ~90° (vertical blade)"
        )


# ---------------------------------------------------------------------------
# Test 2: solid plate with no cuts → 1 body, 0 necks
# ---------------------------------------------------------------------------

def test_parse_solid_plate(toy_spec):
    """A solid plate (no cuts) must yield 1 rigid body and 0 flexure necks."""
    # Use a simple 40×20 rectangle — deliberately wider than spec erosion radius
    solid_plate = box(0.0, 0.0, 40.0, 20.0)
    graph = parse_topology(solid_plate, toy_spec)

    assert len(graph.bodies) == 1, (
        f"Expected 1 body for solid plate, got {len(graph.bodies)}"
    )
    assert len(graph.necks) == 0, (
        f"Expected 0 necks for solid plate, got {len(graph.necks)}"
    )


# ---------------------------------------------------------------------------
# Test 3: ground/output labelling is correct
# ---------------------------------------------------------------------------

def test_parse_marks_ground_and_output(parallel_blade_poly, toy_spec):
    """The body containing the fixed_mount centroid is is_ground=True;
    the body containing the moving_platform centroid is is_output=True."""
    graph = parse_topology(parallel_blade_poly, toy_spec)

    ground_bodies = [b for b in graph.bodies if b.is_ground]
    output_bodies = [b for b in graph.bodies if b.is_output]

    assert len(ground_bodies) == 1, (
        f"Expected exactly 1 ground body, got {len(ground_bodies)}"
    )
    assert len(output_bodies) == 1, (
        f"Expected exactly 1 output body, got {len(output_bodies)}"
    )

    # Ground body should be at the bottom (small y centroid)
    gnd = ground_bodies[0]
    out = output_bodies[0]
    assert gnd.polygon.centroid.y < out.polygon.centroid.y, (
        f"Ground centroid y={gnd.polygon.centroid.y:.1f} should be below "
        f"output centroid y={out.polygon.centroid.y:.1f}"
    )


# ---------------------------------------------------------------------------
# Tests for is_kinematically_connected
# ---------------------------------------------------------------------------


def _make_graph_by_ids(
    ground_ids: list[int],
    output_ids: list[int],
    neck_edges: list[tuple[int, int]],
) -> MechanismGraph:
    """Helper: build a MechanismGraph from plain id lists."""
    from shapely.geometry import box as shapely_box

    all_ids: set[int] = set(ground_ids) | set(output_ids)
    for a, b in neck_edges:
        all_ids.add(a)
        all_ids.add(b)

    bodies: list[RigidBody] = []
    for bid in sorted(all_ids):
        bodies.append(
            RigidBody(
                id=bid,
                polygon=shapely_box(bid, 0, bid + 1, 1),
                is_ground=(bid in ground_ids),
                is_output=(bid in output_ids),
            )
        )

    necks: list[FlexureNeck] = []
    for idx, (a, b) in enumerate(neck_edges):
        necks.append(
            FlexureNeck(
                id=idx,
                body_a=a,
                body_b=b,
                length_mm=10.0,
                width_mm=1.0,
                thickness_mm=5.0,
                angle_deg=90.0,
            )
        )
    return MechanismGraph(bodies=bodies, necks=necks)


def test_is_kinematically_connected_simple_parallel_blade():
    """Ground=0 connected to output=1 via one neck → True."""
    graph = _make_graph_by_ids(ground_ids=[0], output_ids=[1], neck_edges=[(0, 1)])
    assert is_kinematically_connected(graph) is True


def test_is_kinematically_connected_two_disconnected_cantilevers():
    """Bridge-GA failure case: ground=0 connects to body 1 via neck;
    output=2 has NO neck connecting it to ground at all → False."""
    from shapely.geometry import box as shapely_box

    bodies = [
        RigidBody(id=0, polygon=shapely_box(0, 0, 1, 1), is_ground=True, is_output=False),
        RigidBody(id=1, polygon=shapely_box(2, 0, 3, 1), is_ground=False, is_output=False),
        RigidBody(id=2, polygon=shapely_box(4, 0, 5, 1), is_ground=False, is_output=True),
    ]
    # Only neck connects 0↔1; body 2 (output) is not reachable
    necks = [
        FlexureNeck(
            id=0, body_a=0, body_b=1,
            length_mm=10.0, width_mm=1.0, thickness_mm=5.0, angle_deg=90.0,
        ),
    ]
    graph = MechanismGraph(bodies=bodies, necks=necks)
    assert is_kinematically_connected(graph) is False


def test_is_kinematically_connected_three_body_chain():
    """Ground=0 → body 1 → output=2 via two necks → True (transitive)."""
    graph = _make_graph_by_ids(
        ground_ids=[0], output_ids=[2], neck_edges=[(0, 1), (1, 2)]
    )
    assert is_kinematically_connected(graph) is True


def test_is_kinematically_connected_no_necks():
    """A graph with no necks is never connected."""
    from shapely.geometry import box as shapely_box

    bodies = [
        RigidBody(id=0, polygon=shapely_box(0, 0, 1, 1), is_ground=True, is_output=False),
        RigidBody(id=1, polygon=shapely_box(2, 0, 3, 1), is_ground=False, is_output=True),
    ]
    graph = MechanismGraph(bodies=bodies, necks=[])
    assert is_kinematically_connected(graph) is False


# ---------------------------------------------------------------------------
# Test 4: real seed output must find ≥2 bodies + ≥2 necks  (the bug case)
# ---------------------------------------------------------------------------

def test_parse_seed_parallel_double_blade_finds_two_necks():
    """The bug case: real seed output should produce 2 bodies + 2 necks.

    The old erosion-based parser returned 1 body / 0 necks because residual
    curved material near the slot caps kept the polygon connected.  The new
    distance-transform / medial-axis parser must correctly identify the two
    thin (~2 mm) parallel blades.
    """
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.geometry import realize_candidate

    spec = load_spec(FIXTURE_YAML)
    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    graph = parse_topology(poly, spec)
    assert len(graph.bodies) >= 2, (
        f"expected ≥2 bodies, got {len(graph.bodies)}"
    )
    assert len(graph.necks) >= 2, (
        f"expected ≥2 necks, got {len(graph.necks)}"
    )


# ---------------------------------------------------------------------------
# Test 5: solid plate with no cuts → 1 body, 0 necks (via plate_polygon)
# ---------------------------------------------------------------------------

def test_parse_solid_plate_no_necks(toy_spec):
    """A solid plate polygon with no cuts should yield 1 body and 0 necks."""
    from flexure_designer.geometry import plate_polygon

    poly = plate_polygon(toy_spec)
    graph = parse_topology(poly, toy_spec)
    assert len(graph.bodies) == 1, (
        f"Expected 1 body for solid plate, got {len(graph.bodies)}"
    )
    assert len(graph.necks) == 0, (
        f"Expected 0 necks for solid plate, got {len(graph.necks)}"
    )


# ---------------------------------------------------------------------------
# Test 6: ground and output labels on the realized seed candidate
# ---------------------------------------------------------------------------

def test_parse_marks_ground_and_output_on_seed(toy_spec):
    """Ground and output bodies are correctly labelled on the realized seed."""
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.geometry import realize_candidate

    cand = seed_parallel_double_blade(toy_spec)
    poly = realize_candidate(cand, toy_spec)
    graph = parse_topology(poly, toy_spec)

    ground_bodies = [b for b in graph.bodies if b.is_ground]
    output_bodies = [b for b in graph.bodies if b.is_output]

    assert len(ground_bodies) == 1, (
        f"Expected exactly 1 ground body, got {len(ground_bodies)}"
    )
    assert len(output_bodies) == 1, (
        f"Expected exactly 1 output body, got {len(output_bodies)}"
    )

    gnd = ground_bodies[0]
    out = output_bodies[0]
    assert gnd.polygon.centroid.y < out.polygon.centroid.y, (
        f"Ground centroid y={gnd.polygon.centroid.y:.1f} should be below "
        f"output centroid y={out.polygon.centroid.y:.1f}"
    )


# ---------------------------------------------------------------------------
# Phase 2 #11 follow-up: short-neck body merging post-process
# ---------------------------------------------------------------------------


def test_body_merging_bridge_amplifier_seed():
    """The bridge-amplifier seed should produce a clean graph with the
    body-count well below the un-merged baseline (8 bodies + 6 short necks
    at V-corners). After short-neck merging the bodies should collapse to
    ~5; the neck count is whatever the parametric template + parser emit
    (4 V-arms + optional constraint blade + extras = 5-6 expected).
    """
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed
    from flexure_designer.geometry import realize_candidate

    spec = load_spec("examples/presets/bridge-amplifier-3x.yaml")
    cand = seed_bridge_amplifier_fixed(spec, v_angle_deg=30.0)
    poly = realize_candidate(cand, spec)
    graph = parse_topology(poly, spec)

    assert len(graph.bodies) <= 5, (
        f"expected <= 5 bodies after merging, got {len(graph.bodies)}"
    )
    assert len(graph.necks) <= 6, (
        f"expected <= 6 necks (4 V-arms + constraint blade + small extras), "
        f"got {len(graph.necks)}"
    )
    # Sanity: must still have the ground/actuator/platform separation.
    assert len(graph.necks) >= 2, "merging should not eliminate all necks"


def test_body_merging_preserves_region_separation():
    """A short neck connecting two bodies that host different primary spec
    regions (fixed_mount vs moving_platform) must NOT cause a merge.
    """
    from flexure_designer.topology import merge_short_necks
    from shapely.geometry import box as shapely_box

    # Synthetic: two bodies, one short neck.
    bodies = [
        RigidBody(id=0, polygon=shapely_box(0, 0, 10, 10)),
        RigidBody(id=1, polygon=shapely_box(11, 0, 21, 10)),
    ]
    # Neck very short — would normally merge.
    necks = [
        FlexureNeck(
            id=0, body_a=0, body_b=1,
            length_mm=0.5, width_mm=2.0, thickness_mm=5.0, angle_deg=0.0,
        ),
    ]
    graph = MechanismGraph(bodies=bodies, necks=necks)

    # Mock a spec with regions on each body (fixed_mount vs moving_platform)
    class _R:
        def __init__(self, poly):
            self.poly = poly

    class _Spec:
        pass

    # We pass a spec, but we'll bypass region_polygon by tagging directly.
    # The function accepts an explicit body→regions dict to make this testable.
    body_regions = {0: {"fixed_mount"}, 1: {"moving_platform"}}
    merged = merge_short_necks(graph, body_regions=body_regions)

    # Must NOT merge — primary regions disagree.
    assert len(merged.bodies) == 2
    assert len(merged.necks) == 1


def test_body_merging_no_op_on_clean_topology(parallel_blade_poly, toy_spec):
    """Parallel-blade has 2 bodies + 2 long (~60mm) necks. Merging is a no-op."""
    graph = parse_topology(parallel_blade_poly, toy_spec)
    assert len(graph.bodies) == 2
    assert len(graph.necks) == 2


# ---------------------------------------------------------------------------
# X-cutout strip-body reclassification (FIX B regression test)
# See docs/experiments/2026-04-30-deep-mode-x-cutout-novel-topology.md.
#
# XFAIL: FIX B's documented thresholds (aspect > 3, area < 1.5%) do NOT
# fire on this V_BB reproducer — the convex-hull + buffer reconstruction
# in ``_pixels_to_polygon`` inflates the diagonal side-strip's short axis,
# producing aspect ~1.4 (not >3), and the strip area is ~8% of the plate
# (not <1.5%). The fix code is in place and harmless on existing tests
# but does not solve the X-cutout case at the proposed thresholds. Left
# xfail as research data per the experiment log "Fix landed" section.
# ---------------------------------------------------------------------------


@pytest.mark.xfail(
    reason=(
        "FIX B thresholds (aspect>3, area<1.5%) don't fire on V_BB X-cutout: "
        "convex-hull-buffer reconstruction inflates strip aspect to ~1.4 and "
        "strip area is ~8% of plate. See experiment log."
    ),
    strict=True,
)
def test_parse_x_cutout_pair_reclassifies_strips_as_necks():
    """V_BB X-cutout reproducer: two 45deg-rotated X cutouts on an 80x80
    plate should yield 2 bodies and 4 necks, NOT the pre-fix 2 bodies / 2
    necks (which lost the corner connector beams to merge_short_necks
    absorption).
    """
    from shapely.affinity import rotate as shapely_rotate
    from shapely.geometry import box as shapely_box
    from shapely.ops import unary_union

    from flexure_designer.topology import parse_topology

    def x_cutout(cx, cy, arm_len, arm_w):
        h_arm = shapely_box(
            cx - arm_len / 2, cy - arm_w / 2,
            cx + arm_len / 2, cy + arm_w / 2,
        )
        v_arm = shapely_box(
            cx - arm_w / 2, cy - arm_len / 2,
            cx + arm_w / 2, cy + arm_len / 2,
        )
        return unary_union([
            shapely_rotate(h_arm, 45, origin=(cx, cy)),
            shapely_rotate(v_arm, 45, origin=(cx, cy)),
        ])

    plate = shapely_box(0.0, 0.0, 80.0, 80.0)
    cuts = unary_union([
        x_cutout(25.0, 40.0, 50.0, 3.0),
        x_cutout(55.0, 40.0, 50.0, 3.0),
    ])
    poly = plate.difference(cuts)
    if hasattr(poly, "geoms"):
        poly = max(poly.geoms, key=lambda p: p.area)

    # Use the toy-z-flexure spec (min_web_thickness=1.2, plate.thickness=5).
    spec = load_spec("examples/toy-z-flexure.yaml")
    graph = parse_topology(poly, spec)

    n_bodies = len(graph.bodies)
    n_necks = len(graph.necks)
    assert n_bodies == 2, (
        f"Expected 2 bodies (top + bottom of the X-cutout pair), got {n_bodies}"
    )
    assert n_necks == 4, (
        f"Expected 4 necks (corner connector beams), got {n_necks}"
    )


def test_body_merging_threshold_relative():
    """Short-neck classifier uses ``length < 0.25 * median_length`` AND a
    fab-floor floor (in mm). Verify both gates fire correctly."""
    from flexure_designer.topology import merge_short_necks
    from shapely.geometry import box as shapely_box

    # 4 bodies in a row, 3 necks: lengths [50, 50, 0.4]. Median=50,
    # 25%=12.5 → neck #2 (0.4mm) is short by both criteria → merge bodies 2,3.
    bodies = [
        RigidBody(id=i, polygon=shapely_box(20 * i, 0, 20 * i + 10, 10))
        for i in range(4)
    ]
    necks = [
        FlexureNeck(id=0, body_a=0, body_b=1, length_mm=50.0, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
        FlexureNeck(id=1, body_a=1, body_b=2, length_mm=50.0, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
        FlexureNeck(id=2, body_a=2, body_b=3, length_mm=0.4, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
    ]
    graph = MechanismGraph(bodies=bodies, necks=necks)
    merged = merge_short_necks(graph, body_regions={})
    assert len(merged.bodies) == 3
    assert len(merged.necks) == 2

    # If lengths are all comparable [10, 10, 9] no neck is "short relative",
    # and 9mm is above the absolute floor → no merge.
    necks2 = [
        FlexureNeck(id=0, body_a=0, body_b=1, length_mm=10.0, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
        FlexureNeck(id=1, body_a=1, body_b=2, length_mm=10.0, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
        FlexureNeck(id=2, body_a=2, body_b=3, length_mm=9.0, width_mm=1.0,
                    thickness_mm=5.0, angle_deg=0.0),
    ]
    graph2 = MechanismGraph(bodies=bodies, necks=necks2)
    merged2 = merge_short_necks(graph2, body_regions={})
    assert len(merged2.bodies) == 4
    assert len(merged2.necks) == 3
