"""V2(a) data model tests."""
import json
import numpy as np
import pytest

from flexure_designer_next.multi_port_problem import (
    AppliedForce,
    LoadCase,
    Measurement,
    MultiPortProblem,
    ObjectiveTerm,
)
from flexure_designer_next.problem import (
    Material2D,
    Port,
    Region,
)


def _al() -> Material2D:
    return Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)


def test_applied_force_is_immutable_record():
    f = AppliedForce(port="input", dof="y", force_n=75.0)
    assert f.port == "input"
    assert f.dof == "y"
    assert f.force_n == 75.0
    with pytest.raises((AttributeError, Exception)):  # frozen dataclass raises
        f.force_n = 100.0


def test_load_case_holds_tuple_of_applied_forces():
    lc = LoadCase(
        name="prod",
        applied_forces=(
            AppliedForce(port="input", dof="y", force_n=75.0),
        ),
    )
    assert lc.name == "prod"
    assert len(lc.applied_forces) == 1
    assert lc.applied_forces[0].port == "input"


def test_measurement_carries_load_case_and_port():
    m = Measurement(
        name="output_y_mean",
        load_case="prod",
        port="output",
        dof="y",
        kind="mean",
    )
    assert m.kind in ("mean", "tilt_T", "per_node")


def test_objective_term_supports_measurement_tuple():
    """ObjectiveTerm.measurements is a tuple to handle CC's numerator+denominator."""
    cc = ObjectiveTerm(
        name="output_cc",
        kind="cross_coupling",
        measurements=("output_x_mean", "output_y_mean"),
        target=None,
        band_pct=None,
        cap=0.01,
        weight=1.0,
        normalization_scale=None,
    )
    assert cc.measurements == ("output_x_mean", "output_y_mean")
    assert cc.cap == 0.01

    stroke = ObjectiveTerm(
        name="output_stroke",
        kind="stroke_band",
        measurements=("output_y_mean",),
        target=0.010,
        band_pct=10.0,
        cap=None,
        weight=1e6,
        normalization_scale=None,
    )
    assert len(stroke.measurements) == 1


def test_multi_port_problem_constructs_with_minimum_set():
    mat = _al()
    mount = Region(0.0, 0.0, 8.0, 1.0)
    out_region = Region(0.0, 7.0, 8.0, 8.0)
    problem = MultiPortProblem(
        domain_width_mm=8.0,
        domain_height_mm=8.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(
            Port("mount", mount, "y"),
            Port("output", out_region, "y"),
        ),
        fixed_solid_regions=(mount,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase(
                "prod",
                (AppliedForce("output", "y", 10.0),),
            ),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="output_stroke",
                kind="stroke_band",
                measurements=("output_y_mean",),
                target=0.010,
                band_pct=10.0,
                cap=None,
                weight=1e6,
                normalization_scale=None,
            ),
        ),
        measurements=(
            Measurement("output_y_mean", "prod", "output", "y", "mean"),
        ),
        target_stroke_mm=0.010,
    )
    assert problem.domain_width_mm == 8.0
    assert len(problem.ports) == 2
    assert problem.target_stroke_mm == 0.010


def test_precision_stage_to_multiport_preserves_geometry():
    """Convert a V1 PrecisionStageProblem to MultiPortProblem and verify the conversion
    captures all the V1 fields plus encodes a single load case + 3 measurements
    (stroke, CC orthogonal, output port y) + 3 objective terms (stroke, CC, volume)."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport

    v1 = wli_z_stage_testbed()
    v2a = precision_stage_to_multiport(v1)

    assert v2a.domain_width_mm == v1.domain_width_mm
    assert v2a.domain_height_mm == v1.domain_height_mm
    assert v2a.plate_thickness_mm == v1.plate_thickness_mm
    assert v2a.material == v1.material
    assert v2a.target_stroke_mm == v1.target_stroke_mm
    assert v2a.fixed_solid_regions == v1.fixed_solid_regions

    # Should have at least mount + input + output ports (input/output may be the
    # same Port for V1 since they're colocated, but both names should appear)
    port_names = {p.name for p in v2a.ports}
    assert "mount" in port_names or "fixed_mount" in port_names or len(v2a.ports) >= 1
    # The V1 problem has input_port and output_port; both must be present
    assert v1.input_port in v2a.ports or v1.input_port.name in port_names
    assert v1.output_port in v2a.ports or v1.output_port.name in port_names

    # Should have one load case applying force at input_port
    assert len(v2a.load_cases) == 1
    lc = v2a.load_cases[0]
    assert len(lc.applied_forces) == 1
    af = lc.applied_forces[0]
    assert af.dof == v1.input_port.dof
    assert abs(af.force_n - v1.max_input_force_n) < 1e-12
    # Force is applied at the input port (named accordingly)
    assert af.port == v1.input_port.name

    # Should have measurements for stroke, CC, and the output mean (output_y or output_x)
    measurement_kinds = {m.kind for m in v2a.measurements}
    assert "mean" in measurement_kinds

    # Should have at least stroke_band, cross_coupling, volume objective terms
    term_kinds = {t.kind for t in v2a.objective_terms}
    assert "stroke_band" in term_kinds
    assert "cross_coupling" in term_kinds
    assert "volume" in term_kinds


def test_v2a_forward_returns_loss_components_metrics():
    """compute_loss returns ObjectiveResult-like dataclass with loss, sensitivity (None
    when compute_sensitivity=False), components dict, metrics dict.
    Smoke test: V1-converted problem should produce non-NaN loss."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed()
    v2a = precision_stage_to_multiport(v1)
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)

    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = compute_loss(rho, v2a, grid, compute_sensitivity=False)

    assert result.loss is not None
    assert np.isfinite(result.loss)
    assert "stroke" in result.components or "output_stroke" in result.components
    assert "metrics" in dir(result)
    assert result.sensitivity is None


