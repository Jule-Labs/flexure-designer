"""Regression for the 2D FACT DOF→topology synthesizer
(``builder/fact_synthesis.py``).

Cheap assertions cover the screw-algebra self-check (reciprocity residuals) +
topology + the productized FACT-impossible guard. The realized-FEA
freedom/constrained-compliance assertions run real continuum FEA (verify_fact
meshes ~50-80k node solids), so they are marked ``slow``.

PINNED measured numbers (productization artifact 2026-06-18,
docs/experiments/artifacts/2026-06-18-fact-productization.json):
  y-guide (parallel_guide)      gate=pass, ratio (y/x)   ~ 580
  rotation/RCC                  gate=pass, ratio (x/y)   ~ 60   (island-fix: was gate-FAIL)
  oblique 35deg guide           gate=pass, ratio (true)  ~ 473  (axis-aligned reads ~2)
  coupled translate-y+remote-rot gate=pass, ratio (y/x)  ~ 9221
  pure XY (single blade)        ValueError (reciprocity residual 1.0)
"""
import math

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
import pytest

from flexure_designer_gen3.builder.fact_synthesis import (
    DOFSpec,
    synthesize_fact_result,
    synthesize_from_dof,
    synthesize_from_dof_detailed,
    verify_fact,
)


# ---------------------------------------------------------------------------
# Cheap: screw-algebra + topology + the FACT-impossible guard.
# ---------------------------------------------------------------------------

def test_y_guide_reproduces_parallel_guide_topology():
    """The 1-DOF y-guide spec places 2 PARALLEL blades + a rigid_island stage —
    the catalog parallel_guide topology — with ~0 reciprocity residual."""
    spec = DOFSpec(kind="translation", direction=(0.0, 1.0))
    comp, res, _ = synthesize_from_dof_detailed(spec)
    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    islands = [m for m in comp.modules if m.module_id == "rigid_island"]
    assert len(blades) == 2, "parallel_guide topology = exactly 2 blades"
    assert len(islands) == 1, "parallel_guide topology = one moving stage island"
    # The two blades are PARALLEL (same axis direction up to sign): a parallelogram
    # guide, not a converging pair.
    dirs = [(b.dx, b.dy) for b in res.blades]
    cross = abs(dirs[0][0] * dirs[1][1] - dirs[0][1] * dirs[1][0])
    assert cross < 1e-9, f"blades not parallel (|cross|={cross})"
    # Self-check: the requested +y translation is reciprocal to both blades.
    assert max(res.reciprocity_residuals) < 1e-9
    # Achieved freedom space is exactly 1 DOF.
    assert res.n_dof_achieved == 1


def test_rotation_spec_is_two_converging_blades():
    """The rotation spec places 2 CONVERGING blades through the remote point
    (the RCC / cartwheel topology), ~0 reciprocity residual."""
    spec = DOFSpec(kind="rotation", point=(60.0, 20.0))
    res = synthesize_fact_result(spec)
    assert len(res.blades) == 2
    # Both blade LINES pass through the remote point (converging).
    Px, Py = 60.0, 20.0
    for b in res.blades:
        # signed distance of P from the line through (px,py) dir (dx,dy)
        d = abs((Px - b.px) * b.dy - (Py - b.py) * b.dx)
        assert d < 1e-9, f"blade line does not pass through remote point (d={d})"
    # Not parallel (a real converging fan).
    d0, d1 = res.blades
    cross = abs(d0.dx * d1.dy - d0.dy * d1.dx)
    assert cross > 1e-3
    assert max(res.reciprocity_residuals) < 1e-9


def test_fact_impossible_xy_raises():
    """Pure XY from a single straight blade is FACT-impossible (a blade is a pure
    force, it removes a translation, never only the rotation). The productized
    synthesizer RAISES rather than returning a silently-wrong composition."""
    with pytest.raises(ValueError, match="FACT-impossible"):
        synthesize_from_dof(DOFSpec(kind="xy_translation"))
    # Also via the detailed entry + the routine directly.
    with pytest.raises(ValueError, match="FACT-impossible"):
        synthesize_fact_result(DOFSpec(kind="xy_translation"))


def test_synthesize_from_dof_accepts_dict_specs():
    """The unified entry point accepts a plain dict spec (LLM/JSON-friendly)."""
    comp = synthesize_from_dof({"kind": "translation", "direction": (0.0, 1.0)})
    assert any(m.module_id == "rigid_island" for m in comp.modules)


