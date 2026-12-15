"""Builder example composition registry.

Every example here is verified to reach badge='audit-valid' (coupled FE
converges, stress within ceiling) at the coordinates and parameters listed,
OR verified with the linear precision solver (verification='precision' examples).
Do NOT change coordinates or parameters without re-running the audit gate.

API:
    list_examples() -> list[dict]          # [{id, name, description, verification}, ...]
    get_example(example_id: str) -> Composition  # raises KeyError if unknown
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.compound import (
    COMPOUND_PARALLELOGRAM_PARAMS,
    build_compound,
)
from flexure_designer_gen3.builder.precision_xy import build_precision_xy
from flexure_designer_gen3.builder.serpentine import build_serpentine

# ---------------------------------------------------------------------------
# Example 1: single fixed-guided blade (cantilever)
# ---------------------------------------------------------------------------

_BLADE_PARAMS = {
    "length_mm": 30.0,
    "thickness_mm": 0.5,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 8,
}

_SINGLE_BLADE_CANTILEVER = Composition(
    envelope=EnvelopeRect(width_mm=80.0, height_mm=40.0),
    anchors=(
        Anchor(
            id="base",
            role="mount",
            x_mm=0.0,
            y_mm=20.0,
        ),
        Anchor(
            id="drive",
            role="input",
            x_mm=30.0,
            y_mm=20.0,
            force_n=1.0,
            max_stroke_mm=0.1,
            force_axis="y",
        ),
        Anchor(
            id="readout",
            role="output",
            x_mm=30.0,
            y_mm=20.0,
            motion_axis="y",
        ),
    ),
    modules=(
        ModuleInstance(
            instance_id="blade",
            module_id="fixed_guided_blade",
            x_mm=0.0,
            y_mm=20.0,
            rotation_deg=0.0,
            parameters=_BLADE_PARAMS,
            label="blade",
        ),
    ),
)

_SINGLE_BLADE_CANTILEVER_META = {
    "id": "single_blade_cantilever",
    "name": "Single blade (cantilever)",
    "description": (
        "The simplest flexure: one spring-steel blade clamped to the base at its left end "
        "(the mount). Push the free tip and it bends; the tip moves. Everything else in the "
        "catalog builds on this."
    ),
    "verification": "cr",
}

# ---------------------------------------------------------------------------
# Example 2: parallel guide (1:1 stage)
# ---------------------------------------------------------------------------

_BLADE_PARAMS_V = {
    "length_mm": 20.0,
    "thickness_mm": 0.5,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 8,
}

_PARALLEL_GUIDE = Composition(
    envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
    anchors=(
        Anchor(
            id="baseA",
            role="mount",
            x_mm=10.0,
            y_mm=5.0,
        ),
        Anchor(
            id="baseB",
            role="mount",
            x_mm=30.0,
            y_mm=5.0,
        ),
        Anchor(
            id="drive",
            role="input",
            x_mm=10.0,
            y_mm=25.0,
            force_n=1.0,
            max_stroke_mm=0.1,
            force_axis="x",
        ),
        Anchor(
            id="readout",
            role="output",
            x_mm=30.0,
            y_mm=25.0,
            motion_axis="x",
        ),
    ),
    modules=(
        ModuleInstance(
            instance_id="left_blade",
            module_id="fixed_guided_blade",
            x_mm=10.0,
            y_mm=5.0,
            rotation_deg=90.0,
            parameters=_BLADE_PARAMS_V,
            label="left blade",
        ),
        ModuleInstance(
            instance_id="right_blade",
            module_id="fixed_guided_blade",
            x_mm=30.0,
            y_mm=5.0,
            rotation_deg=90.0,
            parameters=_BLADE_PARAMS_V,
            label="right blade",
        ),
        ModuleInstance(
            instance_id="moving_stage",
            module_id="rigid_island",
            x_mm=20.0,
            y_mm=25.0,
            rotation_deg=0.0,
            parameters={"width_mm": 20.0, "height_mm": 10.0},
            label="moving stage",
        ),
    ),
)

_PARALLEL_GUIDE_META = {
    "id": "parallel_guide",
    "name": "Parallel guide (1:1 stage)",
    "description": (
        "A parallel guide. Two blades are clamped to the base at the bottom (the two mounts) "
        "and carry the moving stage between them. Push at the input and the stage translates "
        "1:1; the blades bend to allow it while keeping the stage from rotating. This is the "
        "workhorse of precise straight-line flexure motion."
    ),
    "verification": "cr",
}

# ---------------------------------------------------------------------------
# Example 3: lever amplifier (3×, inverting)
# ---------------------------------------------------------------------------
# Geometry verified audit-valid via test_lever._lever_comp(a=8, b=24).
# Hinge root (mount) at (40, 10); pivot at (40, 14); hinge_length=4 mm.
# input tip  = (32, 14)  [40 - 8]
# output tip = (64, 14)  [40 + 24]
# amplification = output_arm / input_arm = 24 / 8 = 3× (inverting).

_LEVER_AMPLIFIER = Composition(
    envelope=EnvelopeRect(width_mm=160.0, height_mm=120.0),
    anchors=(
        Anchor(
            id="base",
            role="mount",
            x_mm=40.0,
            y_mm=10.0,
        ),
        Anchor(
            id="drive",
            role="input",
            x_mm=32.0,
            y_mm=14.0,
            force_n=1.0,
            max_stroke_mm=0.05,
            force_axis="y",
        ),
        Anchor(
            id="readout",
            role="output",
            x_mm=64.0,
            y_mm=14.0,
            motion_axis="y",
        ),
    ),
    modules=(
        ModuleInstance(
            instance_id="lever",
            module_id="lever",
            x_mm=40.0,
            y_mm=10.0,
            rotation_deg=0.0,
            parameters={
                "input_arm_mm": 8.0,
                "output_arm_mm": 24.0,
                "hinge_length_mm": 4.0,
                "hinge_thickness_mm": 0.5,
                "out_of_plane_thickness_mm": 3.0,
                "n_seg": 8,
            },
            label="lever",
        ),
    ),
)

_LEVER_AMPLIFIER_META = {
    "id": "lever_amplifier",
    "name": "Lever amplifier (3×)",
    "description": (
        "A lever amplifier: a rigid arm pivots on a compliant flexure hinge clamped to the base. "
        "Drive the short arm (input) and the long arm (output) moves about 3× as far, in the "
        "opposite direction. Drive the long arm instead and it REDUCES motion — turning a coarse "
        "actuator into fine, precise travel. "
        "Amplification = output-arm / input-arm."
    ),
    "verification": "cr",
}

# ---------------------------------------------------------------------------
# Example 4: precision reducer (100:1, linear-verified)
# ---------------------------------------------------------------------------
# Geometry: reduction lever (input arm 100 mm, output arm 1 mm) -> thin
# vertical compliant coupler blade -> vertical rigid stage bar ->
# parallel pair of horizontal guide blades.
#
# The CR nonlinear solver cannot converge at the nm-scale stroke this reducer
# uses. verification='precision' gates it on the linear precision solver instead.
# Verified: reduction_ratio ~100, parasitic_frac ~0.62% (<1%), tilt ~4.3e-3 rad/mm.

def _precision_reducer(long_arm: float = 100.0, short_arm: float = 1.0) -> Composition:
    """Build the verified precision reducer composition.

    Positional recipe (auto-positioned so long-arm levers fit left of origin):
    - lever pivot at (LX, 15) where LX = long_arm + 20
    - compliant coupler: vertical fixed_guided_blade at lever output tip
    - rigid stage: vertical rigid_link_straight connecting coupler top to guides
    - parallel guide pair: horizontal fixed_guided_blades anchored at guide mounts
    """
    LX = long_arm + 20.0
    coupler_t = 0.2
    coupler_len = 6.0
    guide_L = 30.0
    guide_t = 0.4
    stage_h = 6.0

    Lout = (LX + short_arm, 19.0)   # lever output tip = coupler base
    Sb = (Lout[0], 25.0)            # coupler top = stage bottom
    St = (Sb[0], 31.0)              # stage top = output readout

    lev = ModuleInstance(
        instance_id="lev",
        module_id="lever",
        x_mm=LX,
        y_mm=15.0,
        rotation_deg=0.0,
        parameters={
            "input_arm_mm": long_arm,
            "output_arm_mm": short_arm,
            "hinge_length_mm": 4.0,
            "hinge_thickness_mm": 0.5,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 8,
        },
        label="reduction lever",
    )
    coupler = ModuleInstance(
        instance_id="cpl",
        module_id="fixed_guided_blade",
        x_mm=Lout[0],
        y_mm=Lout[1],
        rotation_deg=90.0,
        parameters={
            "length_mm": coupler_len,
            "thickness_mm": coupler_t,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 8,
        },
        label="compliant coupler",
    )
    stage = ModuleInstance(
        instance_id="stg",
        module_id="rigid_link_straight",
        x_mm=Sb[0],
        y_mm=Sb[1],
        rotation_deg=90.0,
        parameters={"length_mm": stage_h, "link_width_mm": 4.0},
        label="output stage",
    )
    gA = ModuleInstance(
        instance_id="gA",
        module_id="fixed_guided_blade",
        x_mm=Sb[0] + guide_L,
        y_mm=Sb[1],
        rotation_deg=180.0,
        parameters={
            "length_mm": guide_L,
            "thickness_mm": guide_t,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 8,
        },
        label="guide blade",
    )
    gB = ModuleInstance(
        instance_id="gB",
        module_id="fixed_guided_blade",
        x_mm=St[0] + guide_L,
        y_mm=St[1],
        rotation_deg=180.0,
        parameters={
            "length_mm": guide_L,
            "thickness_mm": guide_t,
            "out_of_plane_thickness_mm": 3.0,
            "n_seg": 8,
        },
        label="guide blade",
    )
    envelope_w = LX + short_arm + guide_L + 40.0
    return Composition(
        envelope=EnvelopeRect(width_mm=envelope_w, height_mm=90.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=LX, y_mm=15.0),
            Anchor(
                id="drive",
                role="input",
                x_mm=LX - long_arm,
                y_mm=19.0,
                force_n=1.0,
                max_stroke_mm=0.005,
                force_axis="y",
            ),
            Anchor(id="gmA", role="mount", x_mm=Sb[0] + guide_L, y_mm=Sb[1]),
            Anchor(id="gmB", role="mount", x_mm=St[0] + guide_L, y_mm=St[1]),
            Anchor(
                id="readout",
                role="output",
                x_mm=St[0],
                y_mm=St[1],
                motion_axis="y",
            ),
        ),
        modules=(lev, coupler, stage, gA, gB),
    )


_PRECISION_REDUCER = _precision_reducer()

_PRECISION_REDUCER_META = {
    "id": "precision_reducer",
    "name": "Precision reducer (100:1)",
    "description": (
        "A precision motion REDUCER: a coarse screw input on the long lever arm is reduced "
        "~100x to a fine, repeatable output of tens of nanometers. A compliant coupler + a "
        "parallel-guided output stage hold the output straight and tilt-free (off-axis error "
        "well under 1%). Verified with the linear solver (the right tool at the nm scale)."
    ),
    "verification": "precision",
}

# ---------------------------------------------------------------------------
# Example 5: compound parallelogram (NEST + search-tuned)
# ---------------------------------------------------------------------------
# Built by nesting an inner parallel-guide inside an outer guide's moving stage
# (the NEST operator), with the inner-vs-outer proportions search-tuned (NSGA-II,
# Phase 2 2026-06-01) to cancel the residual output tilt. Recipe + frozen params
# live in builder/compound.py.

_COMPOUND_PARALLELOGRAM = build_compound(COMPOUND_PARALLELOGRAM_PARAMS)

_COMPOUND_PARALLELOGRAM_META = {
    "id": "compound_parallelogram",
    "name": "Compound parallelogram (tilt-tuned)",
    "description": (
        "A compound parallelogram: a parallel guide nested inside another guide's moving "
        "stage. The two stages share the load so the output translates straight with the "
        "arc/droop parasitic cancelled; the inner-vs-outer proportions were search-tuned to "
        "drive the residual output tilt to near zero (~540x below a symmetric layout). "
        "Built by nesting two guides with the NEST operator."
    ),
    "verification": "precision",
}

# ---------------------------------------------------------------------------
# Example 6: flexure pivot (rotary notch hinge, fabricated at a 45° rest angle)
# ---------------------------------------------------------------------------
# The notch_hinge primitive as a standalone rotary joint: a rigid arm clamped to
# ground at one end (port_a) pivots on a thin compliant notch; driving the free
# end (port_b) rotates it about the notch. Single-piece / planar. The notch is
# fabricated at a 45° rest angle (the arm's unstressed neutral position), so it
# demonstrates the configurable rest angle. Coupled-FE audit-valid at the 0.3 mm
# working stroke; the live slider previews the rotary swing.

def _flexure_pivot(rest_angle_deg: float = 45.0, lug: float = 14.0,
                   notch: float = 3.0) -> Composition:
    import math
    params = {
        # 0.5 mm notch: a thin compliant flexure (same as the blade examples) that
        # also inverts to ONE connected single-piece part for both wire-EDM and FDM.
        "notch_thickness_mm": 0.5,
        "notch_length_mm": notch,
        "lug_length_mm": lug,
        "rest_angle_deg": rest_angle_deg,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }
    th = math.radians(rest_angle_deg)
    c, s = math.cos(th), math.sin(th)
    # port_b local position (n3) per the notch_hinge geometry convention:
    # n0=(0,0) -> n1=(lug,0) -> n2=(lug+notch·c, notch·s) -> n3 = n2 + lug·(c,s).
    pb_local_x = lug + notch * c + lug * c
    pb_local_y = notch * s + lug * s
    HX, HY = 25.0, 28.0  # hinge placement; port_a (local origin) sits here
    pbx, pby = HX + pb_local_x, HY + pb_local_y
    return Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=80.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=HX, y_mm=HY),
            Anchor(id="drive", role="input", x_mm=pbx, y_mm=pby,
                   force_n=1.0, max_stroke_mm=0.3, force_axis="y"),
            Anchor(id="readout", role="output", x_mm=pbx, y_mm=pby, motion_axis="y"),
        ),
        modules=(
            ModuleInstance(
                instance_id="hinge", module_id="notch_hinge",
                x_mm=HX, y_mm=HY, rotation_deg=0.0,
                parameters=dict(params), label="flexure pivot",
            ),
        ),
    )


_FLEXURE_PIVOT = _flexure_pivot()
_FLEXURE_PIVOT_META = {
    "id": "flexure_pivot",
    "name": "Flexure pivot (rotary hinge)",
    "description": (
        "A notch hinge used as a standalone ROTARY joint: a rigid arm pivots on a "
        "thin compliant notch, clamped to ground at one end. Drive the free end and "
        "it rotates about the notch — a single-piece flexure pivot, no parts to "
        "assemble. The notch is fabricated at a 45° rest angle (the arm's unstressed "
        "neutral position), so it flexes about that angle. The first rotary "
        "primitive; the configurable rest angle is what enables angled mechanisms "
        "like bell cranks and bridges. Drag the input slider to watch it swing."
    ),
    "verification": "cr",
}

# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Example 8: serpentine folded-beam flexure (compact long-travel spring)
# ---------------------------------------------------------------------------
# Symmetric pair of 3-fold meander strands sharing a central shuttle.
# Verified: gate passes (zero failures), verify_realized ok=True + dof_ok=True,
# straightness uy/ux ≈ 238 (vs lone strand ~2.1 — 113× improvement by symmetry).
# Realized tip compliance: uy ≈ 7.12e-2 mm/N under 1 N y-load.

_SERPENTINE = build_serpentine()

_SERPENTINE_META = {
    "id": "serpentine",
    "name": "Serpentine folded-beam spring",
    "description": (
        "A compact long-travel compliant spring: two mirror-symmetric meander "
        "strands (3 folds each) share a central rigid shuttle. Each strand is a "
        "series of horizontal spring-steel blades joined at alternating ends by "
        "short vertical rigid links — a folded-beam meander. Symmetry cancels the "
        "parasitic x-motion and rotation that make a lone strand floppy, leaving "
        "clean straight-line y-travel (straightness uy/ux ≈ 238, vs ≈ 2.1 for one "
        "strand alone). Packs ~3× a single blade's compliant length into a compact "
        "footprint. Composed from standard primitives — no new primitive needed. "
        "Verified at realized FEA fidelity (gate-clean, articulating, dof_ok=True)."
    ),
    "verification": "cr",
}

_PRECISION_XY_META = {
    "id": "precision_xy",
    "name": "Precision XY (mirror-guide ⊕ guide)",
    "description": (
        "A precision-carrying 2-DOF XY stage — Option A's first composed non-guide multi-DOF. "
        "A coupled mirror guide (two mirrored parallelogram chains sharing one rigid plate, so "
        "the parasitic arc cancels) provides a stiff, straight, 1:1 PRECISION Y output; a plain "
        "guide rides that plate for X. Distinct from a plain XY stage (guide+guide) — one axis "
        "is a high-precision mirror-cancelled stage. Composed by the generative stack operator; "
        "realized-FEA-validated at the fine mesh (gate-clean, independence 0.988, suppression "
        "2.93x, balance 0.984)."
    ),
    "verification": "cr",
}
_PRECISION_XY = build_precision_xy()

_REGISTRY: dict[str, tuple[dict, Composition]] = {
    "single_blade_cantilever": (_SINGLE_BLADE_CANTILEVER_META, _SINGLE_BLADE_CANTILEVER),
    "parallel_guide": (_PARALLEL_GUIDE_META, _PARALLEL_GUIDE),
    "lever_amplifier": (_LEVER_AMPLIFIER_META, _LEVER_AMPLIFIER),
    "precision_reducer": (_PRECISION_REDUCER_META, _PRECISION_REDUCER),
    "compound_parallelogram": (_COMPOUND_PARALLELOGRAM_META, _COMPOUND_PARALLELOGRAM),
    "flexure_pivot": (_FLEXURE_PIVOT_META, _FLEXURE_PIVOT),
    "precision_xy": (_PRECISION_XY_META, _PRECISION_XY),
    "serpentine": (_SERPENTINE_META, _SERPENTINE),
}


def list_examples() -> list[dict]:
    """Return a summary list of all registered examples.

    Each entry: {"id": str, "name": str, "description": str, "verification": str}.
    Order matches registration order.
    """
    return [meta for meta, _comp in _REGISTRY.values()]


def get_example(example_id: str) -> Composition:
    """Return the Composition for the given example_id.

    Raises KeyError if example_id is not in the registry.
    """
    if example_id not in _REGISTRY:
        raise KeyError(f"unknown example {example_id!r}; available: {list(_REGISTRY)}")
    _meta, comp = _REGISTRY[example_id]
    return comp