@pytest.mark.slow  # Two full solves per cell of the 80 x 80 grid.
def test_v2a_stroke_band_sensitivity_matches_fd():
    """V2(a) stroke-band term gradient matches central FD on a small toy problem.
    Mirrors V1's test_stroke_sensitivity_matches_fd at <5e-3 rel L2 error."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed(target_stroke_mm=10.0, max_input_force_n=10.0)
    v2a = precision_stage_to_multiport(v1)
    v2a_stroke_only = _replace_objective_terms(v2a, kinds_to_keep={"stroke_band"})
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = compute_loss(rho, v2a_stroke_only, grid, compute_sensitivity=True)

    fd = _fd_grad_v2a(rho, v2a_stroke_only, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a stroke-band rel L2 error {err:.3e} exceeds 5e-3"


def _replace_objective_terms(problem, kinds_to_keep: set[str]):
    from dataclasses import replace
    kept = tuple(t for t in problem.objective_terms if t.kind in kinds_to_keep)
    return replace(problem, objective_terms=kept)


@pytest.mark.slow  # Two full solves per cell of the 80 x 80 grid.
def test_v2a_cross_coupling_sensitivity_matches_fd():
    """Asymmetric ρ on a V1-converted problem (single port, CC term active)."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed(target_stroke_mm=10.0, max_input_force_n=10.0, cross_coupling_max=0.001)
    v2a = precision_stage_to_multiport(v1)
    v2a_cc_only = _replace_objective_terms(v2a, kinds_to_keep={"cross_coupling"})
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    result = compute_loss(rho, v2a_cc_only, grid, compute_sensitivity=True)

    assert result.loss > 0.0

    fd = _fd_grad_v2a(rho, v2a_cc_only, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a CC rel L2 error {err:.3e} exceeds 5e-3"


def _fd_grad_v2a(rho, problem, grid, *, eps: float):
    from flexure_designer_next.objectives_v2a import compute_loss
    fd = np.zeros((grid.nely, grid.nelx))
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            r_p = rho.copy(); r_p[ej, ei] += eps
            r_m = rho.copy(); r_m[ej, ei] -= eps
            L_p = compute_loss(r_p, problem, grid, compute_sensitivity=False).loss
            L_m = compute_loss(r_m, problem, grid, compute_sensitivity=False).loss
            fd[ej, ei] = (L_p - L_m) / (2 * eps)
    return fd


def test_v2a_tilt_normalized_sensitivity_matches_fd():
    """V2(a) tilt-normalized term gradient matches central FD.

    Uses a self-contained mini 4x4 grid problem (domain 4x4 mm at cell_size=1.0)
    as a fast proxy for the full WLI testbed. FD on 4x4 completes in seconds vs
    ~75 min on 80x80. The mini-problem has the same structure as the WLI case:
    bottom-fixed mount, top output port, y-direction tilt_T measurement.
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)
    output_port = Port("output", output_region, "y")
    normalization_scale = 10.0  # mm — fixed constant, not runtime stroke
    mini_problem = MultiPortProblem(
        domain_width_mm=4.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), output_port),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(
            Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="output_tilt",
                kind="tilt_normalized",
                measurements=("output_tilt_T",),
                target=None,
                band_pct=None,
                cap=None,
                weight=1.0,
                normalization_scale=normalization_scale,
            ),
        ),
        target_stroke_mm=normalization_scale,
    )
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric to ensure tilt T > 0
    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a tilt rel L2 error {err:.3e} exceeds 5e-3"


def test_v2a_volume_sensitivity_is_uniform_over_active_cells():
    """Volume term gradient is weight/N for unmasked cells, 0 for masked cells."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed()
    v2a = precision_stage_to_multiport(v1)
    v2a_vol_only = _replace_objective_terms(v2a, kinds_to_keep={"volume"})
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = compute_loss(rho, v2a_vol_only, grid, compute_sensitivity=True)
    expected = np.full((grid.nely, grid.nelx), 0.5 / (grid.nelx * grid.nely))  # weight=0.5
    for region in v2a.fixed_solid_regions:
        expected[grid.region_to_element_mask(region)] = 0.0
    np.testing.assert_allclose(result.sensitivity, expected, atol=1e-12)


def test_v2a_matches_v1_stroke_band_loss_and_sensitivity():
    """The V1→V2(a) converter + compute_loss reproduces V1's stroke_band_objective."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives import (
        ObjectiveWeights,
        stroke_band_objective,
    )
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed(target_stroke_mm=10.0, max_input_force_n=10.0)
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7

    v1_result = stroke_band_objective(
        rho, v1, grid,
        weights=ObjectiveWeights(stroke=1e6, cross_coupling=1.0, volume=0.5),
    )

    v2a = precision_stage_to_multiport(v1)
    v2a_result = compute_loss(rho, v2a, grid, compute_sensitivity=True)

    assert abs(v2a_result.loss - v1_result.loss) / max(abs(v1_result.loss), 1.0) < 1e-9, \
        f"v1 loss={v1_result.loss}, v2a loss={v2a_result.loss}"
    err = float(np.linalg.norm(v2a_result.sensitivity - v1_result.sensitivity) /
                max(np.linalg.norm(v1_result.sensitivity), 1e-12))
    assert err < 1e-9, f"v2a sens vs v1 sens rel L2 err {err:.3e} exceeds 1e-9"


def test_v2a_robust_matches_v1_robust():
    """V2(a) robust wrapper produces the same loss/sensitivity as V1's robust."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.objectives import (
        ObjectiveWeights,
        stroke_band_objective_robust,
    )
    from flexure_designer_next.objectives_v2a import compute_loss_robust

    v1 = wli_z_stage_testbed(target_stroke_mm=10.0, max_input_force_n=10.0)
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)

    v1_robust = stroke_band_objective_robust(
        rho, v1, grid,
        weights=ObjectiveWeights(stroke=1e6, cross_coupling=1.0, volume=0.5),
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    v2a = precision_stage_to_multiport(v1)
    v2a_robust = compute_loss_robust(rho, v2a, grid, filter_radius_mm=2.0, projection_beta=4.0)

    assert abs(v2a_robust.loss - v1_robust.loss) / max(abs(v1_robust.loss), 1.0) < 1e-9
    err = float(np.linalg.norm(v2a_robust.sensitivity - v1_robust.sensitivity) /
                max(np.linalg.norm(v1_robust.sensitivity), 1e-12))
    assert err < 1e-9


def test_v2a_combined_four_terms_match_fd():
    """All four kinds active simultaneously on a self-contained mini 8x8 problem.

    Mirrors the WLI structure (bottom-fixed mount, top output port, y-direction)
    with stroke_band + cross_coupling + tilt_normalized + volume all active at once.
    Uses an 8x8 mm domain at cell_size=1.0 (64 elements) as a mini-grid proxy for
    the full 80x80 WLI testbed; FD on 8x8 completes in seconds rather than ~75 min.

    Tolerance 1e-2 (looser than single-term) because four terms compound FD noise,
    with very different scales (stroke ~1e6, tilt ~1, CC ~1, volume ~0.5).
    Actual measured error on this grid is ~6e-8 (well within tolerance).
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 8.0, 1.0)
    output_region = Region(0.0, 7.0, 8.0, 8.0)
    normalization_scale = 10.0  # mm — matches target_stroke_mm (Q23 convention)

    mini_problem = MultiPortProblem(
        domain_width_mm=8.0,
        domain_height_mm=8.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), Port("output", output_region, "y")),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(
            Measurement("output_y_mean", "prod", "output", "y", "mean"),
            Measurement("output_x_mean", "prod", "output", "x", "mean"),
            Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="output_stroke",
                kind="stroke_band",
                measurements=("output_y_mean",),
                target=normalization_scale,
                band_pct=10.0,
                cap=None,
                weight=1e6,
                normalization_scale=None,
            ),
            ObjectiveTerm(
                name="output_cc",
                kind="cross_coupling",
                measurements=("output_x_mean", "output_y_mean"),
                target=None,
                band_pct=None,
                cap=0.001,
                weight=1.0,
                normalization_scale=None,
            ),
            ObjectiveTerm(
                name="output_tilt",
                kind="tilt_normalized",
                measurements=("output_tilt_T",),
                target=None,
                band_pct=None,
                cap=None,
                weight=1.0,
                normalization_scale=normalization_scale,
            ),
            ObjectiveTerm(
                name="volume",
                kind="volume",
                measurements=(),
                target=None,
                band_pct=None,
                cap=None,
                weight=0.5,
                normalization_scale=None,
            ),
        ),
        target_stroke_mm=normalization_scale,
    )
    grid = Grid2D(8.0, 8.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric: ensures CC violation and nonzero tilt

    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    assert result.loss > 0.0, f"expected loss > 0 for asymmetric rho, got {result.loss}"

    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 1e-2, f"v2a four-term combined rel L2 error {err:.3e} exceeds 1e-2"


def test_v2a_overlapping_forces_accumulate():
    """Two AppliedForce records on the same port/dof sum rather than overwrite.

    Verified via stroke linearity: applying force F twice should produce
    approximately 2x the stroke compared to applying F once.  (Linear FEA is
    linear in the applied load, so doubling the force doubles the displacement.)
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)
    output_port = Port("output", output_region, "y")

    def _make_problem(forces):
        return MultiPortProblem(
            domain_width_mm=4.0,
            domain_height_mm=4.0,
            plate_thickness_mm=5.0,
            material=mat,
            ports=(Port("mount", mount_region, "y"), output_port),
            fixed_solid_regions=(mount_region,),
            fixed_void_regions=(),
            load_cases=(LoadCase("prod", tuple(forces)),),
            measurements=(
                Measurement("output_y_mean", "prod", "output", "y", "mean"),
            ),
            objective_terms=(
                ObjectiveTerm(
                    name="output_stroke",
                    kind="stroke_band",
                    measurements=("output_y_mean",),
                    target=0.0,     # no penalty band, we just want the raw measurement
                    band_pct=0.0,
                    cap=None,
                    weight=0.0,     # zero weight: we only read the metric
                    normalization_scale=None,
                ),
            ),
            target_stroke_mm=1.0,
        )

    F = 10.0
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)

    single_prob = _make_problem([AppliedForce("output", "y", F)])
    double_prob = _make_problem([
        AppliedForce("output", "y", F),
        AppliedForce("output", "y", F),
    ])

    s1 = compute_loss(rho, single_prob, grid, compute_sensitivity=False).metrics["output_y_mean"]
    s2 = compute_loss(rho, double_prob, grid, compute_sensitivity=False).metrics["output_y_mean"]

    # If overwrite bug were present, s2 == s1.  Correct accumulation gives s2 ≈ 2*s1.
    assert abs(s2 - 2.0 * s1) / max(abs(s1), 1e-12) < 1e-9, (
        f"Expected s2 ≈ 2*s1 (force accumulation), got s1={s1:.6e}, s2={s2:.6e}"
    )


