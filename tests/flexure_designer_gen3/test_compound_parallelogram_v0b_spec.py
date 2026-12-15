"""Q-CP-1 Option B: compound_parallelogram_v0b spec validation."""


def test_v0b_spec_has_four_passive_bodies_plus_one_mount_region():
    from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
    spec = compound_parallelogram_v0b_spec()
    passive_names = {b.name for b in spec.passive_bodies}
    assert passive_names == {"junction_left", "junction_right", "input", "output"}
    # The mount is anonymous at the spec level (a Region entry under `mounts`).
    assert len(spec.mounts) == 1


def test_v0b_spec_junction_bodies_are_grounded_reaction():
    from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
    spec = compound_parallelogram_v0b_spec()
    jl = next(b for b in spec.passive_bodies if b.name == "junction_left")
    jr = next(b for b in spec.passive_bodies if b.name == "junction_right")
    assert jl.role == "grounded_reaction"
    assert jr.role == "grounded_reaction"


def test_v0b_spec_motion_transforms_never_reference_junction_bodies():
    """R7 invariant: motion_transforms never measure on grounded_reaction bodies."""
    from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
    spec = compound_parallelogram_v0b_spec()
    for mt in spec.motion_transforms:
        assert mt.input_port not in ("junction_left", "junction_right")
        assert mt.output_port not in ("junction_left", "junction_right")


def test_v0b_spec_regions_inside_domain():
    from flexure_designer_gen3.compound_parallelogram_v0b import compound_parallelogram_v0b_spec
    spec = compound_parallelogram_v0b_spec()
    for body in spec.passive_bodies:
        r = body.region
        assert 0.0 <= r.x0 < r.x1 <= spec.domain_width_mm
        assert 0.0 <= r.y0 < r.y1 <= spec.domain_height_mm
    for region in spec.mounts:
        assert 0.0 <= region.x0 < region.x1 <= spec.domain_width_mm
        assert 0.0 <= region.y0 < region.y1 <= spec.domain_height_mm
