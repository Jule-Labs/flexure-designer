"""Shared stepped variable-section beam (issue #23, reused by #51): profiles, segment placement,
convergence, and agreement of the solver chain with the closed-form stepped compliance."""

import math
from dataclasses import dataclass

import numpy as np
import pytest
from scipy.integrate import quad

from flexure_designer_gen3.builder.variable_section import (
    CircularNotchProfile,
    ProfileChain,
    SectionProfile,
    UniformProfile,
    stepped_chain,
    stepped_compliance,
    stepped_segments,
)
from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

from ._formula_ref import circular_notch_rotation_compliance

E, DEPTH = 200_000.0, 3.0


def _exact_moment_compliance(profile):
    """Euler-Bernoulli rotational compliance of the continuous profile: integral of 12 / (E w t^3)."""
    L = profile.length_mm
    return quad(
        lambda s: 12.0 / (E * DEPTH * profile.thickness_at(s) ** 3),
        0.0,
        L,
        points=[0.5 * L],
        limit=400,
        epsabs=0.0,
        epsrel=1e-12,
    )[0]


def test_circular_profile_shape():
    p = CircularNotchProfile(radius=2.0, min_thickness=0.4)
    assert p.length_mm == pytest.approx(4.0)
    assert p.thickness_at(2.0) == pytest.approx(0.4)
    assert p.thickness_at(0.0) == pytest.approx(4.4) == p.blank_thickness_mm
    assert p.thickness_at(4.0) == pytest.approx(4.4)
    assert p.thickness_at(1.0) == pytest.approx(0.4 + 2 * (2 - math.sqrt(3)))
    assert isinstance(p, SectionProfile)


def test_profile_chain_concatenates():
    notch = CircularNotchProfile(1.0, 0.5)
    chain = ProfileChain((UniformProfile(2.0, 2.5), notch, UniformProfile(1.0, 2.5)))
    assert chain.length_mm == pytest.approx(5.0)
    assert chain.thickness_at(1.0) == pytest.approx(2.5)
    assert chain.thickness_at(3.0) == pytest.approx(0.5)
    assert chain.thickness_at(4.5) == pytest.approx(2.5)


@pytest.mark.parametrize("bad", [0, -3])
def test_stepped_segments_rejects_bad_count(bad):
    with pytest.raises(ValueError):
        stepped_segments(UniformProfile(1.0, 0.4), bad)


def test_uniform_profile_gets_uniform_segments():
    segs = stepped_segments(UniformProfile(3.0, 0.4), 8)
    assert [g.length for g in segs] == pytest.approx([3.0 / 8] * 8)
    assert all(g.thickness == 0.4 for g in segs)


def test_notch_segments_cover_axis_and_refine_on_the_flanks():
    p = CircularNotchProfile(radius=4.0, min_thickness=0.4)
    segs = stepped_segments(p, 16)
    assert segs[0].s0 == 0.0 and segs[-1].s1 == pytest.approx(8.0)
    for a, b in zip(segs[:-1], segs[1:]):
        assert a.s1 == pytest.approx(b.s0)
    lengths = [g.length for g in segs]
    # The relative thickness change |d ln t / ds| peaks on the flanks of the neck: segments there are
    # shorter than uniform (0.5 mm); symmetric profile -> symmetric segments.
    assert max(lengths[6:10]) < 0.4
    assert lengths == pytest.approx(lengths[::-1], rel=1e-6)


@pytest.mark.parametrize("r_over_t, n", [(20.0, 8), (50.0, 16), (100.0, 16)])
def test_refinement_resolves_a_long_notch_that_uniform_segments_miss(r_over_t, n):
    """Uniform segments converge fast once they resolve the neck (width ~ sqrt(r t)), but at low counts
    on a long notch they step over it; the refined placement keeps the error bounded."""
    t = 0.4
    p = CircularNotchProfile(r_over_t * t, t)
    ref = circular_notch_rotation_compliance(r_over_t * t, t, E, DEPTH)

    def err(weights):
        segs = stepped_segments(p, n, weights=weights)
        return abs(stepped_compliance(segs, E_mpa=E, depth_mm=DEPTH)[2, 2] / ref - 1)

    assert err((0.4, 0.4, 0.2)) < err((0.0, 0.0, 1.0)) / 3


@pytest.mark.parametrize("r_over_t", [0.1, 0.5, 1.0, 5.0, 20.0])
def test_lobontiu_closed_form_is_the_beam_integral(r_over_t):
    """Transcription check of Lobontiu (2021) Eq. (A3.1), p. 135: it is the Euler-Bernoulli integral."""
    t = 0.4
    p = CircularNotchProfile(r_over_t * t, t)
    ref = circular_notch_rotation_compliance(r_over_t * t, t, E, DEPTH)
    assert ref == pytest.approx(_exact_moment_compliance(p), rel=1e-9)