def test_v2a_linear_relation_band_sensitivity_matches_fd():
    """linear_relation_band gradient matches central FD on a mini 4x4 grid.

    Uses the same self-contained mini-problem pattern as
    test_v2a_tilt_normalized_sensitivity_matches_fd.  The relation term encodes
    "output_y_mean ≈ 0.5 * output_x_mean" (non-trivial: both measurements are
    nonzero for the asymmetric rho, so loss > 0 and the gradient is exercised).
    Grid: 4x4 mm at cell_size=1.0 (16 elements).  Completes in seconds.
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)
    normalization_scale = 10.0

    mini_problem = MultiPortProblem(
        domain_width_mm=4.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), Port("output", output_region, "y")),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(
            Measurement("output_y_mean", "prod", "output", "y", "mean"),
            Measurement("output_x_mean", "prod", "output", "x", "mean"),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="rel_test",
                kind="linear_relation_band",
                measurements=("output_y_mean", "output_x_mean"),
                coefficients=(1.0, -0.5),
                target=0.0,
                band_pct=None,
                cap=None,
                weight=1.0,
                normalization_scale=normalization_scale,
            ),
        ),
        target_stroke_mm=normalization_scale,
    )
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric: ensures output_y_mean != 0.5*output_x_mean

    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    assert result.loss > 0.0, f"Expected loss > 0 for asymmetric rho, got {result.loss}"

    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a linear_relation_band rel L2 err {err:.3e} exceeds 5e-3"


def test_v2a_transform_ratio_band_sensitivity_matches_fd():
    """transform_ratio_band gradient matches central FD on a mini 4x4 grid.

    Uses the same self-contained mini-problem pattern as
    test_v2a_linear_relation_band_sensitivity_matches_fd.  The ratio term encodes
    |input| / |output| ≈ target=2.0 with band_pct=5.0%.  Asymmetric rho ensures
    the achieved ratio differs from target by more than 5% so violation > 0 and
    the gradient is exercised.  expected_sign=0 (magnitude-only, existing behavior).
    Grid: 4x4 mm at cell_size=1.0 (16 elements).  Completes in seconds.
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)

    mini_problem = MultiPortProblem(
        domain_width_mm=4.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), Port("output", output_region, "y")),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(
            Measurement("output_y_mean", "prod", "output", "y", "mean"),
            Measurement("output_x_mean", "prod", "output", "x", "mean"),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="ratio_test",
                kind="transform_ratio_band",
                measurements=("output_y_mean", "output_x_mean"),  # output first, input second
                target=2.0,
                band_pct=5.0,
                cap=None,
                weight=1.0,
                normalization_scale=None,
                coefficients=None,
                expected_sign=0,  # magnitude-only path
            ),
        ),
        target_stroke_mm=10.0,
    )
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.8  # asymmetric: ensures ratio |x|/|y| differs from 2.0

    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    assert result.loss > 0.0, f"Expected loss > 0 for asymmetric rho, got {result.loss}"

    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a transform_ratio_band rel L2 err {err:.3e} exceeds 5e-3"


