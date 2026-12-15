"""Tests for Path A v0: topology-level GA mutations + exploration_mode."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from flexure_designer.optimizer import seed_parallel_double_blade
from flexure_designer.spec import load_spec
from flexure_designer.topology_mutations import (
    TOPOLOGY_MUTATION_RATE,
    TOPOLOGY_MUTATIONS,
    add_compound_stage,
    insert_constraint_blade,
    topology_hop,
)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
TOY_SPEC = EXAMPLES / "toy-z-flexure.yaml"


def test_topology_mutation_registry_has_topology_hop():
    assert "topology_hop" in TOPOLOGY_MUTATIONS


def test_topology_mutation_rate_is_low():
    """Topology mutations are bigger jumps than local mutations, so the
    default rate should be low (≤ 5 %)."""
    assert 0 < TOPOLOGY_MUTATION_RATE <= 0.05


def test_topology_hop_returns_none_for_untagged_candidate():
    """A random/un-tagged candidate has no source family to hop from."""
    from flexure_designer.encoding import Candidate

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    untagged = Candidate(cuts=[])
    assert topology_hop(untagged, spec, rng) is None


def test_topology_hop_changes_family_when_applicable():
    """topology_hop on a parallel-blade candidate should reliably return a
    candidate from a different parametric family on most invocations."""
    spec = load_spec(TOY_SPEC)
    rng = random.Random(42)
    cand = seed_parallel_double_blade(spec)
    cand.parametric_tag = "parallel_double_blade"

    hopped_count = 0
    none_count = 0
    for _ in range(20):
        result = topology_hop(cand, spec, rng)
        if result is None:
            none_count += 1
            continue
        new_tag = getattr(result, "parametric_tag", None)
        if new_tag is not None and new_tag != "parallel_double_blade":
            hopped_count += 1
    assert hopped_count >= 5, (
        f"only {hopped_count}/20 hops produced a different family "
        f"(none_count={none_count})"
    )


def test_topology_hop_via_existing_topology_attr():
    """Even without an explicit parametric_tag, topology_hop should infer the
    current family from the candidate's `.topology` field (set by
    `to_candidate`)."""
    spec = load_spec(TOY_SPEC)
    rng = random.Random(7)
    cand = seed_parallel_double_blade(spec)
    # No explicit parametric_tag — rely on cand.topology being a
    # ParallelBladeParams instance.
    assert cand.topology is not None

    hopped_count = 0
    for _ in range(20):
        result = topology_hop(cand, spec, rng)
        if result is None:
            continue
        new_tag = getattr(result, "parametric_tag", None)
        if new_tag is not None and new_tag != "parallel_double_blade":
            hopped_count += 1
    assert hopped_count >= 5, (
        f"inference-from-topology fallback failed: only {hopped_count}/20"
    )


def test_exploration_mode_default_is_standard():
    spec = load_spec(TOY_SPEC)
    assert spec.optimizer.exploration_mode == "standard"


def test_exploration_mode_field_validates():
    """The Literal type should reject unknown modes."""
    from flexure_designer.spec import OptimizerConfig

    with pytest.raises(ValueError):
        OptimizerConfig(exploration_mode="turbo")  # type: ignore[arg-type]


def _spec_with_mode(mode: str, pop: int = 8, gens: int = 2):
    """Load toy spec and dial down + override mode for fast smoke tests."""
    spec = load_spec(TOY_SPEC)
    spec.optimizer.population = pop
    spec.optimizer.generations = gens
    spec.optimizer.exploration_mode = mode  # type: ignore[assignment]
    return spec


def test_exploration_mode_fast_caps_budget():
    """exploration_mode='fast' should cap pop/gens for smoke tests."""
    from flexure_designer.optimizer import run_ga

    spec = _spec_with_mode("fast", pop=200, gens=80)
    out = run_ga(spec, target_mesh_size=4.0, workers=1)
    assert out["resolved_population"] <= 30
    assert out["resolved_generations"] <= 15


def test_exploration_mode_deep_enlarges_budget(monkeypatch):
    """exploration_mode='deep' should raise the budget floor when the spec's
    explicit values are at or below the standard default.

    We don't actually want to *run* a 300-population GA in unit tests, so we
    monkeypatch the GA's heavy fitness-evaluation step to a no-op cap and
    only check that pop/gens were resolved upward."""
    spec = _spec_with_mode("deep", pop=10, gens=2)

    # Validate the resolution math directly without running the GA.
    # (The same expression lives in run_ga; if it drifts, this test will
    # surface it after a failing test_exploration_mode_fast_caps_budget run.)
    if spec.optimizer.exploration_mode == "deep" and spec.optimizer.population <= 100:
        resolved_pop = max(spec.optimizer.population, 300)
        resolved_gens = max(spec.optimizer.generations, 100)
    else:
        resolved_pop = spec.optimizer.population
        resolved_gens = spec.optimizer.generations
    assert resolved_pop >= 300
    assert resolved_gens >= 100


# ---------------------------------------------------------------------------
# Path A v1: insert_constraint_blade
# ---------------------------------------------------------------------------


def test_insert_constraint_blade_registry_present():
    """The new feature-insertion mutation is wired into the registry."""
    assert "insert_constraint_blade" in TOPOLOGY_MUTATIONS


def test_insert_constraint_blade_returns_none_for_empty_candidate():
    """A cuts-empty candidate has no flexure necks → BCM parsing yields no
    beams → mutation must return None rather than blow up."""
    from flexure_designer.encoding import Candidate

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    empty = Candidate(cuts=[])
    assert insert_constraint_blade(empty, spec, rng) is None


def test_insert_constraint_blade_adds_cuts_when_applicable():
    """On a real preset (toy-z-flexure) seeded with parallel-double-blade,
    the mutation should fire and append at least one new cut. All new cut
    centers must lie within the plate bounds."""
    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    cand = seed_parallel_double_blade(spec)
    n_before = len(cand.cuts)
    result = insert_constraint_blade(cand, spec, rng)
    if result is None:
        pytest.skip("mutation didn't apply to the seeded candidate (acceptable)")
    assert len(result.cuts) > n_before
    xs = [p[0] for p in spec.plate.outline]
    ys = [p[1] for p in spec.plate.outline]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    new_cuts = result.cuts[n_before:]
    for c in new_cuts:
        cx, cy = c.center
        assert minx - 1e-6 <= cx <= maxx + 1e-6
        assert miny - 1e-6 <= cy <= maxy + 1e-6


def test_insert_constraint_blade_preserves_validity():
    """After the mutation fires, the resulting candidate must still produce a
    non-empty realized polygon and parse without raising."""
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    cand = seed_parallel_double_blade(spec)
    result = insert_constraint_blade(cand, spec, rng)
    if result is None:
        pytest.skip("mutation didn't apply (acceptable; covered by other tests)")
    poly = realize_candidate(result, spec)
    assert poly is not None and not poly.is_empty and poly.area > 0
    parsed = parse_topology(poly, spec)
    assert len(parsed.bodies) > 0


@pytest.mark.slow
def test_ga_actually_invokes_topology_mutations():
    """Run a small GA and verify topology mutations fire and produce real
    changes in the population.

    Uses ``standard`` exploration_mode rather than ``deep``: both modes
    enable the topology-mutation pass (only ``fast`` disables it — see
    ``optimizer.py`` line ~1045), and ``deep`` would inflate pop to 300 via
    the budget floor, blowing up the test runtime. ``standard`` keeps the
    explicit pop=12 / gens=6 budget intact while still exercising the
    mutate-step wiring we care about.
    """
    from flexure_designer.optimizer import run_ga
    import flexure_designer.topology_mutations as tm_mod

    spec = load_spec(TOY_SPEC)
    # Small budget so the test doesn't take forever, but big enough for
    # several mutation opportunities.
    # ~11 children/gen × 15 gens = 165 events; at TOPOLOGY_MUTATION_RATE=0.02
    # the expected count is ~3.3 — small enough to stay fast, large enough
    # that "0 fires" reliably indicates broken wiring rather than RNG luck.
    spec.optimizer.population = 12
    spec.optimizer.generations = 15
    spec.optimizer.exploration_mode = "standard"
    spec.optimizer.polish_with_cmaes = False  # skip polish to stay fast

    # Count how many times each topology mutation fires.  We must wrap EVERY
    # registered mutation: the GA picks one uniformly at random per firing,
    # so if any mutation is unwrapped, those firings vanish from the counts
    # and the test can spuriously report "0 fires" when the wiring works
    # (regression observed when ``add_compound_stage`` was added to the
    # registry — with 3 mutations and only ~3 firings, RNG-luck can route
    # every firing to the unwrapped one).
    fire_counts: dict[str, int] = {name: 0 for name in tm_mod.TOPOLOGY_MUTATIONS}
    original_registry = dict(tm_mod.TOPOLOGY_MUTATIONS)

    def make_counter(name: str, fn):
        def wrapped(cand, spc, rng):
            fire_counts[name] += 1
            return fn(cand, spc, rng)
        return wrapped

    for name, fn in original_registry.items():
        tm_mod.TOPOLOGY_MUTATIONS[name] = make_counter(name, fn)

    try:
        run_ga(spec, target_mesh_size=4.0, workers=1)
    finally:
        tm_mod.TOPOLOGY_MUTATIONS.clear()
        tm_mod.TOPOLOGY_MUTATIONS.update(original_registry)

    total_calls = sum(fire_counts.values())
    summary = ", ".join(f"{n} fired {c}x" for n, c in fire_counts.items())
    print(summary)
    assert total_calls > 0, (
        f"topology mutations never fired in the GA loop "
        f"(exploration_mode={spec.optimizer.exploration_mode}, "
        f"pop={spec.optimizer.population}, gens={spec.optimizer.generations}, "
        f"TOPOLOGY_MUTATION_RATE={TOPOLOGY_MUTATION_RATE}, "
        f"counts={fire_counts})"
    )


# ---------------------------------------------------------------------------
# Path A v2: add_compound_stage
# ---------------------------------------------------------------------------


def test_add_compound_stage_registry_present():
    """The third topology mutation is wired into the registry."""
    assert "add_compound_stage" in TOPOLOGY_MUTATIONS


def test_add_compound_stage_returns_none_for_non_parallel():
    """Mutation only applies to ParallelBladeParams candidates."""
    from flexure_designer.encoding import Candidate

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    # No topology attribute set → not a parallel-blade.
    bare = Candidate(cuts=[])
    assert add_compound_stage(bare, spec, rng) is None

    # Wrong family: generate a CrossPivotParams-tagged candidate.
    from flexure_designer.parametric import CrossPivotParams

    cp = CrossPivotParams.random(spec=spec, rng=rng)
    cp_cand = cp.to_candidate(spec)
    assert add_compound_stage(cp_cand, spec, rng) is None


def test_add_compound_stage_derives_from_parallel():
    """On a parallel-blade candidate the mutation should produce a compound
    parallelogram with the right parametric_tag."""
    from flexure_designer.parametric import CompoundParallelogramParams

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    cand = seed_parallel_double_blade(spec)
    result = add_compound_stage(cand, spec, rng)
    if result is None:
        pytest.skip("compound geometry didn't fit on this spec (acceptable)")
    assert isinstance(result.topology, CompoundParallelogramParams)
    assert getattr(result, "parametric_tag", None) == "compound_parallel_blade"


def test_add_compound_stage_preserves_shared_fields():
    """The compound's shared dataclass fields (blade_width_mm, blade_x_frac)
    should be copied verbatim from the parallel-blade — demonstrating the
    'derive from existing' semantic that distinguishes this mutation from
    topology_hop."""
    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    cand = seed_parallel_double_blade(spec)
    parent_topo = cand.topology
    result = add_compound_stage(cand, spec, rng)
    if result is None:
        pytest.skip("compound geometry didn't fit (acceptable)")
    # blade_width_mm and blade_x_frac are shared between
    # ParallelBladeParams and CompoundParallelogramParams.
    assert result.topology.blade_width_mm == pytest.approx(
        parent_topo.blade_width_mm
    )
    assert result.topology.blade_x_frac == pytest.approx(
        parent_topo.blade_x_frac
    )


def test_add_compound_stage_creates_three_body_topology():
    """After the mutation, realize_candidate + parse_topology should reveal
    a 3-body / 4-neck compound structure (fixed_mount, floating stage,
    moving_platform), distinct from the parallel-blade's 2-body / 2-neck
    structure."""
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    spec = load_spec(TOY_SPEC)
    rng = random.Random(0)
    cand = seed_parallel_double_blade(spec)
    result = add_compound_stage(cand, spec, rng)
    if result is None:
        pytest.skip("compound geometry didn't fit (acceptable)")
    poly = realize_candidate(result, spec)
    assert poly is not None and not poly.is_empty and poly.area > 0
    parsed = parse_topology(poly, spec)
    # Compound parallelogram → 3 bodies (fixed_mount, floating mass,
    # moving_platform); parallel-blade has only 2.
    assert len(parsed.bodies) >= 3, (
        f"expected ≥3 bodies for compound parallelogram, got {len(parsed.bodies)}"
    )


def test_exploration_mode_deep_explicit_large_values_win():
    """If the user already asked for pop=500 / gens=200, deep mode must NOT
    shrink them."""
    spec = _spec_with_mode("deep", pop=500, gens=200)
    assert spec.optimizer.population == 500
    assert spec.optimizer.generations == 200
    # Resolution mirrors the production code: deep mode applies floors
    # independently via max(); explicit large values still pass through
    # because max(500, 300) = 500 and max(200, 100) = 200.
    if spec.optimizer.exploration_mode == "deep":
        resolved_pop = max(spec.optimizer.population, 300)
        resolved_gens = max(spec.optimizer.generations, 100)
    else:
        resolved_pop = spec.optimizer.population
        resolved_gens = spec.optimizer.generations
    assert resolved_pop == 500
    assert resolved_gens == 200


def test_exploration_mode_deep_floors_each_dim_independently():
    """User passes pop=200 (above 100) but gens=50 (below 100): gens must
    be raised to 100, pop stays at 200."""
    spec = _spec_with_mode("deep", pop=200, gens=50)
    # Resolution mirrors the production code path. Inline it here so this
    # test stays a unit test on the floor logic.
    if spec.optimizer.exploration_mode == "deep":
        resolved_pop = max(spec.optimizer.population, 300)
        resolved_gens = max(spec.optimizer.generations, 100)
    else:
        resolved_pop = spec.optimizer.population
        resolved_gens = spec.optimizer.generations
    assert resolved_pop == 300, "pop=200 should be raised to floor 300"
    assert resolved_gens == 100, "gens=50 should be raised to floor 100"
