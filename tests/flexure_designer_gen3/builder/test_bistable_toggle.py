"""Regression tests for the bistable over-center toggle builder family.

Contracts exercised (loose bands, mirroring test_verify_buckling.py style —
the numbers are BEAM / arc-length fidelity and must stay in the right regime,
not hit brittle exacts):

(a) REST-STATE GATE — gate_manufacturability(build_bistable_toggle(), wire_edm)
    passes at the default declared stroke (0 failures): the rest geometry IS a
    valid wire-EDM part.

(b) BISTABLE SIGNATURE — verify_bistable(build_bistable_toggle()) reports
    has_snap_through=True, a snap force in a loose band (~80-140 N), a finite
    second equilibrium, and a negative energy barrier (over-center toggle).

(c) FIDELITY PARITY — the lowered builder comp matches a direct V-truss
    NonlinearModel on snap force within ~1% (point-apex form: all elements stay
    blades, so lowering rigidifies nothing → exact parity).

(d) DETERMINISM — build_bistable_toggle() is deterministic for fixed params.

(b)/(c) run arc-length continuation and are marked ``slow``.

NON-CLAIMS: BEAM / arc-length fidelity ONLY — the realized-FEA oracle is LINEAR
and cannot validate snap-through.  Over-center bistables are textbook
(novel-to-tool, not novel-to-field).  See
src/flexure_designer_gen3/builder/bistable_toggle.py module docstring.
"""
from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.bistable_toggle import (
    BistableToggleVerdict,
    build_bistable_toggle,
    compute_bistable_states,
    verify_bistable,
)
from flexure_designer_gen3.builder.composition import Anchor
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability


# ---------------------------------------------------------------------------
# (e) Second unloaded configuration and its stability
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_compute_bistable_states_recovers_real_snapped_geometry():
    """The viewer preserves the over-center shape and reports its unstable free mode."""
    st = compute_bistable_states(build_bistable_toggle())
    assert st["has_snap"] is True, st["note"]
    assert st["snapped"] is not None
    # one segment per beam element, rest and snapped same count
    assert len(st["rest"]) == len(st["snapped"]) > 0
    # metrics agree with the scalar verdict regime
    m = st["metrics"]
    assert 80.0 < m["snap_through_force_n"] < 140.0
    assert m["second_stable_u_mm"] < -2.0
    assert m["second_state_stability"] == "unstable"
    assert -0.1 < m["second_state_min_eigenvalue"] < -0.01
    # the snapped geometry is genuinely DIFFERENT from rest (real over-center travel ~6 mm)
    rest_pts = [p for seg in st["rest"] for p in seg]
    snap_pts = [p for seg in st["snapped"] for p in seg]
    max_dy = max(abs(s[1] - r[1]) for r, s in zip(rest_pts, snap_pts))
    assert max_dy > 3.0, f"snapped shape barely differs from rest (max |dy|={max_dy})"
    # the force-displacement curve was traced (both branches)
    assert len(st["fd_curve"]) > 20
    # provenance: the rendered field is the INTERPOLATED zero-load second equilibrium
    # (reviewer P2), not a nearby nonzero-load sample — its output displacement matches
    # the verifier's interpolated second_stable_u_mm exactly.
    prov = st["second_state_provenance"]
    assert prov["mode"] == "interpolated_zero_load_crossing"
    assert prov["lambda_n"] == 0.0
    assert abs(prov["output_u_mm"] - m["second_stable_u_mm"]) < 1e-6


@pytest.mark.slow
def test_fd_sparkline_marker_and_truncation_honesty():
    """Pins the data contract the F-D sparkline renderer relies on (reviewer P2): after the
    renderer's trim (fd_curve[:bracket[1]+2]) the SNAP-PEAK point survives (so truncation can
    never hide it), the two WELL markers are genuine zero-force equilibria (rest at u≈0,F≈0
    and the interpolated second equilibrium), and the second-well marker equals the verifier's
    second_stable_u_mm."""
    st = compute_bistable_states(build_bistable_toggle())
    assert st["has_snap"] is True
    fd = st["fd_curve"]
    m = st["metrics"]
    prov = st["second_state_provenance"]
    # the renderer trims to bracket[1] + 2
    cut = min(len(fd), prov["bracket"][1] + 2)
    trimmed = fd[:cut]
    # the snap-peak marker (point nearest snap_through_force_n) is INSIDE the trimmed curve
    snap = m["snap_through_force_n"]
    peak_idx = min(range(len(fd)), key=lambda i: abs(fd[i][1] - snap))
    assert peak_idx < cut, "snap-peak point falls outside the trimmed curve (truncation hides it)"
    assert abs(fd[peak_idx][1] - snap) < 1.0, "no curve point sits at the verifier snap force"
    # rest well = the zero-load START of the trace (u≈0, F≈0)
    assert abs(fd[0][0]) < 1e-6 and abs(fd[0][1]) < 1e-6, "curve does not start at the rest equilibrium"
    # second well marker = the interpolated second equilibrium = the verifier's value
    assert prov["output_u_mm"] == m["second_stable_u_mm"]
    assert prov["lambda_n"] == 0.0  # genuine zero-FORCE equilibrium