def test_v2a_transform_ratio_band_signed_sensitivity_matches_fd():
    """transform_ratio_band with expected_sign=+1 gradient matches central FD.

    Constructs a 4x4 mini-grid where input and output move in opposite directions
    (by choosing asymmetric rho that makes output_y_mean < 0 while output_x_mean > 0
    under a downward force — note: output_x_mean is used as 'input' here, so
    input > 0 and output < 0 → signed_ratio < 0, which mismatches expected_sign=+1,
    producing a large violation).  Verifies the signed adjoint matches FD.
    Grid: 4x4 mm at cell_size=1.0 (16 elements).  Completes in seconds.
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)

    # Use output_y_mean as 'output' and output_x_mean as 'input'.
    # Under asymmetric downward force: output_y_mean > 0 (positive y displacement)
    # and output_x_mean will have a small nonzero value due to Poisson effects.
    # We set expected_sign=+1 with a large target so violation is nonzero regardless.
    mini_problem = MultiPortProblem(
        domain_width_mm=4.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), Port("output", output_region, "y")),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(
            Measurement("output_y_mean", "prod", "output", "y", "mean"),
            Measurement("output_x_mean", "prod", "output", "x", "mean"),
        ),
        objective_terms=(
            ObjectiveTerm(
                name="ratio_signed_test",
                kind="transform_ratio_band",
                # output first (denominator), input second (numerator)
                measurements=("output_y_mean", "output_x_mean"),
                target=50.0,   # large target → violation always active for this mini-grid
                band_pct=5.0,
                cap=None,
                weight=1.0,
                normalization_scale=None,
                coefficients=None,
                expected_sign=+1,  # signed path: expects positive in/out ratio
            ),
        ),
        target_stroke_mm=10.0,
    )
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.8  # asymmetric: ensures nonzero output_x_mean

    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    assert result.loss > 0.0, f"Expected loss > 0 for asymmetric rho, got {result.loss}"

    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a transform_ratio_band signed rel L2 err {err:.3e} exceeds 5e-3"


def test_compound_parallelogram_testbed_has_four_ports_eight_terms():
    from flexure_designer_next.experiments_v2a import compound_parallelogram_testbed

    p = compound_parallelogram_testbed()
    port_names = {pp.name for pp in p.ports}
    assert port_names == {"mount", "input_actuator", "intermediate", "output"}
    assert len(p.load_cases) == 1
    assert len(p.load_cases[0].applied_forces) == 1
    assert p.load_cases[0].applied_forces[0].port == "input_actuator"
    assert p.load_cases[0].applied_forces[0].dof == "y"
    assert abs(p.load_cases[0].applied_forces[0].force_n - 75.0) < 1e-12
    assert len(p.measurements) == 6
    measurement_names = {m.name for m in p.measurements}
    assert "output_y_mean" in measurement_names
    assert "intermediate_y_mean" in measurement_names
    assert "output_tilt_T" in measurement_names
    assert "intermediate_tilt_T" in measurement_names
    assert len(p.objective_terms) == 8
    term_kinds = [t.kind for t in p.objective_terms]
    assert term_kinds.count("stroke_band") == 2  # output + intermediate
    assert term_kinds.count("linear_relation_band") == 1
    assert term_kinds.count("cross_coupling") == 2
    assert term_kinds.count("tilt_normalized") == 2
    assert term_kinds.count("volume") == 1

    # Verify the new linear_relation_band term structure
    relation = next(t for t in p.objective_terms if t.kind == "linear_relation_band")
    assert relation.measurements == ("intermediate_y_mean", "output_y_mean")
    assert relation.coefficients == (1.0, -0.5)
    assert relation.target == 0.0

    # Verify intermediate_stroke term
    int_stroke = next(t for t in p.objective_terms
                      if t.kind == "stroke_band" and t.name == "intermediate_stroke")
    assert int_stroke.target == p.target_stroke_mm / 2.0
    assert int_stroke.band_pct == 25.0
    assert int_stroke.weight == 1e6

    # Verify passive_solid_regions
    assert len(p.passive_solid_regions) == 3
    actuator_port = next(pp for pp in p.ports if pp.name == "input_actuator")
    intermediate_port = next(pp for pp in p.ports if pp.name == "intermediate")
    output_port = next(pp for pp in p.ports if pp.name == "output")
    passive_regions = list(p.passive_solid_regions)
    assert actuator_port.region in passive_regions
    assert intermediate_port.region in passive_regions
    assert output_port.region in passive_regions

    assert p.target_stroke_mm == 0.010


# ─────────────────────────────────────────────────────────────────────────────
# Run 4 foundation: passive_solid_regions tests (Change A)
# ─────────────────────────────────────────────────────────────────────────────

def test_passive_solid_cells_pinned_to_one_after_physical_density():
    """Passive solid cells are 1.0 after filter/projection/masking."""
    from flexure_designer_next.density import apply_solid_void_masks
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.problem import Region
    grid = Grid2D(10.0, 10.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    passive_region = Region(2.0, 2.0, 5.0, 5.0)
    out = apply_solid_void_masks(rho, grid, (), (), passive_solid_regions=(passive_region,))
    mask = grid.region_to_element_mask(passive_region)
    np.testing.assert_allclose(out[mask], 1.0)
    # Cells outside the passive region keep their original 0.5
    np.testing.assert_allclose(out[~mask], 0.5)


def test_passive_solid_excluded_from_active_mask():
    """build_active_mask must exclude fixed_solid, fixed_void, AND passive_solid regions."""
    from dataclasses import replace
    from flexure_designer_next.density import build_active_mask
    from flexure_designer_next.experiments_v2a import compound_parallelogram_testbed
    from flexure_designer_next.grid import Grid2D
    p = compound_parallelogram_testbed()
    grid = Grid2D(p.domain_width_mm, p.domain_height_mm, 1.0)
    mask = build_active_mask(p, grid)
    # No active cell may overlap any fixed_solid or passive_solid region
    for region in p.fixed_solid_regions:
        assert not mask[grid.region_to_element_mask(region)].any(), \
            f"active mask overlaps fixed_solid region {region}"
    for region in p.passive_solid_regions:
        assert not mask[grid.region_to_element_mask(region)].any(), \
            f"active mask overlaps passive_solid region {region}"
    # The active region must be non-empty
    assert mask.sum() > 0


def test_passive_solid_sensitivity_zero_after_adjoint():
    """After _compute_sensitivity_v2a runs, passive_solid cells have zero sensitivity."""
    from dataclasses import replace
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    from flexure_designer_next.problem import Region
    from flexure_designer_next.objectives_v2a import compute_loss

    v1 = wli_z_stage_testbed(target_stroke_mm=10.0, max_input_force_n=10.0)
    v2a = precision_stage_to_multiport(v1)
    # Place a passive pad far from output port (to keep loss > 0 on stroke band)
    passive_region = Region(0.0, 30.0, 20.0, 35.0)
    v2a_with_passive = replace(v2a, passive_solid_regions=(passive_region,))
    grid = Grid2D(v1.domain_width_mm, v1.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = compute_loss(rho, v2a_with_passive, grid, compute_sensitivity=True)
    mask = grid.region_to_element_mask(passive_region)
    np.testing.assert_allclose(result.sensitivity[mask], 0.0, atol=1e-12)


def test_passive_solid_not_in_fixed_dofs():
    """Passive solid regions must NOT be included in Dirichlet fixed DOFs.
    Verified indirectly: applying load to a passive pad on a problem with
    only mount fixed produces a nonzero displacement field at the passive cells."""
    # See test_passive_solid_pad_moves_under_load below — that's the load-bearing test.


def test_passive_solid_pad_moves_under_load():
    """LOAD-BEARING: a passive solid pad must have nonzero displacement under load.
    Otherwise it's just a second fixed mount."""
    from dataclasses import replace
    from flexure_designer_next.density import apply_solid_void_masks, helmholtz_filter
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.multi_port_problem import (
        AppliedForce, LoadCase, Measurement, MultiPortProblem, ObjectiveTerm,
    )
    from flexure_designer_next.problem import Port, Region
    from flexure_designer_next.experiments import aluminum_6061_t6
    from flexure_designer_next.objectives_v2a import compute_loss

    # Build a mini cantilever-like fixture:
    # 20mm wide x 20mm tall domain. Mount fixed at bottom 4mm. Passive pad at top 4mm.
    # Apply load to passive pad. Expect pad to move (displacement at pad > 0).
    domain_w, domain_h = 20.0, 20.0
    mount_region = Region(0.0, 0.0, domain_w, 4.0)
    pad_region = Region(0.0, 16.0, domain_w, 20.0)
    ports = (
        Port("mount", mount_region, "y"),
        Port("pad", pad_region, "y"),
    )
    measurements = (Measurement("pad_y", "prod", "pad", "y", "mean"),)
    objective_terms = ()  # We just want the forward solve, not an objective
    load_cases = (
        LoadCase("prod", applied_forces=(AppliedForce(port="pad", dof="y", force_n=10.0),)),
    )
    problem = MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        passive_solid_regions=(pad_region,),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=0.001,
    )
    grid = Grid2D(domain_w, domain_h, 1.0)
    # Use mid-density between mount and pad — a continuous block.
    rho = np.full((grid.nely, grid.nelx), 0.4)
    result = compute_loss(rho, problem, grid, compute_sensitivity=False)
    pad_y = abs(result.metrics["pad_y"])
    assert pad_y > 0.0, "Passive pad must have nonzero displacement under load (otherwise it's just a fixed mount)"
    # Sanity: should be roughly in the mm/100 to mm range for 10N on a 5mm thick aluminum cantilever
    assert pad_y < 1.0, f"pad_y={pad_y} unrealistically large"