def test_oblique_guide_places_non_axis_aligned_blades():
    """A 35deg oblique guide places blades at 35deg (a guide the axis-aligned
    parallel_guide catalog template does not cover)."""
    ang = 35.0
    spec = DOFSpec(kind="translation",
                   direction=(math.cos(math.radians(ang)),
                              math.sin(math.radians(ang))))
    res = synthesize_fact_result(spec)
    # The freedom direction is the 35deg motion direction.
    mx, my = res.meta["motion_dir"]
    assert abs(math.degrees(math.atan2(my, mx)) - ang) < 1e-6
    # Blades are NOT axis-aligned (axis perpendicular to a 35deg motion).
    for b in res.blades:
        assert abs(b.dx) > 1e-3 and abs(b.dy) > 1e-3


# ---------------------------------------------------------------------------
# Slow: realized-FEA freedom/constrained compliance ratios.
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_y_guide_realized_gate_and_ratio():
    """y-guide gate-passes + is soft in the freedom (y) direction, stiff across."""
    spec = DOFSpec(kind="translation", direction=(0.0, 1.0))
    comp = synthesize_from_dof(spec)
    v = verify_fact(comp, spec)
    assert v["gate_pass"] is True, v["gate"]
    # Loose band: pinned ~580; demand it is decisively a 1-DOF guide.
    assert v["ratio"] > 50.0, f"ratio too low: {v['ratio']}"


@pytest.mark.slow
def test_rotation_rcc_realized_gate_and_ratio():
    """RCC NOW gate-passes (the island-shaping fix) and shows a clean remote-centre
    rotation freedom: soft tangentially (x), stiff radially (y)."""
    spec = DOFSpec(kind="rotation", point=(60.0, 20.0))
    comp = synthesize_from_dof(spec)
    v = verify_fact(comp, spec)
    assert v["gate_pass"] is True, v["gate"]
    assert v["ratio"] > 10.0, f"ratio too low: {v['ratio']}"


@pytest.mark.slow
def test_oblique_guide_realized_gate_and_ratio():
    """Oblique 35deg guide gate-passes + is a clean 1-DOF guide ALONG THE TRUE
    35deg freedom axis (the axis-aligned x/y probe under-reads to ~2)."""
    ang = 35.0
    spec = DOFSpec(kind="translation",
                   direction=(math.cos(math.radians(ang)),
                              math.sin(math.radians(ang))))
    comp = synthesize_from_dof(spec)
    v = verify_fact(comp, spec)
    assert v["gate_pass"] is True, v["gate"]
    # The headline ratio is the OBLIQUE probe along the true freedom axis.
    assert "oblique" in v, "expected an oblique (true-axis) probe for a 35deg guide"
    assert v["ratio"] > 50.0, f"oblique ratio too low: {v['ratio']}"


@pytest.mark.slow
def test_coupled_translate_remote_rotation_realized():
    """Coupled translate-y + remote-rotation (single blade): gate-passes + is soft in
    y, stiff in x. NOTE (Codex P2): the realized-FEA evidence here covers the
    TRANSLATIONAL DOF only (the y/x compliance ratio); the rotational DOF is
    algebraically correct-by-construction (reciprocity ~0) but NOT yet realized-
    measured (a rotational realized metric — rim/moment probe — is future work)."""
    spec = DOFSpec(kind="translate_and_remote_rotation", point=(40.0, 20.0))
    comp = synthesize_from_dof(spec)
    v = verify_fact(comp, spec)
    assert v["gate_pass"] is True, v["gate"]
    # Translational-DOF realized evidence only (rotational DOF algebraic, unmeasured).
    assert v["ratio"] > 100.0, f"y/x translational ratio too low: {v['ratio']}"


def test_degenerate_rotation_single_blade_fails_closed():
    """P1 (Codex 2026-06-18): a 1-blade rotation spec is under-constrained (leaves an
    extra DOF) and MUST raise, not silently return an extra-DOF mechanism."""
    with pytest.raises(ValueError, match="n_blades"):
        synthesize_from_dof({"kind": "rotation", "point": (60.0, 20.0), "n_blades": 1})


def test_degenerate_translation_zero_spacing_fails_closed():
    """P1: coincident guide blades (spacing 0) leave an extra rotational DOF -> raise."""
    with pytest.raises(ValueError, match="spacing"):
        synthesize_from_dof({"kind": "translation", "direction": (0.0, 1.0), "spacing_mm": 0.0})