@pytest.mark.slow
def test_compute_bistable_states_fails_closed_on_non_bistable():
    """A NON-bistable composition (a plain parallel guide has no over-center snap) reports
    has_snap=False with a note and snapped=None — never a fabricated second state."""
    from flexure_designer_gen3.builder.architectures import get_builder
    try:
        comp = get_builder("fact_y_guide")({})
    except Exception:
        pytest.skip("no non-bistable architecture available to probe")
    st = compute_bistable_states(comp)
    assert st["has_snap"] is False
    assert st["snapped"] is None
    assert st["metrics"]["second_state_stability"] == "unresolved"
    assert st["metrics"]["second_state_min_eigenvalue"] is None
    assert st["note"]  # a descriptive note is present


# ---------------------------------------------------------------------------
# (a) Rest-state gate — valid wire-EDM geometry at the default declared stroke
# ---------------------------------------------------------------------------


def test_rest_state_gate_passes_at_default_stroke():
    """gate_manufacturability passes (0 failures) at the default declared stroke.

    The over-center toggle's REST geometry is a valid wire-EDM part: crossing,
    overlap, min-gap, feature-thickness, frame, and (at the default
    declared_stroke_mm=2.0) motion-clearance all pass.  This is the
    rest-state-buildability contract — NOT a claim about the full over-center
    travel (which the LINEAR motion-clearance gate cannot certify).
    """
    comp = build_bistable_toggle()
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert g.passed, (
        f"Expected a clean rest-state wire-EDM gate at the default declared "
        f"stroke; got {len(g.failures)} failures: "
        f"{[f.check_id for f in g.failures]}"
    )
    assert len(g.failures) == 0


# ---------------------------------------------------------------------------
# (b) Bistable signature
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_bistable_signature():
    """verify_bistable reports the over-center snap signature in loose bands.

    Controller-verified (n_seg=16 default): snap ≈ 101.7 N, second equilibrium
    ≈ −6.12 mm, energy barrier ≈ −154 N·mm.  We assert the REGIME, not exacts:
    has_snap_through True, snap in [80, 140] N, a finite second equilibrium, a
    negative energy barrier, and convergence.
    """
    comp = build_bistable_toggle()
    v = verify_bistable(comp)

    assert isinstance(v, BistableToggleVerdict)
    assert v.converged, f"arc-length did not converge: {v.failure_reason!r}"
    assert v.has_snap_through, "expected an over-center snap-through limit point"

    assert v.snap_through_force_n is not None
    assert 80.0 <= v.snap_through_force_n <= 140.0, (
        f"snap force {v.snap_through_force_n} N outside the loose band [80, 140]"
    )

    assert v.second_stable_u_mm is not None, (
        "expected a finite second unloaded equilibrium"
    )
    # The over-center toggle snaps to an inverted state (apex below the mount
    # line) — second equilibrium is negative (downward) and well past rest.
    assert v.second_stable_u_mm < -1.0, (
        f"second equilibrium {v.second_stable_u_mm} mm should be a clear "
        f"over-center displacement (negative, past rest)"
    )

    assert v.energy_barrier_n_mm is not None
    assert v.energy_barrier_n_mm < 0.0, (
        f"over-center energy barrier should be negative; "
        f"got {v.energy_barrier_n_mm} N·mm"
    )

    assert v.n_negative_stiffness_steps > 0

    # to_dict is JSON-clean (no Inf/NaN).
    d = v.to_dict()
    roundtrip = json.loads(json.dumps(d))
    for key in ("snap_through_force_n", "second_stable_u_mm", "energy_barrier_n_mm"):
        val = roundtrip.get(key)
        if val is not None:
            assert math.isfinite(val), f"to_dict()[{key!r}]={val} is not finite"
    assert "BEAM" in roundtrip["tier"] or "beam" in roundtrip["tier"].lower()
    assert roundtrip["second_state_stability"] == "unstable"
    assert -0.1 < roundtrip["second_state_min_eigenvalue"] < -0.01


@pytest.mark.slow
def test_second_state_stability_respects_apex_rotation_constraint():
    comp = build_bistable_toggle()
    drive = next(anchor for anchor in comp.anchors if anchor.role == "input")
    rotation_pin = Anchor("apex_rotation", "mount", drive.x_mm, drive.y_mm, pin_dofs=("rz",))
    states = compute_bistable_states(replace(comp, anchors=comp.anchors + (rotation_pin,)))
    assert states["has_snap"], states["note"]
    assert states["metrics"]["second_state_stability"] == "stable"
    assert states["metrics"]["second_state_min_eigenvalue"] > 0.0