def test_v1_to_v2a_conversion_unchanged_with_default_passive_regions():
    """V1→V2(a) converter must produce empty passive_solid_regions (no behavioral change)."""
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.multi_port_problem import precision_stage_to_multiport
    v1 = wli_z_stage_testbed()
    v2a = precision_stage_to_multiport(v1)
    assert v2a.passive_solid_regions == ()


def test_compute_material_accounting_known_regions():
    """Synthetic problem: known fixed/passive/active region areas. Material accounting
    must report cell counts that sum to grid total, and active+passive+fixed phys
    fractions must roughly equal total phys fraction (ignoring void cells)."""
    from dataclasses import replace
    from flexure_designer_next.experiments import wli_z_stage_testbed
    from flexure_designer_next.experiments_v2a import compound_parallelogram_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.v2a_runner import compute_material_accounting
    p = compound_parallelogram_testbed()
    grid = Grid2D(p.domain_width_mm, p.domain_height_mm, 1.0)  # 80x80
    rho_phys = np.ones((grid.nely, grid.nelx)) * 0.5
    # Pin fixed/passive cells to 1.0 to mimic post-mask state
    for region in p.fixed_solid_regions:
        rho_phys[grid.region_to_element_mask(region)] = 1.0
    for region in p.passive_solid_regions:
        rho_phys[grid.region_to_element_mask(region)] = 1.0
    out = compute_material_accounting(rho_phys, p, grid)
    assert set(out.keys()) == {
        "active_physical_volume_fraction",
        "passive_physical_fraction",
        "fixed_physical_fraction",
        "total_physical_volume_fraction",
        "active_cell_count",
        "passive_cell_count",
        "fixed_cell_count",
    }
    assert out["active_cell_count"] + out["passive_cell_count"] + out["fixed_cell_count"] == grid.nelx * grid.nely
    assert abs(out["passive_physical_fraction"] - 1.0) < 1e-9
    assert abs(out["fixed_physical_fraction"] - 1.0) < 1e-9
    assert abs(out["active_physical_volume_fraction"] - 0.5) < 1e-9


def test_v2a_runner_extract_per_eta_diagnostics():
    """extract_per_eta_diagnostics pulls flat eroded_/nominal_/dilated_ keys + worst_field."""
    from flexure_designer_next.objectives_v2a import V2AObjectiveResult
    from flexure_designer_next.v2a_runner import extract_per_eta_diagnostics
    fake = V2AObjectiveResult(
        loss=1.0,
        sensitivity=np.zeros((2, 2)),
        components={
            "eroded_loss": 1.5,
            "nominal_loss": 1.0,
            "dilated_loss": 0.8,
            "eroded_output_y_mean": 0.012,
            "nominal_output_y_mean": 0.010,
            "dilated_output_y_mean": 0.008,
            "worst_field": "eroded",
            "non_eta_key": 99.0,  # should be filtered out
        },
        metrics={},
    )
    out = extract_per_eta_diagnostics(fake)
    assert "eroded_loss" in out
    assert "nominal_output_y_mean" in out
    assert "dilated_output_y_mean" in out
    assert out["worst_field"] == "eroded"
    assert "non_eta_key" not in out


def test_v2a_runner_build_final_metrics():
    """build_final_metrics merges result.metrics with material accounting flatly."""
    from flexure_designer_next.objectives_v2a import V2AObjectiveResult
    from flexure_designer_next.v2a_runner import build_final_metrics
    fake_result = V2AObjectiveResult(
        loss=1.0,
        sensitivity=np.zeros((2, 2)),
        components={},
        metrics={"output_y_mean": 0.010, "grayness": 0.05},
    )
    accounting = {
        "active_physical_volume_fraction": 0.40,
        "active_cell_count": 1000,
    }
    out = build_final_metrics(fake_result, accounting)
    assert out["output_y_mean"] == 0.010
    assert out["grayness"] == 0.05
    assert out["active_physical_volume_fraction"] == 0.40
    assert out["active_cell_count"] == 1000


def test_v2a_gate_check_metric_required_present_passes():
    from flexure_designer_next.v2a_gate import gate_check_metric_required
    metrics = {"grayness": 0.18}
    check = gate_check_metric_required(
        metrics, key="grayness", check_id=4, name="grayness_below_0p20",
        threshold=0.20, comparator="<",
    )
    assert check["passed"] is True
    assert check["metric"] == 0.18
    assert "error" not in check


def test_v2a_gate_check_metric_required_missing_fails():
    """Missing required metric must FAIL the check with explicit error field."""
    from flexure_designer_next.v2a_gate import gate_check_metric_required
    check = gate_check_metric_required(
        metrics={}, key="absent_key", check_id=4, name="some_check",
        threshold=0.5, comparator="<",
    )
    assert check["passed"] is False
    assert "error" in check
    assert "absent_key" in check["error"]


def test_v2a_gate_check_ratio_with_signs_in_band_same_sign_passes():
    from flexure_designer_next.v2a_gate import gate_check_ratio_with_signs
    metrics = {"input_y_mean": 0.100, "output_y_mean": 0.010}  # ratio = 10
    check = gate_check_ratio_with_signs(
        metrics, num_key="input_y_mean", denom_key="output_y_mean",
        check_id=2, name="input_to_output_ratio",
        threshold_low=8.0, threshold_high=12.0,
    )
    assert check["passed"] is True


def test_v2a_gate_check_ratio_with_signs_opposite_sign_fails():
    """Same magnitude but opposite signs must fail (signs disagree)."""
    from flexure_designer_next.v2a_gate import gate_check_ratio_with_signs
    metrics = {"input_y_mean": 0.100, "output_y_mean": -0.010}
    check = gate_check_ratio_with_signs(
        metrics, num_key="input_y_mean", denom_key="output_y_mean",
        check_id=2, name="input_to_output_ratio",
        threshold_low=8.0, threshold_high=12.0,
    )
    assert check["passed"] is False