@pytest.mark.parametrize("r_over_t", [0.25, 1.0, 5.0, 20.0])
def test_stepped_notch_converges_at_second_order(r_over_t):
    t = 0.4
    p = CircularNotchProfile(r_over_t * t, t)
    ref = circular_notch_rotation_compliance(r_over_t * t, t, E, DEPTH)
    errs = [
        abs(stepped_compliance(stepped_segments(p, n), E_mpa=E, depth_mm=DEPTH)[2, 2] / ref - 1)
        for n in (16, 32, 64)
    ]
    for coarse, fine in zip(errs[:-1], errs[1:]):
        assert 3.0 < coarse / fine < 5.0, errs  # doubling the segments quarters the error
    assert errs[0] < 5e-3  # default 16 segments: < 0.5 %


def test_force_compliance_converges_too():
    t, r = 0.4, 2.0
    p = CircularNotchProfile(r, t)
    L = p.length_mm
    ref = quad(
        lambda s: 12.0 * (L - s) ** 2 / (E * DEPTH * p.thickness_at(s) ** 3),
        0,
        L,
        points=[r],
        limit=400,
        epsrel=1e-12,
    )[0]
    errs = [
        abs(stepped_compliance(stepped_segments(p, n), E_mpa=E, depth_mm=DEPTH)[1, 1] / ref - 1)
        for n in (16, 32, 64)
    ]
    assert errs[0] < 5e-3 and errs[2] < errs[1] < errs[0]


@pytest.mark.parametrize("angle_deg", [0.0, 37.0])
def test_solver_chain_matches_closed_form_stepped_compliance(angle_deg):
    """The co-rotational elements built by stepped_chain, solved by the repo's linear frame solver,
    reproduce stepped_compliance (both are exact Euler-Bernoulli for uniform segments)."""
    p = ProfileChain(
        (UniformProfile(1.0, 2.4), CircularNotchProfile(1.0, 0.4), UniformProfile(1.0, 2.4))
    )
    segs = stepped_segments(p, 12)
    a = math.radians(angle_deg)
    L = p.length_mm
    start, end = (5.0, -2.0), (5.0 + L * math.cos(a), -2.0 + L * math.sin(a))
    ch = stepped_chain(segs, start, end, E_mpa=E, depth_mm=DEPTH, instance_id="vs")
    first, last = ch.nodes[0].name, ch.nodes[-1].name
    model = NonlinearModel(
        nodes=ch.nodes,
        elements=ch.elements,
        input_port=last,
        output_port=last,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    C = stepped_compliance(segs, E_mpa=E, depth_mm=DEPTH)
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    for j in range(3):
        local = np.zeros(3)
        local[j] = 1.0
        g = R @ local
        res = solve_linear_frame(
            model, loads={last: tuple(g)}, fixed_dofs=[(first, 0), (first, 1), (first, 2)]
        )
        u = res.displacements_mm[list(res.dof_map[last])]
        np.testing.assert_allclose(R.T @ u, C[:, j], rtol=1e-8, atol=1e-14)


def test_stepped_chain_names_and_sections():
    segs = stepped_segments(CircularNotchProfile(1.0, 0.5), 6)
    ch = stepped_chain(segs, (0, 0), (2, 0), E_mpa=E, depth_mm=DEPTH, instance_id="h")
    assert [n.name for n in ch.nodes] == [f"h::k{i}" for i in range(7)]
    assert [e.name for e in ch.elements] == [f"h::ke{i}" for i in range(6)]
    assert ch.nodes[0].role == "notch_start" and ch.nodes[-1].role == "notch_end"
    for e, g in zip(ch.elements, segs):
        assert e.area_mm2 == pytest.approx(g.thickness * DEPTH)
        assert e.inertia_mm4 == pytest.approx(DEPTH * g.thickness**3 / 12)
        assert e.length_mm == pytest.approx(g.length)


def test_a_new_profile_needs_only_two_members():
    """A linear taper (issue #51) plugs in without changes to the shared model: it only provides
    ``length_mm`` and ``thickness_at``. Closed form: integral of 12/(E w t^3) for linear t."""

    @dataclass(frozen=True)
    class LinearTaper:
        length_mm: float
        t0: float
        t1: float

        def thickness_at(self, s):
            return self.t0 + (self.t1 - self.t0) * s / self.length_mm

    taper = LinearTaper(20.0, 0.8, 0.4)
    exact = (
        12.0
        / (E * DEPTH)
        * taper.length_mm
        / (taper.t1 - taper.t0)
        * (1 / (2 * taper.t0**2) - 1 / (2 * taper.t1**2))
    )
    got = stepped_compliance(stepped_segments(taper, 32), E_mpa=E, depth_mm=DEPTH)[2, 2]
    assert got == pytest.approx(exact, rel=2e-3)