# ---------------------------------------------------------------------------
# (c) Fidelity parity — lowered builder comp == direct V-truss model
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_lowered_comp_matches_direct_vtruss_within_1pct():
    """The lowered builder comp matches a direct V-truss model on snap within ~1%.

    Point-apex form: both blades' guided ends fuse to one FE node and all
    elements stay ``family="blade"`` (no rigidification at lowering), so the
    lowered model is identical to the direct V-truss — snap force parity should
    be exact (well within 1%).
    """
    # Direct V-truss model at the same geometry / fidelity as the default build.
    from flexure_designer_gen3.nonlinear import (
        CorotationalBeamElement,
        NonlinearModel,
        NonlinearNode,
    )
    from flexure_designer_gen3.nonlinear_bistable_stroke import verify_bistable_response

    E_MPA, H_MM = 200_000.0, 3.0
    rise_mm, t_mm, span_mm, n_seg = 4.0, 0.5, 60.0, 16
    A = H_MM * t_mm
    I = H_MM * t_mm ** 3 / 12.0

    nodes: list[NonlinearNode] = []
    for side, (ax, ay) in (("L", (-span_mm / 2, 0.0)), ("R", (span_mm / 2, 0.0))):
        for k in range(n_seg + 1):
            fx = ax + (0.0 - ax) * k / n_seg
            fy = ay + (rise_mm - ay) * k / n_seg
            nm = f"{side}{k}" if k < n_seg else "apex"
            if nm == "apex" and side == "R":
                continue
            role = "mount" if k == 0 else ("apex" if k == n_seg else "interior")
            nodes.append(NonlinearNode(nm, fx, fy, role, False))
    by_name = {n.name: n for n in nodes}
    elements: list[CorotationalBeamElement] = []
    for side in ("L", "R"):
        for k in range(n_seg):
            na = f"{side}{k}"
            nb = f"{side}{k + 1}" if k + 1 < n_seg else "apex"
            wa, wb = by_name[na], by_name[nb]
            Le = math.hypot(wb.x_mm - wa.x_mm, wb.y_mm - wa.y_mm)
            elements.append(CorotationalBeamElement(
                f"{side}e{k}", na, nb, E_MPA, A, I, Le, "blade", 1))
    direct = NonlinearModel(
        tuple(nodes), tuple(elements), "L0", "apex", (), (), "parametric", ())
    fixed = [("L0", 0), ("L0", 1), ("L0", 2), ("R0", 0), ("R0", 1), ("R0", 2)]
    vd = verify_bistable_response(
        direct, loads_ref={"apex": (0.0, -1.0, 0.0)}, fixed_dofs=fixed,
        output_dof=None, arc_length_ds=0.12, max_arc_steps=240, max_iter=45)

    vl = verify_bistable(build_bistable_toggle())

    assert vd.snap_through_force_n is not None
    assert vl.snap_through_force_n is not None
    rel = abs(vl.snap_through_force_n - vd.snap_through_force_n) / abs(
        vd.snap_through_force_n
    )
    assert rel < 0.01, (
        f"lowered comp snap {vl.snap_through_force_n} N vs direct "
        f"{vd.snap_through_force_n} N differ by {rel*100:.3f}% (>1%)"
    )


# ---------------------------------------------------------------------------
# (d) Determinism
# ---------------------------------------------------------------------------


def test_build_is_deterministic():
    """build_bistable_toggle() is deterministic for fixed parameters."""
    a = build_bistable_toggle()
    b = build_bistable_toggle()
    assert a.label == b.label
    assert a.modules == b.modules
    assert a.anchors == b.anchors
    assert a.envelope == b.envelope


def test_params_dict_overrides_keywords():
    """The optional params dict overrides the keyword defaults."""
    comp = build_bistable_toggle({"rise_mm": 3.0, "blade_t_mm": 0.7})
    assert comp.label == "bistable_toggle_r3_t0.7"


def test_verify_bistable_fails_closed_without_input_anchor():
    """(e) FAIL-CLOSED (Codex P3): a composition whose input anchor was removed
    must NOT raise — verify_bistable returns a closed verdict with
    has_snap_through=False, converged=False, and a useful failure_reason."""
    import dataclasses
    comp = build_bistable_toggle()
    stripped = dataclasses.replace(
        comp, anchors=tuple(a for a in comp.anchors if a.role != "input")
    )
    v = verify_bistable(stripped)  # must not raise
    assert v.has_snap_through is False
    assert v.converged is False
    assert v.failure_reason  # a non-empty, useful reason
    v.to_dict()  # JSON-safe even on the closed path