def test_v2a_gate_check_ratio_with_signs_missing_key_fails():
    from flexure_designer_next.v2a_gate import gate_check_ratio_with_signs
    metrics = {"input_y_mean": 0.100}  # missing output_y_mean
    check = gate_check_ratio_with_signs(
        metrics, num_key="input_y_mean", denom_key="output_y_mean",
        check_id=2, name="input_to_output_ratio",
        threshold_low=8.0, threshold_high=12.0,
    )
    assert check["passed"] is False
    assert "error" in check


def test_bridge_amplifier_testbed_structure():
    """Bridge testbed: 80x80 domain, 2 corner mounts, 1 input + 1 output port,
    7 objective terms with K=10 reduction relation."""
    from flexure_designer_next.experiments_v2a import bridge_amplifier_testbed
    from flexure_designer_next.problem import Region

    p = bridge_amplifier_testbed()

    assert p.domain_width_mm == 80.0
    assert p.domain_height_mm == 80.0
    assert p.plate_thickness_mm == 5.0

    # Ports: input + output (mount ports omitted — Dirichlet via fixed_solid_regions)
    port_names = {pp.name for pp in p.ports}
    assert port_names == {"input", "output"}, f"got ports {port_names}"

    # Mount: two corner blocks at the BOTTOM (y=0..8)
    assert len(p.fixed_solid_regions) == 2
    fixed_set = set(p.fixed_solid_regions)
    assert Region(0.0, 0.0, 20.0, 8.0) in fixed_set
    assert Region(60.0, 0.0, 80.0, 8.0) in fixed_set

    # Passive solids: input pad (bottom-center) + output pad (top-center)
    assert len(p.passive_solid_regions) == 2
    passive_set = set(p.passive_solid_regions)
    assert Region(32.0, 0.0, 48.0, 8.0) in passive_set
    assert Region(32.0, 72.0, 48.0, 80.0) in passive_set

    # Single load case at input
    assert len(p.load_cases) == 1
    lc = p.load_cases[0]
    assert lc.name == "prod"
    assert len(lc.applied_forces) == 1
    af = lc.applied_forces[0]
    assert af.port == "input"
    assert af.dof == "y"
    assert af.force_n == 75.0

    # 6 measurements
    assert len(p.measurements) == 6
    measurement_names = {m.name for m in p.measurements}
    assert measurement_names == {
        "output_y_mean", "output_x_mean", "output_tilt_T",
        "input_y_mean", "input_x_mean", "input_tilt_T",
    }

    # 7 objective terms
    assert len(p.objective_terms) == 7
    term_kinds = [t.kind for t in p.objective_terms]
    assert term_kinds.count("stroke_band") == 2
    assert term_kinds.count("linear_relation_band") == 1
    assert term_kinds.count("cross_coupling") == 1
    assert term_kinds.count("tilt_normalized") == 2
    assert term_kinds.count("volume") == 1

    # K=10 relation
    relation = next(t for t in p.objective_terms if t.kind == "linear_relation_band")
    assert relation.measurements == ("input_y_mean", "output_y_mean")
    assert relation.coefficients == (1.0, -10.0)
    assert relation.target == 0.0
    assert relation.normalization_scale == 0.010  # = target_stroke_mm

    # output_stroke target 10 µm, input_stroke target 100 µm
    output_stroke = next(t for t in p.objective_terms if t.name == "output_stroke")
    assert output_stroke.target == 0.010
    assert output_stroke.band_pct == 10.0
    input_stroke = next(t for t in p.objective_terms if t.name == "input_stroke")
    assert input_stroke.target == 0.100
    assert input_stroke.band_pct == 25.0

    assert p.target_stroke_mm == 0.010


