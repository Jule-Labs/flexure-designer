"""Parametrized family recipes — the nestable vocabulary for the try-all-pairs engine.

Each FamilyRecipe builds a standalone, world-grounded Composition (one input + one output
anchor, so it is inner-capable and chain-couplable) and declares its searchable geometry
bounds + the rigid body an inner grounds to when this family is a series-nesting OUTER.
compound = nest(build_guide(...), build_guide(...)) — the recipe layer reproduces Phase 2.
Spec: docs/superpowers/specs/2026-06-01-nest-phase3a-vocabulary-design.md
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)

_OOP_MM, _N_SEG = 3.0, 8


def _blade(iid, x, y, rot, L, t):
    return ModuleInstance(instance_id=iid, module_id="fixed_guided_blade", x_mm=x, y_mm=y,
                          rotation_deg=rot, parameters={"length_mm": L, "thickness_mm": t,
                          "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG}, label=iid)


def build_guide(params: dict, motion_axis: str = "x", *, cx: float = 20.0, y0: float = 5.0) -> Composition:
    """A parallel guide. motion_axis 'x' (vertical blades, stage moves x; the default,
    byte-identical to before) or 'y' (horizontal blades, stage moves y). host_body_id='stage'."""
    L = float(params["blade_len_mm"]); t = float(params["blade_t_mm"]); span = float(params["span_mm"])
    if motion_axis == "x":
        yo = y0 + L
        return Composition(
            envelope=EnvelopeRect(2 * cx + span, yo + 20.0),
            anchors=(
                Anchor("mA", "mount", cx - span / 2, y0), Anchor("mB", "mount", cx + span / 2, y0),
                Anchor("gin", "input", cx - span / 2, yo, force_n=1.0, max_stroke_mm=0.1, force_axis="x"),
                Anchor("gout", "output", cx + span / 2, yo, motion_axis="x"),
            ),
            modules=(_blade("bA", cx - span / 2, y0, 90.0, L, t),
                     _blade("bB", cx + span / 2, y0, 90.0, L, t),
                     ModuleInstance("stage", "rigid_island", cx, yo, 0.0,
                                    {"width_mm": span, "height_mm": 4.0}, label="stage")),
            label="guide",
        )
    if motion_axis == "y":
        return Composition(
            envelope=EnvelopeRect(2 * (cx + L) + 10.0, 2 * y0 + span + 20.0),
            anchors=(
                Anchor("mA", "mount", cx + L, y0 + span / 2), Anchor("mB", "mount", cx + L, y0 - span / 2),
                Anchor("gin", "input", cx - 2.0, y0, force_n=1.0, max_stroke_mm=0.1, force_axis="y"),
                Anchor("gout", "output", cx + 2.0, y0, motion_axis="y"),
            ),
            modules=(_blade("bA", cx + L, y0 + span / 2, 180.0, L, t),
                     _blade("bB", cx + L, y0 - span / 2, 180.0, L, t),
                     ModuleInstance("stage", "rigid_island", cx, y0, 0.0,
                                    {"width_mm": 4.0, "height_mm": span}, label="stage")),
            label="guide_y",
        )
    raise ValueError(f"motion_axis must be 'x' or 'y', got {motion_axis!r}")


def build_lever(params: dict, *, px: float = 20.0, py: float = 10.0) -> Composition:
    """A lever amplifier. host_body_id = 'lever'."""
    ia = float(params["input_arm_mm"]); oa = float(params["output_arm_mm"])
    hl = float(params["hinge_len_mm"]); ht = float(params["hinge_t_mm"])
    # Reducer levers (ia > ~15) need the pivot shifted right so the input anchor
    # at px−ia stays inside the envelope (which starts at x=0).
    px = max(px, ia + 5.0)
    yp = py + hl
    return Composition(
        envelope=EnvelopeRect(2 * (px + oa) + 10.0, yp + 20.0),
        anchors=(
            Anchor("base", "mount", px, py),
            Anchor("lin", "input", px - ia, yp, force_n=1.0, max_stroke_mm=0.05, force_axis="y"),
            Anchor("lout", "output", px + oa, yp, motion_axis="y"),
        ),
        modules=(ModuleInstance("lever", "lever", px, py, 0.0,
                                {"input_arm_mm": ia, "output_arm_mm": oa, "hinge_length_mm": hl,
                                 "hinge_thickness_mm": ht, "out_of_plane_thickness_mm": _OOP_MM,
                                 "n_seg": _N_SEG}, label="lever"),),
        label="lever",
    )


def build_compound_parallelogram(params: dict, motion_axis: str | None = None) -> Composition:
    """Compound parallelogram: two parallel guides in series (outer hosts inner on its stage).

    Reuses the existing trusted build_compound / nest() construction from compound.py
    rather than reimplementing geometry.  This function translates the unified 8-key params
    schema to the compound.py 6-key schema, then calls that builder directly.

    Unified params schema mapping (kind-relevant keys only; irrelevant keys are ignored):
      blade_len_mm   → outer_blade_len_mm  [12.0, 32.0] mm
      blade_t_mm     → outer_blade_t_mm    [0.30,  1.00] mm
      span_mm        → outer_span_mm       [16.0, 28.0] mm
      input_arm_mm   → inner_blade_len_mm  [10.0, 30.0] mm  (lever key reused w/ sentinel semantics)
      output_arm_mm  → inner_blade_t_mm    [0.30,  1.00] mm (lever key reused w/ sentinel semantics)
      hinge_len_mm   → inner_span_mm       [ 8.0, 18.0] mm  (lever key reused w/ sentinel semantics)
      hinge_t_mm     → 0.0 (unused sentinel — always ignored)
      motion_axis    → "x" (vertical blades, stage moves x) or "y" (horizontal blades, stage moves y).
                       Can also be passed as the motion_axis keyword arg (keyword wins over params key).

    Constraint: inner_span < outer_span − 2 mm (inner guide must fit inside outer stage).
    Raises ValueError if params violate this geometric constraint.

    host_body_id for nest_series outer: "stage1"
    Natural gain: ~1.0 (same direction = sign "same").
    """
    # motion_axis keyword arg takes precedence; fall back to params key; default "x".
    if motion_axis is None:
        motion_axis = str(params.get("motion_axis", "x"))

    if motion_axis not in ("x", "y"):
        raise ValueError(
            f"build_compound_parallelogram: motion_axis must be 'x' or 'y', got {motion_axis!r}."
        )

    # Translate unified schema → compound.py 6-key schema.
    compound_params = {
        "outer_blade_len_mm": float(params["blade_len_mm"]),
        "outer_blade_t_mm":   float(params["blade_t_mm"]),
        "outer_span_mm":      float(params["span_mm"]),
        "inner_blade_len_mm": float(params["input_arm_mm"]),
        "inner_blade_t_mm":   float(params["output_arm_mm"]),
        "inner_span_mm":      float(params["hinge_len_mm"]),
    }
    # Delegate to the existing trusted builder (compound.py) which calls nest() internally.
    # This preserves the validated compound.py geometry and anchor contract.
    from flexure_designer_gen3.builder.compound import build_compound  # noqa: PLC0415
    return build_compound(compound_params, motion_axis=motion_axis)


@dataclass(frozen=True)
class FamilyRecipe:
    family_id: str
    build: Callable[[dict], Composition]
    param_bounds: dict
    host_body_id: str
    supported_axes: tuple[str, ...]
    """Motion axes this recipe can build in.

    Used by the pair enumerators to filter out geometrically incompatible pairings:
    - valid_chained_pairs(axis): both recipes must support ``axis``.
    - valid_series_pairs: the inner recipe's supported_axes must intersect the outer's.
      (A x-mover nested inside a y-mover is geometrically definable but untested; excluded
      until there is evidence it works.)
    All three entries declare supported_axes explicitly — there is no default.
    """


FAMILY_RECIPES: dict[str, FamilyRecipe] = {
    "guide": FamilyRecipe(
        "guide", build_guide,
        {"blade_len_mm": (12.0, 32.0), "blade_t_mm": (0.30, 1.00), "span_mm": (8.0, 28.0)},
        "stage",
        # build_guide accepts motion_axis='x' (vertical blades) or 'y' (horizontal blades).
        supported_axes=("x", "y"),
    ),
    "lever": FamilyRecipe(
        "lever", build_lever,
        # Q-GCS-6(a): reducer regime verified at coupled fidelity 2026-06-11 (single-stage 100:1 audit-valid, 10.5 MPa)
        {"input_arm_mm": (3.0, 120.0), "output_arm_mm": (1.0, 60.0),
         "hinge_len_mm": (3.0, 8.0), "hinge_t_mm": (0.30, 0.80)},
        "lever",
        # build_lever has no motion_axis param; input force_axis is always 'y'.
        supported_axes=("y",),
    ),
    "compound_parallelogram": FamilyRecipe(
        "compound_parallelogram",
        build_compound_parallelogram,
        # Bounds taken from compound.py PARAM_BOUNDS (validated by compound_search.py runs).
        # Mapped to unified schema keys via the schema-translation in build_compound_parallelogram.
        {
            "blade_len_mm":   (12.0, 32.0),   # outer_blade_len_mm
            "blade_t_mm":     (0.30,  1.00),   # outer_blade_t_mm
            "span_mm":        (16.0, 28.0),    # outer_span_mm
            "input_arm_mm":   (10.0, 30.0),    # inner_blade_len_mm
            "output_arm_mm":  (0.30,  1.00),   # inner_blade_t_mm
            "hinge_len_mm":   (8.0,  18.0),    # inner_span_mm
        },
        "stage1",   # host_body_id: the outer stage of the compound
        # build_compound_parallelogram supports both 'x' (vertical blades) and 'y' (horizontal blades).
        supported_axes=("x", "y"),
    ),
}