def test_bridge_amplifier_uniform_density_forward_smoke():
    """Uniform ρ=0.4 on bridge testbed: compute_loss must produce all expected
    metric keys, all finite (no NaN/inf). Catches port/measurement misconfiguration
    before any optimization runs."""
    import math
    from flexure_designer_next.experiments_v2a import bridge_amplifier_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    p = bridge_amplifier_testbed()
    grid = Grid2D(p.domain_width_mm, p.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    res = compute_loss(rho, p, grid, compute_sensitivity=False)
    assert math.isfinite(res.loss)
    expected_keys = {
        "output_y_mean", "output_x_mean", "output_tilt_T",
        "input_y_mean", "input_x_mean", "input_tilt_T",
        "output_tilt_to_stroke_ratio_rms", "output_tilt_to_stroke_ratio_raw",
        "input_tilt_to_stroke_ratio_rms", "input_tilt_to_stroke_ratio_raw",
        "grayness", "volume_fraction",
    }
    missing = expected_keys - set(res.metrics.keys())
    assert not missing, f"missing metric keys: {missing}"
    for k, v in res.metrics.items():
        if isinstance(v, (int, float)):
            assert math.isfinite(v), f"metric {k} not finite: {v}"


# ─────────────────────────────────────────────────────────────────────────────
# Gate 1 bridge evaluator — fake-metrics tests (Task 9)
# ─────────────────────────────────────────────────────────────────────────────

def _import_evaluator(script_path):
    """Import a gate evaluator script as a module via importlib (sidesteps
    needing scripts/ on sys.path)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gate_eval", str(script_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bridge_clean_metrics():
    """Clean metrics that should produce TRUE_PASS for the bridge evaluator."""
    return {
        "output_y_mean": 0.010,                    # 10 µm in band
        "input_y_mean": 0.100,                     # 100 µm, ratio 10:1
        "output_tilt_to_stroke_ratio_rms": 0.001,
        "input_tilt_to_stroke_ratio_rms": 0.001,
        "grayness": 0.05,
        "active_physical_volume_fraction": 0.40,
        "v1_shim_max_stress_mpa": 50.0,
        "v1_shim_cross_coupling_ratio": 0.001,
    }


def test_gate1_evaluate_v2a_bridge_fake_pass(tmp_path):
    """Fake clean metrics → TRUE_PASS verdict."""
    from pathlib import Path as P
    metrics_dir = tmp_path / "fake_run"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([_bridge_clean_metrics()]))
    (metrics_dir / "config.json").write_text(json.dumps({"target_stroke_mm": 0.010, "volume_target": 0.40}))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    script = P("scripts/gate1_evaluate_v2a_bridge.py")
    mod = _import_evaluator(script)
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "TRUE_PASS", f"got {result['verdict']}, checks: {result['checks']}"
    assert result["architectural_passed"] is True
    assert result["in_band_passed"] is True


def test_gate1_evaluate_v2a_bridge_fake_missing_keys_fails(tmp_path):
    """Missing required architectural metrics → ARCHITECTURAL_FAIL with explicit errors."""
    from pathlib import Path as P
    metrics_dir = tmp_path / "fake_missing"
    metrics_dir.mkdir()
    incomplete = {"output_y_mean": 0.010, "active_physical_volume_fraction": 0.40}
    (metrics_dir / "metrics.json").write_text(json.dumps([incomplete]))
    (metrics_dir / "config.json").write_text(json.dumps({"target_stroke_mm": 0.010, "volume_target": 0.40}))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    script = P("scripts/gate1_evaluate_v2a_bridge.py")
    mod = _import_evaluator(script)
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "ARCHITECTURAL_FAIL"
    # Specifically input_y_mean missing → check 2 should have an error
    check_2 = next(c for c in result["checks"] if c["id"] == 2)
    assert check_2["passed"] is False
    assert "error" in check_2


def test_gate1_evaluate_v2a_bridge_ratio_out_of_band_fails(tmp_path):
    """Ratio = 5 (out of [8, 12]) → ARCHITECTURAL_FAIL on check 2."""
    metrics = _bridge_clean_metrics()
    metrics["input_y_mean"] = 0.050  # ratio = 5, out of band
    metrics_dir = tmp_path / "fake_ratio"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([metrics]))
    (metrics_dir / "config.json").write_text(json.dumps({"target_stroke_mm": 0.010, "volume_target": 0.40}))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_bridge.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "ARCHITECTURAL_FAIL"
    check_2 = next(c for c in result["checks"] if c["id"] == 2)
    assert check_2["passed"] is False


def test_lever_amplifier_testbed_structure():
    """Lever testbed: 100x40 domain, full left-edge mount, output near mount,
    input far end, 7 objective terms with K=10 reduction."""
    from flexure_designer_next.experiments_v2a import lever_amplifier_testbed
    from flexure_designer_next.problem import Region

    p = lever_amplifier_testbed()
    assert p.domain_width_mm == 100.0
    assert p.domain_height_mm == 40.0
    assert p.plate_thickness_mm == 5.0

    port_names = {pp.name for pp in p.ports}
    assert port_names == {"input", "output"}

    # Mount: full left edge
    assert len(p.fixed_solid_regions) == 1
    assert Region(0.0, 0.0, 6.0, 40.0) in set(p.fixed_solid_regions)

    # Passive: output (near mount, short arm) + input (far end, long arm)
    assert len(p.passive_solid_regions) == 2
    passive_set = set(p.passive_solid_regions)
    assert Region(6.0, 14.0, 11.0, 26.0) in passive_set    # output, center x=8.5
    assert Region(84.0, 12.0, 100.0, 28.0) in passive_set  # input, center x=92

    assert len(p.objective_terms) == 7
    relation = next(t for t in p.objective_terms if t.kind == "linear_relation_band")
    assert relation.coefficients == (1.0, -10.0)


def test_lever_amplifier_uniform_density_forward_smoke():
    import math
    from flexure_designer_next.experiments_v2a import lever_amplifier_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    p = lever_amplifier_testbed()
    grid = Grid2D(p.domain_width_mm, p.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    res = compute_loss(rho, p, grid, compute_sensitivity=False)
    assert math.isfinite(res.loss)
    expected_keys = {
        "output_y_mean", "input_y_mean",
        "output_tilt_to_stroke_ratio_rms", "input_tilt_to_stroke_ratio_rms",
        "grayness", "volume_fraction",
    }
    assert expected_keys.issubset(set(res.metrics.keys()))
    for k, v in res.metrics.items():
        if isinstance(v, (int, float)):
            assert math.isfinite(v), f"metric {k} not finite: {v}"


# ─────────────────────────────────────────────────────────────────────────────
# Gate 1 lever evaluator — fake-metrics tests (Task 14)
# ─────────────────────────────────────────────────────────────────────────────

def _lever_clean_metrics():
    return {
        "output_y_mean": 0.010,
        "input_y_mean": 0.100,
        "output_tilt_to_stroke_ratio_rms": 0.001,
        "input_tilt_to_stroke_ratio_rms": 0.001,
        "grayness": 0.05,
        "active_physical_volume_fraction": 0.40,
        "v1_shim_max_stress_mpa": 50.0,
        "v1_shim_cross_coupling_ratio": 0.001,
    }


def test_gate1_evaluate_v2a_lever_fake_pass(tmp_path):
    metrics_dir = tmp_path / "fake_run"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([_lever_clean_metrics()]))
    (metrics_dir / "config.json").write_text(json.dumps({"target_stroke_mm": 0.010, "volume_target": 0.40}))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()
    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_lever.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "TRUE_PASS"
    assert result["testbed"] == "v2a_lever"


def test_gate1_evaluate_v2a_lever_fake_missing_keys_fails(tmp_path):
    metrics_dir = tmp_path / "fake_missing"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([{"output_y_mean": 0.010}]))
    (metrics_dir / "config.json").write_text(json.dumps({"target_stroke_mm": 0.010, "volume_target": 0.40}))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()
    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_lever.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "ARCHITECTURAL_FAIL"


def test_bridge_amplifier_inverted_testbed_structure():
    from flexure_designer_next.experiments_v2a import bridge_amplifier_testbed_inverted
    from flexure_designer_next.problem import Region
    p = bridge_amplifier_testbed_inverted()
    fixed_set = set(p.fixed_solid_regions)
    assert Region(0.0, 72.0, 20.0, 80.0) in fixed_set
    assert Region(60.0, 72.0, 80.0, 80.0) in fixed_set
    passive_set = set(p.passive_solid_regions)
    assert Region(32.0, 72.0, 48.0, 80.0) in passive_set  # input now at top
    assert Region(32.0, 0.0, 48.0, 8.0) in passive_set    # output now at bottom
    # Same K=10 relation as canonical bridge
    relation = next(t for t in p.objective_terms if t.kind == "linear_relation_band")
    assert relation.coefficients == (1.0, -10.0)


def test_free_compound_testbed_structure():
    """V2(a)-extras free-domain testbed: 80x80 mount-bottom + passive-output-top,
    single output port, force at output, 4 objective terms (no intermediate hints)."""
    from flexure_designer_next.experiments_v2a import free_compound_testbed
    from flexure_designer_next.problem import Region

    p = free_compound_testbed()
    assert p.domain_width_mm == 80.0
    assert p.domain_height_mm == 80.0
    assert p.plate_thickness_mm == 5.0

    # Single port: output only (mount via fixed_solid_regions per Day 21 convention)
    port_names = {pp.name for pp in p.ports}
    assert port_names == {"output"}, f"got ports {port_names}"

    # Mount: full bottom band y=0..8
    assert len(p.fixed_solid_regions) == 1
    assert Region(0.0, 0.0, 80.0, 8.0) in set(p.fixed_solid_regions)

    # Passive: output band only y=72..80 (NO intermediate, NO actuator)
    assert len(p.passive_solid_regions) == 1
    assert Region(0.0, 72.0, 80.0, 80.0) in set(p.passive_solid_regions)

    # 3 measurements: y_mean, x_mean, tilt_T (all on output)
    assert len(p.measurements) == 3
    assert {m.name for m in p.measurements} == {"output_y_mean", "output_x_mean", "output_tilt_T"}

    # Force at output port (V1 convention)
    assert len(p.load_cases) == 1
    af = p.load_cases[0].applied_forces[0]
    assert af.port == "output"
    assert af.dof == "y"
    assert af.force_n == 75.0

    # 4 objective terms: stroke_band + cross_coupling + tilt_normalized + volume
    assert len(p.objective_terms) == 4
    term_kinds = [t.kind for t in p.objective_terms]
    assert term_kinds.count("stroke_band") == 1
    assert term_kinds.count("cross_coupling") == 1
    assert term_kinds.count("tilt_normalized") == 1
    assert term_kinds.count("volume") == 1

    # tilt_weight default = 0.0 (factory default; driver overrides)
    tilt = next(t for t in p.objective_terms if t.kind == "tilt_normalized")
    assert tilt.weight == 0.0
    assert tilt.normalization_scale == 0.010  # = target_stroke_mm (Q23 fixed normalization)


def test_free_compound_testbed_tilt_weight_parameter():
    """factory exposes tilt_weight as a kwarg (driver passes 1e-2 or 1e-1)."""
    from flexure_designer_next.experiments_v2a import free_compound_testbed
    p = free_compound_testbed(tilt_weight=1e-2)
    tilt = next(t for t in p.objective_terms if t.kind == "tilt_normalized")
    assert tilt.weight == 1e-2


def test_free_compound_testbed_uniform_density_forward_smoke():
    """Uniform ρ=0.4 on free_compound testbed: compute_loss must produce all expected
    metric keys, all finite. Catches port/measurement misconfiguration."""
    import math
    from flexure_designer_next.experiments_v2a import free_compound_testbed
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    p = free_compound_testbed()
    grid = Grid2D(p.domain_width_mm, p.domain_height_mm, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    res = compute_loss(rho, p, grid, compute_sensitivity=False)
    assert math.isfinite(res.loss)
    expected_keys = {
        "output_y_mean", "output_x_mean", "output_tilt_T",
        "output_tilt_to_stroke_ratio_rms", "output_tilt_to_stroke_ratio_raw",
        "grayness", "volume_fraction",
    }
    missing = expected_keys - set(res.metrics.keys())
    assert not missing, f"missing metric keys: {missing}"
    for k, v in res.metrics.items():
        if isinstance(v, (int, float)):
            assert math.isfinite(v), f"metric {k} not finite: {v}"


def _extras_clean_metrics():
    """Clean metrics that should produce TRUE_PASS for the extras evaluator."""
    return {
        "output_y_mean": 0.010,
        "output_tilt_to_stroke_ratio_rms": 0.001,
        "grayness": 0.05,
        "active_physical_volume_fraction": 0.40,
        "v1_shim_max_stress_mpa": 50.0,
        "v1_shim_cross_coupling_ratio": 0.001,
    }


def test_gate1_evaluate_v2a_extras_fake_pass(tmp_path):
    """Fake clean metrics → TRUE_PASS verdict."""
    metrics_dir = tmp_path / "fake_run"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([_extras_clean_metrics()]))
    (metrics_dir / "config.json").write_text(json.dumps(
        {"target_stroke_mm": 0.010, "volume_target": 0.40, "tilt_weight": 1e-2}
    ))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_extras.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "TRUE_PASS", f"got {result['verdict']}, checks: {result['checks']}"
    assert result["testbed"] == "v2a_extras"
    assert result["tilt_weight"] == 1e-2


def test_gate1_evaluate_v2a_extras_fake_missing_keys_fails(tmp_path):
    """Missing required architectural metrics → ARCHITECTURAL_FAIL with explicit errors."""
    metrics_dir = tmp_path / "fake_missing"
    metrics_dir.mkdir()
    incomplete = {"output_y_mean": 0.010, "active_physical_volume_fraction": 0.40}
    (metrics_dir / "metrics.json").write_text(json.dumps([incomplete]))
    (metrics_dir / "config.json").write_text(json.dumps(
        {"target_stroke_mm": 0.010, "volume_target": 0.40, "tilt_weight": 1e-2}
    ))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_extras.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "ARCHITECTURAL_FAIL"
    # output_tilt_to_stroke_ratio_rms missing → check 3 fails with error
    check_3 = next(c for c in result["checks"] if c["id"] == 3)
    assert check_3["passed"] is False
    assert "error" in check_3


def test_v2a_stress_pnorm_sensitivity_matches_fd():
    """stress_pnorm term gradient matches central FD on a mini 4x4 grid.

    Uses same self-contained mini-problem pattern as other FD tests.
    Cap = 1.0 MPa so S/cap > 1 for 10N force on this grid (violation active).
    All rho >= 0.5 to avoid ρ^(q-1) = ρ^(-0.5) blowup at near-zero density.
    """
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss
    from flexure_designer_next.problem import Material2D, Port, Region

    mat = Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)
    mount_region = Region(0.0, 0.0, 4.0, 1.0)
    output_region = Region(0.0, 3.0, 4.0, 4.0)

    mini_problem = MultiPortProblem(
        domain_width_mm=4.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        ports=(Port("mount", mount_region, "y"), Port("output", output_region, "y")),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        load_cases=(
            LoadCase("prod", (AppliedForce("output", "y", 10.0),)),
        ),
        measurements=(),
        objective_terms=(
            ObjectiveTerm(
                name="stress_test",
                kind="stress_pnorm",
                measurements=(),
                target=1.0,   # cap = 1.0 MPa → violation active (S ≈ 3.2 MPa)
                band_pct=None,
                cap=None,
                weight=1.0,
                normalization_scale=None,
            ),
        ),
        target_stroke_mm=1.0,
    )
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric: stress concentrations exist

    result = compute_loss(rho, mini_problem, grid, compute_sensitivity=True)
    assert result.loss > 0.0, f"Expected loss > 0 (violation active), got {result.loss}"

    fd = _fd_grad_v2a(rho, mini_problem, grid, eps=1e-6)
    err = float(np.linalg.norm(result.sensitivity - fd) / max(np.linalg.norm(fd), 1e-12))
    assert err < 5e-3, f"v2a stress_pnorm rel L2 error {err:.3e} exceeds 5e-3"


def test_gate1_evaluate_v2a_extras_fake_architectural_pass(tmp_path):
    """Output stroke 6 µm (collapse threshold passes, in-band fails) →
    ARCHITECTURAL_PASS not TRUE_PASS."""
    metrics = _extras_clean_metrics()
    metrics["output_y_mean"] = 0.006  # 6 µm — passes collapse, fails in-band [9, 11]
    metrics_dir = tmp_path / "fake_arch"
    metrics_dir.mkdir()
    (metrics_dir / "metrics.json").write_text(json.dumps([metrics]))
    (metrics_dir / "config.json").write_text(json.dumps(
        {"target_stroke_mm": 0.010, "volume_target": 0.40, "tilt_weight": 1e-2}
    ))
    (metrics_dir / "binary.png").touch()
    (metrics_dir / "density.npy").touch()

    from pathlib import Path as P
    mod = _import_evaluator(P("scripts/gate1_evaluate_v2a_extras.py"))
    result = mod.evaluate(metrics_dir)
    assert result["verdict"] == "ARCHITECTURAL_PASS"
    assert result["architectural_passed"] is True
    assert result["in_band_passed"] is False
