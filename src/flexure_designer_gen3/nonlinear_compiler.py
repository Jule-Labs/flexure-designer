"""Phase H1 — beam compiler for the co-rotational nonlinear verifier.

Compiles a :class:`CompiledCandidate` (and optionally a polished density
field) into a :class:`NonlinearModel` of nodes + co-rotational frame
elements per the merged plan
(``docs/superpowers/plans/2026-05-07-phase-h-merged.md``).

Pinned decisions (do NOT relitigate during edits):

- ``n_blade_pairs`` interpretation (Q45 Day 49, family-specific):
    * ``compound_parallelogram``: effective blade count. The schema "pair" maps
      to one blade for ``A`` and ``I_z``. The compiler uses ``n_blades_effective``
      internally, equal to the raw ``n_blade_pairs`` value.
    * ``parallel_blade``: physical pairs. The schema "pair" means one pair = two
      blades; the dedicated ``_compile_parallel_blade`` emits N = 2 × n_blade_pairs
      individual blade elements.
    Every compiled model carries a ``model_warnings`` entry naming the convention.
- Section properties for in-plane bending:
    ``A    = n_blades_effective * t * h``
    ``I_z  = n_blades_effective * h * t**3 / 12``
  with ``t = blade_thickness_mm`` (in-plane flexure width) and
  ``h = spec.plate_thickness_mm`` (out-of-plane plate depth).
  ``I_z`` MUST use ``t**3``. Using ``h**3`` is a textbook error and the
  reviewer flagged it explicitly.
- Two compile modes (:class:`CompileMode`):
    * ``PARAMETRIC``: section properties from architecture parameters only.
    * ``DENSITY_CALIBRATED``: section properties scaled by mean density inside
      the corresponding flexure region of ``polished_density``. The exact rule
      is region-mean (see :func:`_region_mean_density`); the calibration scales
      ``n_blades_effective`` by the mean density and recomputes ``A`` and
      ``I_z``. Reported as a ``model_warnings`` entry.
- Per-family mapping:
    * ``compound_parallelogram`` (flag-OFF, the default):
      2 frame elements, one per stage, joined at an auto-generated mid-stage
      carrier node. Length per stage element = ``blade_length / 2``. Section
      props with ``n_blades_effective = n_blade_pairs``.
    * ``compound_parallelogram`` (M4 v0, flag-ON via
      ``spec.physical_blade_spacing=True``): textbook structure with two
      blade pairs separated along motion_axis by ``carrier_height_mm`` and a
      rigid carrier strip. Emits ``2 sides × 2 stages × n_blade_pairs``
      compliant blade elements (8 at default ``n_blade_pairs=2``) + rigid
      stubs through carrier anchor nodes. Each blade is one physical
      element with ``blade_count=1`` (NOT n_eff-aggregated). See
      ``_compile_compound_parallelogram_flag_on``.
    * ``lever``: 2 frame elements meeting at an auto-generated pivot node.
      The two-element-with-pivot form is chosen over the one-element-with-
      offset-fulcrum form because a real pivot node lets the H3 co-rotational
      solver carry the pivot rotation directly via the ``theta`` DOF
      constrained by a moment spring ``K_theta = E * I_pivot / L_pivot``.
    * ``parallel_blade``: N = 2 × n_blade_pairs individual blade elements,
      each with per-blade area/inertia (Q45 dedicated compiler, Day 49).
    * ``folded_beam``, ``bridge``, ``double_compound``: single conservative-default
      frame element + a "fallback mapping" ``model_warnings`` entry. Real per-family
      mappings deferred to H2/H4.

Connectivity validation reuses :func:`nonlinear.validate_connectivity` from
H0 and surfaces a typed exception (:class:`NonlinearCompilationError`) on
failure.
"""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

from flexure_designer_gen3.architecture import FlexureEdge
from flexure_designer_gen3.blade_layout import compute_blade_offsets
from flexure_designer_gen3.compiler import CompiledCandidate
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
    PivotGroundedDof,
    PivotMomentSpring,
    validate_connectivity,
)
from flexure_designer_gen3.spec import FlexureProblemSpec, Region


# ---------------------------------------------------------------------------
# Public typed exceptions / enums
# ---------------------------------------------------------------------------


class NonlinearCompilationError(Exception):
    """Raised when the architecture cannot be compiled to a NonlinearModel.

    The H0 disconnected fixture (``tests/.../disconnected_lever.json``)
    exercises this path. The exception message names the specific failure
    so the orchestrator can record it in the verdict diagnostic.
    """


class LeverGeometryMismatch(NonlinearCompilationError):
    """Raised when a lever element's parameter arm length disagrees with the
    geometric distance between its endpoint nodes beyond a small tolerance.

    Per the H2 reviewer packet (Finding 3): the H2 frame solver assembles
    stiffness from the geometric node distance, NOT ``elem.length_mm``.
    If the architecture parameter ``input_arm_mm`` / ``output_arm_mm`` does
    not agree with the centroid-to-centroid distance, the H2 ratio cannot
    reflect the architecture's intended kinematics. Treat ``length_mm`` as
    a diagnostic field; rely on geometry as the source of truth.
    """


class LeverDegenerateError(NonlinearCompilationError):
    """Raised when a compiled lever has a perpendicular moment arm below the
    spec's ``fabrication.min_feature_mm`` floor.

    Per the H2 reviewer packet (Finding 4): a lever whose input port is
    colinear with its pivot along the load axis has zero moment arm. The
    +y input load cannot induce pivot rotation; the lever degenerates to
    a 1:1 axial train. The Phase H ladder caught this on Day 31; the
    degeneracy check makes it impossible for the search to rediscover.
    """


class CompileMode(str, enum.Enum):
    PARAMETRIC = "parametric"
    DENSITY_CALIBRATED = "density_calibrated"


# Pinned warning text — Family-specific n_blade_pairs interpretation (Q45 Day 49;
# extended 2026-05-13 with M4 v0 flag-on semantics per
# `docs/reviewer/2026-05-13-gen3-m4-v0-implementation-reviewer-packet.md` P2).
# The convention now has THREE branches:
# - compound_parallelogram flag-OFF (existing) — effective-count (n_blade_pairs
#   directly scales section A and I_z of two collinear stage elements)
# - compound_parallelogram flag-ON (M4 v0, physical_blade_spacing=True) —
#   physical-chains: emits `2 × 2 × n_blade_pairs` blade elements per side per
#   stage, each with blade_count=1, section per single blade
# - parallel_blade — physical-pairs: emits N = 2 × n_blade_pairs individual
#   blades (M1+, flag-ON only; flag-OFF emits one equivalent beam)
N_BLADE_PAIRS_WARNING = (
    "Convention as of M4 v0 (2026-05-13): "
    "`compound_parallelogram` flag-OFF interprets `n_blade_pairs` as an EFFECTIVE "
    "blade count (single equivalent beam scaled by n_blade_pairs); flag-ON "
    "(physical_blade_spacing=True) interprets it as PARALLEL CHAINS PER SIDE PER "
    "STAGE and emits 2 × 2 × n_blade_pairs blade elements with blade_count=1 each. "
    "`parallel_blade` flag-ON interprets it as PHYSICAL PAIRS and emits "
    "N = 2 × n_blade_pairs individual blade elements; flag-OFF emits one equivalent "
    "beam. See `docs/experiments/2026-05-09-gen3-v1-day49-q45-parallel-blade-compiler.md` "
    "and `docs/experiments/2026-05-13-gen3-m4-v0-compound-parallelogram-first-experiment.md`."
)


# Density calibration rule, recorded verbatim in model_warnings on every
# DENSITY_CALIBRATED compile so future readers can identify which rule
# produced the calibrated section properties.
DENSITY_CALIBRATION_RULE = (
    "density_calibrated: A and I_z scaled by region mean density (mean(rho) "
    "over the bounding box between source and target body regions); "
    "applied as a multiplicative factor on n_blades_effective"
)


# Pivot length fallback for the lever moment spring. The lever schema does
# not currently expose ``pivot_length_mm`` (only ``pivot_thickness_mm`` and
# ``lever_thickness_mm``). Documented v0 fallback: use the lever thickness
# as the pivot length, since the pivot is a notch carved through the lever
# arm. The H1 brief permits this and asks for an explicit rule.
PIVOT_LENGTH_FALLBACK_RULE = (
    "lever pivot length defaults to lever_thickness_mm "
    "(no pivot_length_mm in schema; revisit in v1.1)"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def material_E_mpa(spec: FlexureProblemSpec) -> float:
    """Return Young's modulus in MPa for the spec material.

    The spec carries only ``material_name``; we resolve it via the same
    rule used by ``compiler._build_multiport_stub`` (Al6061-T6 fallback).
    """
    name = spec.material_name.lower().replace("-", "").replace("_", "")
    if "al" in name and "6061" in name:
        return 68_900.0
    # Default fallback matches the existing compiler convention.
    return 68_900.0


def _region_centroid(region: Region) -> tuple[float, float]:
    return 0.5 * (region.x0 + region.x1), 0.5 * (region.y0 + region.y1)


def _bbox_between(src: Region, dst: Region) -> Region:
    return Region(
        x0=min(src.x0, dst.x0),
        y0=min(src.y0, dst.y0),
        x1=max(src.x1, dst.x1),
        y1=max(src.y1, dst.y1),
    )


def _region_mean_density(rho: np.ndarray, region: Region, spec: FlexureProblemSpec) -> float:
    """Return mean polished density inside the given region.

    ``rho`` is a 2D array on the full domain grid. We map mm-coordinates to
    pixel indices via the spec's ``domain_*_mm`` fields. The result is
    clipped to ``[0, 1]`` and returned as a plain float.
    """
    if rho.ndim != 2:
        raise NonlinearCompilationError(
            f"polished_density must be 2D, got shape {rho.shape}"
        )
    nx, ny = rho.shape[1], rho.shape[0]  # rho indexed [row=y, col=x]
    x0 = max(0, int(math.floor(region.x0 / spec.domain_width_mm * nx)))
    x1 = min(nx, int(math.ceil(region.x1 / spec.domain_width_mm * nx)))
    y0 = max(0, int(math.floor(region.y0 / spec.domain_height_mm * ny)))
    y1 = min(ny, int(math.ceil(region.y1 / spec.domain_height_mm * ny)))
    if x1 <= x0 or y1 <= y0:
        return 1.0  # degenerate region; default to no calibration shrinkage
    block = rho[y0:y1, x0:x1]
    if block.size == 0:
        return 1.0
    return float(np.clip(block.mean(), 0.0, 1.0))


def _section_props(n_blades_effective: float, t_mm: float, h_mm: float) -> tuple[float, float]:
    """Return ``(A_mm2, I_z_mm4)`` per the pinned formula.

    ``A = n * t * h``,  ``I_z = n * h * t**3 / 12``
    """
    A = n_blades_effective * t_mm * h_mm
    I_z = n_blades_effective * h_mm * t_mm**3 / 12.0
    return A, I_z


def _regions_by_body(compiled: CompiledCandidate) -> dict[str, Region]:
    """Recover the per-body Region map from the compiled beam_network."""
    return {n.name: n.region for n in compiled.beam_network.nodes}


# ---------------------------------------------------------------------------
# Per-family compilation
# ---------------------------------------------------------------------------


@dataclass
class _CompileContext:
    spec: FlexureProblemSpec
    compiled: CompiledCandidate
    regions_by_body: dict[str, Region]
    mode: CompileMode
    polished_density: np.ndarray | None
    nodes: list[NonlinearNode] = field(default_factory=list)
    elements: list[CorotationalBeamElement] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # P1 #2 schema bump: now lists of PivotMomentSpring / PivotGroundedDof
    # dataclasses; these are passed through the NonlinearModel constructor
    # (instead of side-channel id(model) -> dict mappings).
    pivot_moment_springs: list[PivotMomentSpring] = field(default_factory=list)
    pivot_grounded_dofs: list[PivotGroundedDof] = field(default_factory=list)
    lever_metadata: list[dict] = field(default_factory=list)
    _node_names: set[str] = field(default_factory=set)

    def add_node(self, node: NonlinearNode) -> None:
        if node.name in self._node_names:
            return
        self.nodes.append(node)
        self._node_names.add(node.name)

    def has_node(self, name: str) -> bool:
        return name in self._node_names

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def density_factor(self, edge: FlexureEdge) -> float:
        """Return the multiplier to apply to ``n_blades_effective``.

        Returns ``1.0`` in PARAMETRIC mode. In DENSITY_CALIBRATED mode,
        returns the region mean of ``polished_density`` over the bounding
        box between ``edge.source`` and ``edge.target`` body regions.
        """
        if self.mode == CompileMode.PARAMETRIC:
            return 1.0
        if self.polished_density is None:
            raise NonlinearCompilationError(
                "DENSITY_CALIBRATED mode requires a polished_density array"
            )
        src = self.regions_by_body[edge.source]
        dst = self.regions_by_body[edge.target]
        bbox = _bbox_between(src, dst)
        return _region_mean_density(self.polished_density, bbox, self.spec)


def _ensure_body_node(ctx: _CompileContext, body_name: str) -> str:
    """Ensure a NonlinearNode exists for the given body; return its name."""
    if ctx.has_node(body_name):
        return body_name
    region = ctx.regions_by_body[body_name]
    cx, cy = _region_centroid(region)
    # Map architecture body role -> nonlinear node role.
    role = "mount"
    fixed = False
    for body in ctx.compiled.candidate.bodies:
        if body.name == body_name:
            role = body.role
            fixed = body.role == "mount"
            break
    ctx.add_node(NonlinearNode(name=body_name, x_mm=cx, y_mm=cy, role=role, fixed=fixed))
    return body_name


def _compile_compound_parallelogram(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Two stages joined at an auto-generated mid-stage carrier node.

    M4 v0 (2026-05-13): under ``ctx.spec.physical_blade_spacing=True``, dispatches
    to ``_compile_compound_parallelogram_flag_on`` which emits the textbook
    8-element compound-parallelogram structure (2 sides × 2 stages × n_blade_pairs
    parallel blades + two rigid carrier anchor nodes of extent carrier_height_mm).
    Under flag-OFF (the existing default), the original 2-element simplified path
    is preserved byte-identically for backward compatibility with the four composite
    families (compound_only, lever_then_compound, compound_then_lever, stacked_compound)
    that emit compound_parallelogram edges.
    """
    if getattr(ctx.spec, "physical_blade_spacing", False):
        _compile_compound_parallelogram_flag_on(ctx, edge)
        return

    # --- Existing 2-element flag-OFF path (unchanged) ---
    spec = ctx.spec
    src_name = _ensure_body_node(ctx, edge.source)
    dst_name = _ensure_body_node(ctx, edge.target)
    src = ctx.regions_by_body[edge.source]
    dst = ctx.regions_by_body[edge.target]

    # Mid-stage carrier node: midpoint between source and target centroids.
    sx, sy = _region_centroid(src)
    dx, dy = _region_centroid(dst)
    cx, cy = 0.5 * (sx + dx), 0.5 * (sy + dy)
    carrier_name = f"{edge.name}__mid_carrier"
    ctx.add_node(NonlinearNode(
        name=carrier_name, x_mm=cx, y_mm=cy, role="carrier", fixed=False
    ))

    n_pairs = float(edge.params["n_blade_pairs"])
    t = float(edge.params["blade_thickness_mm"])
    h = spec.plate_thickness_mm
    blade_length = float(edge.params["blade_length_mm"])
    n_eff = n_pairs * ctx.density_factor(edge)
    A, I_z = _section_props(n_eff, t, h)
    L_stage = blade_length / 2.0
    n_blades_int = max(1, int(round(n_pairs)))

    E = material_E_mpa(spec)
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__stage_a",
        node_a=src_name, node_b=carrier_name,
        E_mpa=E, area_mm2=A, inertia_mm4=I_z,
        length_mm=L_stage,
        family="compound_parallelogram",
        blade_count=n_blades_int,
    ))
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__stage_b",
        node_a=carrier_name, node_b=dst_name,
        E_mpa=E, area_mm2=A, inertia_mm4=I_z,
        length_mm=L_stage,
        family="compound_parallelogram",
        blade_count=n_blades_int,
    ))


def _compile_compound_parallelogram_flag_on(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Physical compound-parallelogram compiler (M4 v0, physical_blade_spacing=True).

    Emits the textbook 8-element compound-parallelogram structure at the default
    n_blade_pairs=2:  2 sides × 2 stages × n_blade_pairs parallel blade chains.

    Stub-stiffness caveat (reviewer P2, Task 3): the rigid stubs emitted here
    extend along blade_axis for distances up to ``blade_length_mm`` (≈ 10-30 mm
    in typical genomes), which is categorically different from
    ``_compile_parallel_blade``'s stubs (length ≈ ``blade_spacing_mm/2`` ≈ 1-4 mm).
    The ``STUB_STIFFNESS_RATIO = 1000.0`` value was validated by M1.5 for the
    short-offset case; whether it is adequate for long-arm stubs has NOT been
    independently verified. M4 v0 Task 5 (kinematic-validity gate) and Task 6
    (sensitivity sweep) will surface CR convergence failure if the ratio is
    inadequate. If those tests show parasitic compliance contaminating the
    rotational-cancellation property, raise the ratio in a follow-up commit.

    **Geometry convention:**

    - ``motion_axis``: unit vector from source body centroid to target body centroid
      (the direction of intended translation).  Fallback to +y when centroids coincide.
    - ``blade_axis``: 90°-CCW rotation of motion_axis (the direction each blade spans).
      Fallback to +x when centroids coincide.
    - Lower blade-pair: at ``mid + (−carrier_height_mm/2) × motion_axis``.
    - Upper blade-pair: at ``mid + (+carrier_height_mm/2) × motion_axis``.
    - Each blade pair is stacked along motion_axis by offsets from
      ``compute_blade_offsets(n_blade_pairs, blade_spacing_derived)``.
    - ``blade_spacing_derived = min(carrier_height_mm * 0.4, blade_length_mm * 0.2)``
      — fits within the carrier height while being physically sensible.
    - ``frame_anchor_x``: lateral inset (along blade_axis) from body centroid to the
      blade frame-end.  Set to ``max(0.1, min(src_width, dst_width) * 0.5 − 0.1 ×
      min(src_width, dst_width))`` = 90 % of half the narrower body width.

    **Node inventory** (per blade: 2 endpoint nodes + 2 rigid stubs):

    - ``{edge.name}__lower_{side}_blade_{i:02d}__src`` — lower-stage frame-end (input side)
    - ``{edge.name}__lower_{side}_blade_{i:02d}__tgt`` — lower-stage carrier-end
    - ``{edge.name}__upper_{side}_blade_{i:02d}__src`` — upper-stage carrier-end
    - ``{edge.name}__upper_{side}_blade_{i:02d}__tgt`` — upper-stage output-end
    - ``{edge.name}__carrier_lower`` — shared carrier anchor node at lower-pair centre
    - ``{edge.name}__carrier_upper`` — shared carrier anchor node at upper-pair centre

    **Rigid stubs** (family="rigid_stub", stiffness = STUB_STIFFNESS_RATIO × blade section):

    - lower frame-end → src_name  (input/mount body anchor)
    - lower carrier-end → {edge.name}__carrier_lower
    - upper carrier-end → {edge.name}__carrier_upper
    - upper output-end → dst_name  (output body anchor)

    M1.5 stiffness convention: ``STUB_STIFFNESS_RATIO = 1000.0`` × per-blade section.
    """
    spec = ctx.spec
    src_name = _ensure_body_node(ctx, edge.source)
    dst_name = _ensure_body_node(ctx, edge.target)
    src_region = ctx.regions_by_body[edge.source]
    dst_region = ctx.regions_by_body[edge.target]

    # Source and target body centroids.
    sx, sy = _region_centroid(src_region)
    tx, ty = _region_centroid(dst_region)

    # Chord (motion) direction: source → target, normalised.
    chord_x = tx - sx
    chord_y = ty - sy
    chord_len = math.hypot(chord_x, chord_y)

    if chord_len < 1e-9:
        ctx.warn(
            f"compound_parallelogram edge {edge.name!r}: source and target body "
            f"centroids are coincident (chord_len < 1e-9); using global "
            f"+y as motion_axis, -x as blade_axis (M4 fallback)."
        )
        # Match the formula `bld = (-mot_y, mot_x)` exactly for mot=(0,1) → bld=(-1,0).
        # The reviewer P2 fix: the earlier `bld_x=+1` form gave inconsistent side
        # orientation vs candidates whose centroids fall just outside the 1e-9
        # threshold (which compute bld_x=-1 via the formula).
        mot_x, mot_y = 0.0, 1.0
        bld_x, bld_y = -1.0, 0.0
    else:
        mot_x = chord_x / chord_len
        mot_y = chord_y / chord_len
        # blade_axis = 90°-CCW rotation of motion_axis: (-mot_y, mot_x)
        bld_x = -mot_y
        bld_y = mot_x

    # Midpoint between source and target centroids.
    mid_x = 0.5 * (sx + tx)
    mid_y = 0.5 * (sy + ty)

    # Read genome params.
    n_blade_pairs: int = int(round(float(edge.params["n_blade_pairs"])))
    blade_length_mm: float = float(edge.params["blade_length_mm"])
    blade_thickness_mm: float = float(edge.params["blade_thickness_mm"])
    carrier_height_mm: float = float(edge.params["carrier_height_mm"])
    plate_thickness_mm: float = spec.plate_thickness_mm

    # Lower- and upper-pair centres along motion_axis.
    half_ch = 0.5 * carrier_height_mm
    lower_cx = mid_x - half_ch * mot_x
    lower_cy = mid_y - half_ch * mot_y
    upper_cx = mid_x + half_ch * mot_x
    upper_cy = mid_y + half_ch * mot_y

    # Intra-pair stacking: offsets along motion_axis.
    blade_spacing_derived = min(carrier_height_mm * 0.4, blade_length_mm * 0.2)
    offsets = compute_blade_offsets(n_blade_pairs, blade_spacing_derived)

    # Frame anchor lateral distance (along blade_axis).
    src_w = src_region.x1 - src_region.x0
    dst_w = dst_region.x1 - dst_region.x0
    min_w = min(src_w, dst_w)
    frame_anchor_x = max(0.1, min_w * 0.5 - 0.1 * min_w)  # 90% of half the narrower width

    # ---- Domain-containment cap on effective blade length (M4.2, 2026-05-13) ----
    # The blade frame-end ("src") for each side sits at
    #   src = pair_centre + frame_anchor_x * side_sign * blade_axis
    # The blade tgt runs in the direction (-side_sign * blade_axis) for blade_length_mm.
    # For the standard +y motion case: bld = (-1, 0), so left-side src lands at
    #   x = mid_x + frame_anchor_x, and tgt at x = src_x - blade_length_mm.
    # With blade_length_mm=35, mid_x=30, frame_anchor_x=4: tgt_x = -1 (out of [0,60]).
    #
    # Fix: compute the maximum safe blade length for each side from the domain
    # boundaries, then cap effective_blade_length to min(blade_length_mm, max_safe).
    # Both sides receive the same cap (symmetry), so the 1:1 parallelogram ratio is
    # preserved.  The cap is at min_feature_mm inset from the domain edge.
    #
    # For a general blade_axis direction the tgt endpoint is:
    #   tgt = src - L * side_sign * bld  where bld = (bld_x, bld_y)
    # The x-displacement per unit L is  -side_sign * bld_x.
    # For left side (side_sign=-1): dx/dL = bld_x; for right (side_sign=+1): dx/dL = -bld_x.
    # The y-displacement per unit L is analogously -side_sign * bld_y.
    min_feature_mm = spec.fabrication.min_feature_mm if spec.fabrication else 0.3
    domain_w = float(getattr(spec, "domain_width_mm", 1e9))
    domain_h = float(getattr(spec, "domain_height_mm", 1e9))
    margin = max(min_feature_mm, 0.3)

    # Iterate over EVERY emitted blade endpoint (both pair centres × every
    # delta_i offset × both sides) to find the tightest bound. The previous
    # cap only sampled the midpoint (delta_i=0) and claimed conservatism for
    # axis-aligned layouts, but for rotated/angled compound_parallelogram
    # consumers (e.g. M5 bridge_compound_v0 with angled arms), nonzero
    # delta_i shifts blade endpoints in both x and y, so an outer endpoint
    # can overflow the domain even though the midpoint stays inside. Per
    # M4.2 reviewer Finding 1, sweep all delta_i × pair_centre combinations.
    max_safe_per_endpoint: list[float] = []
    for _pair_cx, _pair_cy in ((lower_cx, lower_cy), (upper_cx, upper_cy)):
        for _delta in offsets:
            _ref_x = _pair_cx + _delta * mot_x
            _ref_y = _pair_cy + _delta * mot_y
            for _side_sign in (-1.0, +1.0):
                _fa_x = frame_anchor_x * _side_sign * bld_x
                _fa_y = frame_anchor_x * _side_sign * bld_y
                _src_x = _ref_x + _fa_x
                _src_y = _ref_y + _fa_y

                # tgt = src - L * side_sign * bld → displacement per unit L:
                _dx_dL = -_side_sign * bld_x
                _dy_dL = -_side_sign * bld_y

                if abs(_dx_dL) > 1e-9:
                    if _dx_dL > 0:
                        max_L_x = (domain_w - margin - _src_x) / _dx_dL
                    else:
                        max_L_x = (margin - _src_x) / _dx_dL
                else:
                    max_L_x = float("inf")

                if abs(_dy_dL) > 1e-9:
                    if _dy_dL > 0:
                        max_L_y = (domain_h - margin - _src_y) / _dy_dL
                    else:
                        max_L_y = (margin - _src_y) / _dy_dL
                else:
                    max_L_y = float("inf")

                max_safe_per_endpoint.append(max(0.1, min(max_L_x, max_L_y)))

    effective_blade_length_mm = min(blade_length_mm, min(max_safe_per_endpoint))
    if effective_blade_length_mm < blade_length_mm:
        # Machine-parseable kv format so downstream archive/audit consumers can
        # grep `compiler_override.compound_parallelogram.<edge>.effective_blade_length_mm`
        # to detect the cap-fired case and distinguish requested vs realized blade
        # length (M4.2 reviewer Finding 4 — until this is persisted as candidate
        # truth, downstream rankings might compare requested L values while the
        # solver actually used the capped value; the warning is the canonical
        # source of the override).
        ctx.warn(
            f"compound_parallelogram edge {edge.name!r}: blade_length_mm={blade_length_mm:.2f} "
            f"would place blade endpoint outside domain [{domain_w}×{domain_h}]; "
            f"capped to effective_blade_length_mm={effective_blade_length_mm:.2f} "
            f"(margin={margin:.2f} mm). Kinematic ratio is preserved (both sides capped equally). "
            f"compiler_override.compound_parallelogram.{edge.name}.effective_blade_length_mm="
            f"{effective_blade_length_mm:.4f} "
            f"compiler_override.compound_parallelogram.{edge.name}.requested_blade_length_mm="
            f"{blade_length_mm:.4f}"
        )

    # Per-blade section properties (single blade, n_eff=1).
    A_blade, I_blade = _section_props(1.0, blade_thickness_mm, plate_thickness_mm)
    E = material_E_mpa(spec)

    # Rigid-stub stiffness (M1.5 convention: 1000× blade section).
    STUB_STIFFNESS_RATIO = 1000.0
    A_stub = A_blade * STUB_STIFFNESS_RATIO
    I_stub = I_blade * STUB_STIFFNESS_RATIO

    # Emit shared carrier anchor nodes (one at lower-pair centre, one at upper-pair centre).
    # Both carry role="carrier" so they are kinematically identified as the rigid carrier body.
    carrier_lower_name = f"{edge.name}__carrier_lower"
    carrier_upper_name = f"{edge.name}__carrier_upper"
    ctx.add_node(NonlinearNode(
        name=carrier_lower_name, x_mm=lower_cx, y_mm=lower_cy, role="carrier", fixed=False,
    ))
    ctx.add_node(NonlinearNode(
        name=carrier_upper_name, x_mm=upper_cx, y_mm=upper_cy, role="carrier", fixed=False,
    ))

    # Rigid spine connecting the two carrier anchor nodes (forms the carrier rigid body).
    # Without this, carrier_upper is disconnected from mount during connectivity validation.
    carrier_spine_len = max(0.01, math.hypot(upper_cx - lower_cx, upper_cy - lower_cy))
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__carrier_spine",
        node_a=carrier_lower_name,
        node_b=carrier_upper_name,
        E_mpa=E,
        area_mm2=A_stub,
        inertia_mm4=I_stub,
        length_mm=carrier_spine_len,
        family="rigid_stub",
        blade_count=1,
    ))

    # Sides: left uses (-blade_axis), right uses (+blade_axis).
    # NOTE on spatial vs logical naming (reviewer P2): "left"/"right" labels are in
    # blade_axis coordinates, NOT physical x-coordinates. For the standard +y motion
    # fixture, blade_axis = -x, so side_sign=-1 ("left") anchors at +x (physical
    # right) and side_sign=+1 ("right") anchors at -x (physical left). This is
    # internally consistent but counterintuitive when reading geometry plots —
    # filter blade names by the side_name suffix, not by node x-coordinate.
    sides = [
        ("left",  -1.0),   # frame end is at -blade_axis side; blade extends in +blade_axis
        ("right", +1.0),   # frame end is at +blade_axis side; blade extends in -blade_axis
    ]

    for side_name, side_sign in sides:
        # side_sign: +1 for right side (frame anchor at +blade_axis), -1 for left.
        for i, delta_i in enumerate(offsets):
            # ----------------------------------------------------------------
            # Lower stage blade i on this side
            # ----------------------------------------------------------------
            # Input-end (frame side): at lower_pair_centre + delta_i*motion_axis
            #   + frame_anchor_x*(side_sign)*blade_axis  (but negated for left side)
            # The frame anchor is at |frame_anchor_x| along (+side_sign*blade_axis)
            # from the pair centre.  Blade extends in (-side_sign*blade_axis) direction
            # so the carrier-end is "inward" toward the centre.
            fa_x = frame_anchor_x * side_sign * bld_x
            fa_y = frame_anchor_x * side_sign * bld_y

            # Lower frame-end node (input side).
            lsrc_x = lower_cx + delta_i * mot_x + fa_x
            lsrc_y = lower_cy + delta_i * mot_y + fa_y
            # Lower carrier-end node: frame-end + effective_blade_length_mm * (-side_sign * blade_axis)
            # (blade chord runs from frame-end toward the carrier — inward).
            # effective_blade_length_mm is blade_length_mm capped for domain containment.
            ltgt_x = lsrc_x - effective_blade_length_mm * side_sign * bld_x
            ltgt_y = lsrc_y - effective_blade_length_mm * side_sign * bld_y

            lower_src_name = f"{edge.name}__lower_{side_name}_blade_{i:02d}__src"
            lower_tgt_name = f"{edge.name}__lower_{side_name}_blade_{i:02d}__tgt"

            ctx.add_node(NonlinearNode(
                name=lower_src_name, x_mm=lsrc_x, y_mm=lsrc_y,
                role="blade_endpoint", fixed=False,
            ))
            ctx.add_node(NonlinearNode(
                name=lower_tgt_name, x_mm=ltgt_x, y_mm=ltgt_y,
                role="blade_endpoint", fixed=False,
            ))

            # Lower blade element.
            lower_blade_name = f"{edge.name}__lower_{side_name}_blade_{i:02d}"
            ctx.elements.append(CorotationalBeamElement(
                name=lower_blade_name,
                node_a=lower_src_name,
                node_b=lower_tgt_name,
                E_mpa=E,
                area_mm2=A_blade,
                inertia_mm4=I_blade,
                length_mm=effective_blade_length_mm,
                family="compound_parallelogram",
                blade_count=1,
            ))

            # Lower-stage rigid stubs.
            lower_src_stub_len = max(0.01, math.hypot(lsrc_x - sx, lsrc_y - sy))
            lower_tgt_stub_len = max(0.01, math.hypot(ltgt_x - lower_cx, ltgt_y - lower_cy))

            ctx.elements.append(CorotationalBeamElement(
                name=f"{lower_blade_name}__src_stub",
                node_a=src_name,
                node_b=lower_src_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=lower_src_stub_len,
                family="rigid_stub",
                blade_count=1,
            ))
            ctx.elements.append(CorotationalBeamElement(
                name=f"{lower_blade_name}__tgt_stub",
                node_a=carrier_lower_name,
                node_b=lower_tgt_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=lower_tgt_stub_len,
                family="rigid_stub",
                blade_count=1,
            ))

            # ----------------------------------------------------------------
            # Upper stage blade i on this side
            # ----------------------------------------------------------------
            # Carrier-end (carrier side): at upper_pair_centre + delta_i*motion_axis
            #   + frame_anchor_x*(side_sign)*blade_axis
            usrc_x = upper_cx + delta_i * mot_x + fa_x
            usrc_y = upper_cy + delta_i * mot_y + fa_y
            # Output-end: carrier-end + effective_blade_length_mm * (-side_sign * blade_axis)
            utgt_x = usrc_x - effective_blade_length_mm * side_sign * bld_x
            utgt_y = usrc_y - effective_blade_length_mm * side_sign * bld_y

            upper_src_name = f"{edge.name}__upper_{side_name}_blade_{i:02d}__src"
            upper_tgt_name = f"{edge.name}__upper_{side_name}_blade_{i:02d}__tgt"

            ctx.add_node(NonlinearNode(
                name=upper_src_name, x_mm=usrc_x, y_mm=usrc_y,
                role="blade_endpoint", fixed=False,
            ))
            ctx.add_node(NonlinearNode(
                name=upper_tgt_name, x_mm=utgt_x, y_mm=utgt_y,
                role="blade_endpoint", fixed=False,
            ))

            # Upper blade element.
            upper_blade_name = f"{edge.name}__upper_{side_name}_blade_{i:02d}"
            ctx.elements.append(CorotationalBeamElement(
                name=upper_blade_name,
                node_a=upper_src_name,
                node_b=upper_tgt_name,
                E_mpa=E,
                area_mm2=A_blade,
                inertia_mm4=I_blade,
                length_mm=effective_blade_length_mm,
                family="compound_parallelogram",
                blade_count=1,
            ))

            # Upper-stage rigid stubs.
            upper_src_stub_len = max(0.01, math.hypot(usrc_x - upper_cx, usrc_y - upper_cy))
            upper_tgt_stub_len = max(0.01, math.hypot(utgt_x - tx, utgt_y - ty))

            ctx.elements.append(CorotationalBeamElement(
                name=f"{upper_blade_name}__src_stub",
                node_a=carrier_upper_name,
                node_b=upper_src_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=upper_src_stub_len,
                family="rigid_stub",
                blade_count=1,
            ))
            ctx.elements.append(CorotationalBeamElement(
                name=f"{upper_blade_name}__tgt_stub",
                node_a=dst_name,
                node_b=upper_tgt_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=upper_tgt_stub_len,
                family="rigid_stub",
                blade_count=1,
            ))


def _compile_lever(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Two elements meeting at a pivot node + a moment-spring annotation.

    Mapping choice: 2 elements at a pivot (vs 1 element with offset fulcrum).
    Justification: a real pivot node lets the H3 co-rotational solver carry
    the pivot rotation directly via the ``theta`` DOF, constrained by a
    moment spring K_theta = E * I_pivot / L_pivot. The single-element offset
    form would smear pivot rotation into a less-physical lumped-stiffness
    correction. Two elements is also closer to how the existing Gen 3 lever
    void emission lays out the geometry in ``compiler._emit_lever_voids``.

    Phase H H2 grammar fix (post-2026-05-07 reviewer packet):

    - The pivot node is placed at the proportional location implied by
      ``input_arm_mm`` and ``output_arm_mm`` along the source -> target
      centroid line, NOT at the geometric midpoint. This makes the
      compiler's geometry honest: distance(input, pivot) ≈ input_arm_mm
      and distance(pivot, carrier) ≈ output_arm_mm.
    - The pivot's translational DOFs (ux, uy) are grounded via the
      ``NonlinearModel.pivot_grounded_dofs`` field (P1 #2 schema bump,
      previously a module-level side channel). A true mechanical lever
      pivots about a fixed fulcrum; without translational grounding the
      H2 frame solver collapses the lever into a free-floating two-arm
      chain whose displacement field is dominated by axial stiffness, not
      rotational kinematics. The mount-stub geometry already emitted by
      ``compiler._emit_lever_voids`` represents this grounding in the
      density-FEA mesh; this side channel is the matching beam-graph
      contract.
    - ``LeverGeometryMismatch`` is raised when the body region centroids
      cannot reach the parameter arm sum within tolerance.
    - ``LeverDegenerateError`` is raised when the perpendicular moment
      arm (perpendicular to the dominant load axis) is below the spec's
      ``fabrication.min_feature_mm`` floor — i.e., a colinear lever with
      zero kinematic torque arm.
    - The lever's geometric ratio (output_arm / input_arm), perpendicular
      moment arms, and pivot location are recorded in
      ``ctx.lever_metadata`` and propagated onto ``compiled.metadata`` by
      :func:`compile_nonlinear_model`.
    """
    spec = ctx.spec
    src_name = _ensure_body_node(ctx, edge.source)
    dst_name = _ensure_body_node(ctx, edge.target)
    src = ctx.regions_by_body[edge.source]
    dst = ctx.regions_by_body[edge.target]

    sx, sy = _region_centroid(src)
    dx, dy = _region_centroid(dst)

    input_arm = float(edge.params["input_arm_mm"])
    output_arm = float(edge.params["output_arm_mm"])
    arm_total = input_arm + output_arm
    if arm_total <= 0.0:
        raise LeverGeometryMismatch(
            f"lever edge {edge.name!r}: input_arm_mm + output_arm_mm = {arm_total} "
            f"is non-positive"
        )

    # ---- Geometry consistency check ---------------------------------------
    # The H2 frame solver computes element stiffness from geometric distances
    # between node positions, so the parameter sum must match the centroid
    # distance within tolerance. Treat ``length_mm`` as a diagnostic field;
    # the geometry IS the truth.
    geom_distance = math.hypot(dx - sx, dy - sy)
    tolerance_mm = max(0.1, 0.01 * arm_total)  # 0.1 mm absolute or 1% relative
    if abs(geom_distance - arm_total) > tolerance_mm:
        raise LeverGeometryMismatch(
            f"lever edge {edge.name!r}: geometric distance "
            f"{geom_distance:.3f} mm between source centroid ({sx:.2f},{sy:.2f}) "
            f"and target centroid ({dx:.2f},{dy:.2f}) does not match "
            f"input_arm_mm + output_arm_mm = {arm_total:.3f} mm "
            f"within tolerance {tolerance_mm:.3f} mm. "
            f"Adjust the body region_hints (lever grammar fix layout) or "
            f"the lever schema parameters so they agree."
        )

    # ---- Pivot at proportional location -----------------------------------
    # Place the pivot at fraction ``input_arm / arm_total`` along the source
    # -> target line. This guarantees |source - pivot| ≈ input_arm_mm and
    # |pivot - target| ≈ output_arm_mm in geometric (mm) units, which is
    # what the H2 solver actually consumes for stiffness assembly.
    t_frac = input_arm / arm_total
    px = sx + t_frac * (dx - sx)
    py = sy + t_frac * (dy - sy)
    pivot_name = f"{edge.name}__pivot"
    ctx.add_node(NonlinearNode(
        name=pivot_name, x_mm=px, y_mm=py, role="pivot", fixed=False
    ))

    # ---- Perpendicular moment arms ----------------------------------------
    # The dominant load axis is inferred from spec.load_cases[0] direction
    # ("y" or "x"). The moment arm is the perpendicular component of the
    # vector from the load-bearing port to the pivot.
    load_axis = _dominant_load_axis(spec)
    moment_arm_input_mm = _perpendicular_arm(sx, sy, px, py, load_axis)
    moment_arm_output_mm = _perpendicular_arm(px, py, dx, dy, load_axis)

    # ---- Degeneracy check --------------------------------------------------
    # Reject when EITHER moment arm collapses below the fab floor (P2 #3 fix
    # from the 2026-05-07 latest reviewer packet). A zero input arm cannot
    # torque the pivot; a zero output arm cannot deliver levered output
    # motion. Either pathology breaks the intended kinematic transform, so
    # the OR semantics replace the prior AND.
    min_feature_mm = float(spec.fabrication.min_feature_mm)
    if abs(moment_arm_input_mm) < min_feature_mm:
        raise LeverDegenerateError(
            f"lever edge {edge.name!r}: perpendicular input moment arm "
            f"{abs(moment_arm_input_mm):.4f} mm < min_feature_mm "
            f"{min_feature_mm:.3f} mm. The lever input port is colinear with "
            f"the pivot along the load axis '{load_axis}' and cannot torque "
            f"the pivot. Adjust body region_hints or lever parameters so the "
            f"input is non-colinear with the load axis."
        )
    if abs(moment_arm_output_mm) < min_feature_mm:
        raise LeverDegenerateError(
            f"lever edge {edge.name!r}: perpendicular output moment arm "
            f"{abs(moment_arm_output_mm):.4f} mm < min_feature_mm "
            f"{min_feature_mm:.3f} mm. The lever output port is colinear with "
            f"the pivot along the load axis '{load_axis}' and cannot deliver "
            f"levered output motion. Adjust body region_hints or lever "
            f"parameters so the output is non-colinear with the load axis."
        )

    # ---- Section properties -----------------------------------------------
    t_arm = float(edge.params["lever_thickness_mm"])
    t_pivot = float(edge.params["pivot_thickness_mm"])
    h = spec.plate_thickness_mm

    density_mult = ctx.density_factor(edge)
    n_eff_arm = 1.0 * density_mult  # single arm strip
    A_arm, I_arm = _section_props(n_eff_arm, t_arm, h)

    E = material_E_mpa(spec)
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__input_arm",
        node_a=src_name, node_b=pivot_name,
        E_mpa=E, area_mm2=A_arm, inertia_mm4=I_arm,
        length_mm=input_arm,
        family="lever",
        blade_count=1,
    ))
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__output_arm",
        node_a=pivot_name, node_b=dst_name,
        E_mpa=E, area_mm2=A_arm, inertia_mm4=I_arm,
        length_mm=output_arm,
        family="lever",
        blade_count=1,
    ))

    # ---- Pivot moment spring + translational grounding --------------------
    # Pivot moment spring: K_theta = E * I_pivot / L_pivot.
    # Documented fallback: L_pivot = lever_thickness_mm (no pivot_length_mm in schema).
    n_eff_pivot = 1.0 * density_mult
    _, I_pivot = _section_props(n_eff_pivot, t_pivot, h)
    L_pivot = t_arm  # documented fallback (lever thickness ~ pivot through-arm length)
    K_theta = E * I_pivot / max(L_pivot, 1e-9)
    ctx.pivot_moment_springs.append(PivotMomentSpring(
        node_id=pivot_name,
        K_theta=K_theta,
        pivot_length_mm=L_pivot,
        pivot_thickness_mm=t_pivot,
        pivot_length_source=PIVOT_LENGTH_FALLBACK_RULE,
    ))
    ctx.warn(PIVOT_LENGTH_FALLBACK_RULE)
    # Ground both translational DOFs (ux=0, uy=1). theta=2 stays free and is
    # constrained by the moment spring.
    grounded_node_names = {g.node_id for g in ctx.pivot_grounded_dofs}
    if pivot_name not in grounded_node_names:
        for dof_index in (0, 1):
            ctx.pivot_grounded_dofs.append(PivotGroundedDof(
                node_id=pivot_name,
                dof_index=dof_index,
                reason="lever pivot translation grounded; only theta is free",
            ))

    # ---- Lever provenance (compiled.metadata) -----------------------------
    geometric_ratio = output_arm / input_arm if input_arm > 0 else float("nan")
    ctx.lever_metadata.append({
        "edge": edge.name,
        "lever_input_moment_arm_mm": float(moment_arm_input_mm),
        "lever_output_moment_arm_mm": float(moment_arm_output_mm),
        "lever_geometric_ratio": float(geometric_ratio),
        "pivot_node": pivot_name,
        "pivot_x_mm": float(px),
        "pivot_y_mm": float(py),
        "load_axis": load_axis,
    })


def _dominant_load_axis(spec: FlexureProblemSpec) -> str:
    """Return the dominant load DOF ('y' or 'x') for the spec.

    Inspects ``spec.load_cases[0]`` for the largest-magnitude force component;
    falls back to 'y' (the WLI v0 default) when no load case is present.
    """
    if not spec.load_cases or not spec.load_cases[0].forces:
        return "y"
    by_dof: dict[str, float] = {"x": 0.0, "y": 0.0}
    for _port, dof, force_n in spec.load_cases[0].forces:
        by_dof[dof] = by_dof.get(dof, 0.0) + abs(force_n)
    return "x" if by_dof["x"] > by_dof["y"] else "y"


def _perpendicular_arm(
    x_a: float, y_a: float, x_b: float, y_b: float, load_axis: str
) -> float:
    """Return the perpendicular distance from the line connecting (a, b) to
    the dominant load axis.

    The moment-arm convention: a +y load applied at point ``a`` produces a
    moment about point ``b`` proportional to the perpendicular x-distance
    ``|x_a - x_b|``. For an x-axis load the perpendicular distance is the y
    component instead.
    """
    if load_axis == "y":
        return abs(x_a - x_b)
    return abs(y_a - y_b)


# M1 P2 → M4 prerequisite (2026-05-13): the canonical implementation of
# ``compute_blade_offsets`` lives in ``flexure_designer_gen3.blade_layout``.
# Re-exported under the legacy underscore-prefixed name so existing tests
# that imported ``_compute_blade_offsets`` as a reference oracle keep
# working.
_compute_blade_offsets = compute_blade_offsets


def _compile_parallel_blade(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Dedicated multi-element compiler for parallel_blade (Q45).

    **Default behavior (physical_blade_spacing=False, the default):**
    Emits N = 2 × n_blade_pairs individual beam elements named
    ``{edge.name}__blade_{i:02d}`` (i in 0..N-1) between the same source
    and target body nodes.  Each blade carries its own per-blade section:

        A     = blade_thickness_mm × plate_thickness_mm
        I_z   = plate_thickness_mm × blade_thickness_mm**3 / 12   (in-plane)
        L     = blade_length_mm
        E     = material_E_mpa(spec)

    All N blades connect the *same* two nodes (kinematically equivalent to
    one parallel-stiffness beam), so the topology is unchanged.  Each blade
    is now a separate stress-tracking element, distributing stress over N
    blades instead of concentrating it on one ``__fallback`` element.

    Spatial separation (blade_spacing_mm) does not affect single-DOF
    kinematics in the load direction; it is not modelled here.

    **Physical blade spacing (physical_blade_spacing=True, opt-in):**
    Each blade is emitted with its own pair of endpoint nodes, offset
    perpendicular to the source→target chord direction by
    ``offset_perp_i = ((2*i − (N−1)) / (N−1)) × blade_spacing_mm / 2``
    (full-span convention, symmetric around the chord midline).

    Offset node naming: ``{edge_name}__blade_{i}__src`` /
    ``{edge_name}__blade_{i}__tgt``.

    Each offset node is connected back to its parent body node via a high-
    stiffness stub beam (``A_stub = STUB_STIFFNESS_RATIO × A_blade``,
    ``I_stub = STUB_STIFFNESS_RATIO × I_blade``, length = ``|offset|``
    clamped to ≥ 0.01 mm).  ``STUB_STIFFNESS_RATIO = 1000.0`` is set in
    the body below.  The stub is stiff relative to the compliant blade
    but short enough that it introduces negligible additional compliance.
    M1.5 (2026-05-12) retired the original fixed ``A = I = 1e6`` choice:
    that produced a blade/stub axial-stiffness ratio of ~1e6, which broke
    CR Newton convergence at production loads (see
    ``docs/experiments/2026-05-12-gen3-m1.5-stub-stiffness-cr-convergence.md``).
    The 1000× ratio keeps the conditioning O(1e8) and converges cleanly
    at the WLI v0 / parallel_guide production load envelope.

    Degenerate chord (source and target bodies have coincident centroids):
    the chord direction is undefined.  Fallback: use the global +x axis as
    the chord direction, making the perpendicular direction +y.  This is
    documented here rather than raising because degenerate candidates occur
    in the wild during NSGA-II search and a fallback is preferable to a
    compile-time crash.  When the fallback fires a warning is added to
    ``ctx.warnings``.

    **Stiffness correction vs the v0 fallback:**
    The old fallback used ``n_eff = n_blade_pairs × density_factor`` and
    produced a single element with area = n_eff × t × h.  The dedicated
    compiler emits N = 2 × n_blade_pairs individual blades each with area
    t × h, giving total area = 2 × n_blade_pairs × t × h.  This is a 2×
    increase vs the fallback because the schema field is ``n_blade_pairs``
    (pairs of blades), meaning N physical blades = 2 × n_blade_pairs.  The
    fallback undercounted by half; the dedicated compiler is physically
    correct.  Existing canonical seed kinematics will shift accordingly.

    **Density calibration (v0 deferred):**
    density_factor is NOT applied in v0 — the compiler uses the raw
    parametric n_blade_pairs.  Density-calibrated thinning of parallel-
    blade blades is deferred to a follow-on task.  Document here so future
    readers know where to add it.
    """
    spec = ctx.spec
    src_name = _ensure_body_node(ctx, edge.source)
    dst_name = _ensure_body_node(ctx, edge.target)

    n_pairs = int(round(float(edge.params["n_blade_pairs"])))
    n_blades = 2 * n_pairs  # physical blades: 2 per pair
    t = float(edge.params["blade_thickness_mm"])
    h = spec.plate_thickness_mm
    L = float(edge.params["blade_length_mm"])
    # Per-blade section (single blade, n_eff=1).
    A_blade, I_blade = _section_props(1.0, t, h)
    E = material_E_mpa(spec)

    if not spec.physical_blade_spacing:
        # --- Default path: all blades share the same two body-centroid nodes ---
        for i in range(n_blades):
            ctx.elements.append(CorotationalBeamElement(
                name=f"{edge.name}__blade_{i:02d}",
                node_a=src_name,
                node_b=dst_name,
                E_mpa=E,
                area_mm2=A_blade,
                inertia_mm4=I_blade,
                length_mm=L,
                family=edge.family,
                blade_count=1,
            ))
    else:
        # --- Physical blade spacing path (M1, Tier 3 Milestone 1) ---
        # Each blade gets its own pair of offset endpoint nodes.
        spacing_mm = float(edge.params.get("blade_spacing_mm", 0.0))
        offsets = compute_blade_offsets(n_blades, spacing_mm)

        # Compute chord direction and perpendicular unit vector.
        src_region = ctx.regions_by_body[edge.source]
        dst_region = ctx.regions_by_body[edge.target]
        sx, sy = _region_centroid(src_region)
        dx, dy = _region_centroid(dst_region)
        chord_x = dx - sx
        chord_y = dy - sy
        chord_len = math.hypot(chord_x, chord_y)

        if chord_len < 1e-9:
            # Degenerate: coincident centroids — fallback to +x chord (+y perp).
            ctx.warn(
                f"parallel_blade edge {edge.name!r}: source and target body "
                f"centroids are coincident (chord_len < 1e-9); using global "
                f"+x as chord direction, +y as perpendicular (M1 fallback)."
            )
            perp_x, perp_y = 0.0, 1.0
        else:
            # Perpendicular to chord: rotate chord 90° CCW → (−dy, dx) / |chord|
            perp_x = -chord_y / chord_len
            perp_y = chord_x / chord_len

        # Stub beam stiffness: proportional to blade section (M1.5, 2026-05-12).
        # The original fixed A=I=1e6 produced a blade/stub axial-stiffness
        # ratio of ~8 million, causing CR Newton line-search exhaustion at
        # every load (Regime A in the M1.5 convergence experiment). Retuned
        # to 1000× blade section: ratio ~20 000 at spacing=4 mm, kinematic
        # error ≤ 0.1%, CR converges at all production loads for spacings ≥ 4 mm.
        # See docs/experiments/2026-05-12-gen3-m1.5-stub-stiffness-cr-convergence.md.
        STUB_STIFFNESS_RATIO = 1000.0  # stub ~1000× stiffer than blade
        A_stub = A_blade * STUB_STIFFNESS_RATIO
        I_stub = I_blade * STUB_STIFFNESS_RATIO

        for i, offset in enumerate(offsets):
            # Offset node positions
            src_ox = sx + offset * perp_x
            src_oy = sy + offset * perp_y
            dst_ox = dx + offset * perp_x
            dst_oy = dy + offset * perp_y

            src_off_name = f"{edge.name}__blade_{i}__src"
            dst_off_name = f"{edge.name}__blade_{i}__tgt"

            ctx.add_node(NonlinearNode(
                name=src_off_name, x_mm=src_ox, y_mm=src_oy,
                role="blade_offset", fixed=False,
            ))
            ctx.add_node(NonlinearNode(
                name=dst_off_name, x_mm=dst_ox, y_mm=dst_oy,
                role="blade_offset", fixed=False,
            ))

            # Stub beams connecting offset nodes back to their body nodes.
            # Length = |offset| clamped to ≥ 0.01 mm to avoid zero-length elements.
            stub_len = max(0.01, abs(offset))

            ctx.elements.append(CorotationalBeamElement(
                name=f"{edge.name}__blade_{i}__src_stub",
                node_a=src_name,
                node_b=src_off_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=stub_len,
                family="rigid_stub",
                blade_count=1,
            ))
            ctx.elements.append(CorotationalBeamElement(
                name=f"{edge.name}__blade_{i}__tgt_stub",
                node_a=dst_name,
                node_b=dst_off_name,
                E_mpa=E,
                area_mm2=A_stub,
                inertia_mm4=I_stub,
                length_mm=stub_len,
                family="rigid_stub",
                blade_count=1,
            ))

            # The blade itself: between the offset src and tgt nodes.
            ctx.elements.append(CorotationalBeamElement(
                name=f"{edge.name}__blade_{i:02d}",
                node_a=src_off_name,
                node_b=dst_off_name,
                E_mpa=E,
                area_mm2=A_blade,
                inertia_mm4=I_blade,
                length_mm=L,
                family=edge.family,
                blade_count=1,
            ))

    # Emit a notice if density calibration is active; parallel_blade elements
    # are parametric (v0 scope) and not scaled by density_factor.
    if ctx.mode == CompileMode.DENSITY_CALIBRATED:
        ctx.warn(
            f"parallel_blade density calibration deferred (Q45 v1 scope): "
            f"`{edge.name}__blade_*` elements remain parametric in DENSITY_CALIBRATED mode. "
            f"See `docs/experiments/2026-05-09-gen3-v1-day49-q45-parallel-blade-compiler.md`."
        )


def _compile_rigid_link(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Emit a polyline of rigid_stub elements along source → waypoints → target.

    Q-CP-1 Option B (2026-05-14): each polyline segment becomes one
    CorotationalBeamElement with family="rigid_stub" and section properties
    scaled by STUB_STIFFNESS_RATIO=1000 from the edge's cross-section.
    Waypoint nodes are local to this edge (named "{edge.name}__wp{i}")
    with role="grounded_reaction" and fixed=False — held rigidly by the
    stub stiffness chain back to the mount-role source body.

    Mode-agnostic: same emission under PARAMETRIC and DENSITY_CALIBRATED.
    """
    # Ensure both endpoint body nodes exist.
    src_name = _ensure_body_node(ctx, edge.source)
    tgt_name = _ensure_body_node(ctx, edge.target)
    src_region = ctx.regions_by_body[edge.source]
    tgt_region = ctx.regions_by_body[edge.target]
    src_x, src_y = _region_centroid(src_region)
    tgt_x, tgt_y = _region_centroid(tgt_region)

    points: list[tuple[float, float]] = [
        (src_x, src_y),
        *((float(x), float(y)) for x, y in edge.waypoints),
        (tgt_x, tgt_y),
    ]

    w = float(edge.params["cross_section_width_mm"])
    h_section = float(edge.params["cross_section_height_mm"])
    STUB_STIFFNESS_RATIO = 1000.0
    A_ref = w * h_section
    I_ref = w * (h_section ** 3) / 12.0
    A_stub = A_ref * STUB_STIFFNESS_RATIO
    I_stub = I_ref * STUB_STIFFNESS_RATIO
    E = material_E_mpa(ctx.spec)

    n_segments = len(points) - 1  # always >= 1
    for i in range(n_segments):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        node_a = src_name if i == 0 else f"{edge.name}__wp{i - 1}"
        node_b = tgt_name if i == n_segments - 1 else f"{edge.name}__wp{i}"
        # Add waypoint nodes lazily — only when they're the *target* end
        # of a segment, so each waypoint node is created exactly once.
        if i < n_segments - 1:
            ctx.add_node(NonlinearNode(
                name=node_b, x_mm=x1, y_mm=y1,
                role="grounded_reaction", fixed=False,
            ))
        seg_len = math.hypot(x1 - x0, y1 - y0)
        ctx.elements.append(CorotationalBeamElement(
            name=f"{edge.name}__seg{i}",
            node_a=node_a,
            node_b=node_b,
            E_mpa=E,
            area_mm2=A_stub,
            inertia_mm4=I_stub,
            length_mm=seg_len,
            family="rigid_stub",
            blade_count=1,
        ))


def _compile_fallback(ctx: _CompileContext, edge: FlexureEdge) -> None:
    """Single conservative-default frame element for unsupported families.

    Picks ``blade_thickness_mm`` / ``leg_thickness_mm`` / ``v_arm_thickness_mm``
    as the in-plane flexure width, depending on which is present, and a
    matching length parameter. Logs a fallback warning naming the family.
    """
    spec = ctx.spec
    src_name = _ensure_body_node(ctx, edge.source)
    dst_name = _ensure_body_node(ctx, edge.target)

    p = edge.params
    t = float(
        p.get("blade_thickness_mm")
        or p.get("leg_thickness_mm")
        or p.get("v_arm_thickness_mm")
        or p.get("pivot_thickness_mm")
        or 1.0
    )
    L = float(
        p.get("blade_length_mm")
        or p.get("leg_length_mm")
        or p.get("v_arm_length_mm")
        or p.get("input_arm_mm")
        or 30.0
    )
    n_pairs_val = (
        p.get("n_blade_pairs")
        or p.get("n_arm_pairs")
        or 1.0
    )
    n_pairs = float(n_pairs_val)
    h = spec.plate_thickness_mm
    n_eff = n_pairs * ctx.density_factor(edge)
    A, I_z = _section_props(n_eff, t, h)

    E = material_E_mpa(spec)
    ctx.elements.append(CorotationalBeamElement(
        name=f"{edge.name}__fallback",
        node_a=src_name, node_b=dst_name,
        E_mpa=E, area_mm2=A, inertia_mm4=I_z,
        length_mm=L,
        family=edge.family,
        blade_count=max(1, int(round(n_pairs))),
    ))
    ctx.warn(
        f"family {edge.family!r} uses fallback mapping; not yet validated "
        f"(single equivalent frame element)"
    )


_FAMILY_DISPATCH = {
    "compound_parallelogram": _compile_compound_parallelogram,
    "lever": _compile_lever,
    "parallel_blade": _compile_parallel_blade,
    "folded_beam": _compile_fallback,
    "bridge": _compile_fallback,
    "double_compound": _compile_fallback,
    "rigid_link": _compile_rigid_link,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


# P1 #2 schema bump (2026-05-07 reviewer packet): lever fulcrum physics
# now lives on ``NonlinearModel`` itself, not on side-channel
# ``id(model) → list[dict]`` maps. The accessors below remain as the
# canonical interface so existing callers (H2 solver tests, search,
# downstream H3) need no plumbing changes — they just read from the
# dataclass field via the accessor wrappers.


def get_pivot_moment_springs(model: NonlinearModel) -> list[dict]:
    """Return the list of pivot moment-spring records attached to ``model``.

    Returns dicts in the solver's expected schema (``node`` +
    ``K_theta_N_mm_per_rad``), built from ``model.pivot_moment_springs``
    (a tuple of :class:`PivotMomentSpring` dataclasses). The dataclass
    fields persist via JSON; this thin wrapper reshapes them back to the
    solver's mapping schema.
    """
    return [
        {
            "node": s.node_id,
            "K_theta_N_mm_per_rad": s.K_theta,
            "pivot_length_mm": s.pivot_length_mm,
            "pivot_thickness_mm": s.pivot_thickness_mm,
            "rule": s.pivot_length_source,
        }
        for s in model.pivot_moment_springs
    ]


def get_pivot_grounded_dofs(model: NonlinearModel) -> list[tuple[str, int]]:
    """Return ``(node_name, dof_index)`` pairs for pivot translational grounding.

    Reads ``model.pivot_grounded_dofs`` (P1 #2 schema bump). Each entry is
    a :class:`PivotGroundedDof` dataclass; the accessor returns the
    ``(node_id, dof_index)`` pair the H2 caller appends to its
    ``fixed_dofs`` list.
    """
    return [(g.node_id, g.dof_index) for g in model.pivot_grounded_dofs]


def assert_connected(model: NonlinearModel) -> None:
    """Raise NonlinearCompilationError if the model fails connectivity.

    Thin wrapper around :func:`nonlinear.validate_connectivity` that turns
    the (False, diagnostic) tuple into a typed exception so callers can use
    ``pytest.raises`` and the orchestrator can populate verdict reasons.
    """
    ok, diag = validate_connectivity(model)
    if not ok:
        raise NonlinearCompilationError(f"disconnected NonlinearModel: {diag}")


def compile_nonlinear_model(
    compiled: CompiledCandidate,
    *,
    mode: CompileMode | str = CompileMode.PARAMETRIC,
    polished_density: np.ndarray | None = None,
) -> NonlinearModel:
    """Compile a CompiledCandidate into a NonlinearModel.

    Parameters
    ----------
    compiled
        Output of :func:`flexure_designer_gen3.compiler.compile_candidate`.
    mode
        :class:`CompileMode` value. ``DENSITY_CALIBRATED`` requires
        ``polished_density`` to be a 2D array on the spec's domain grid.
    polished_density
        Optional 2D ``numpy.ndarray`` of densities in ``[0, 1]``.

    Returns
    -------
    NonlinearModel
        With ``mode`` set to the provided mode. Always carries the
        ``n_blade_pairs`` Option-1 warning, plus any per-family fallback
        warnings and (for DENSITY_CALIBRATED mode) the calibration rule.

    Raises
    ------
    NonlinearCompilationError
        On disconnected graphs or malformed density inputs.
    """
    if isinstance(mode, str):
        mode = CompileMode(mode)

    spec = compiled.spec
    candidate = compiled.candidate
    regions_by_body = _regions_by_body(compiled)

    if mode == CompileMode.DENSITY_CALIBRATED and polished_density is None:
        raise NonlinearCompilationError(
            "DENSITY_CALIBRATED mode requires a polished_density array"
        )

    ctx = _CompileContext(
        spec=spec,
        compiled=compiled,
        regions_by_body=regions_by_body,
        mode=mode,
        polished_density=polished_density,
    )

    # Always declare body nodes for every architecture body, even if no
    # flexure currently touches them; this preserves connectivity intent.
    for body in candidate.bodies:
        if body.name in regions_by_body:
            _ensure_body_node(ctx, body.name)

    # Dispatch per family
    for edge in candidate.flexures:
        handler = _FAMILY_DISPATCH.get(edge.family, _compile_fallback)
        handler(ctx, edge)

    # Standing warnings
    ctx.warn(N_BLADE_PAIRS_WARNING)
    if mode == CompileMode.DENSITY_CALIBRATED:
        ctx.warn(DENSITY_CALIBRATION_RULE)

    # Resolve input/output ports from spec.motion_transforms[0] when present
    # AND the named bodies actually exist as nodes. For primitive candidates
    # (mount + output only), fall back to architecture body roles since the
    # spec's "input" body is absent.
    declared_node_names = {n.name for n in ctx.nodes}

    def _pick_port(preferred: str | None, *, role_priority: tuple[str, ...]) -> str:
        if preferred is not None and preferred in declared_node_names:
            return preferred
        for role in role_priority:
            for body in candidate.bodies:
                if body.role == role and body.name in declared_node_names:
                    return body.name
        # Last resort: any non-mount node, else first node.
        for n in ctx.nodes:
            if n.role != "mount":
                return n.name
        return ctx.nodes[0].name

    if spec.motion_transforms:
        input_port = _pick_port(
            spec.motion_transforms[0].input_port,
            role_priority=("input", "mount"),
        )
        output_port = _pick_port(
            spec.motion_transforms[0].output_port,
            role_priority=("output", "carrier"),
        )
    else:
        input_port = _pick_port(None, role_priority=("input", "mount"))
        output_port = _pick_port(None, role_priority=("output", "carrier"))

    motion_transforms = tuple(
        {
            "input_port": mt.input_port,
            "input_dof": mt.input_dof,
            "output_port": mt.output_port,
            "output_dof": mt.output_dof,
            "ratio_input_to_output": mt.ratio_input_to_output,
            "sign": mt.sign,
            "tolerance_pct": mt.tolerance_pct,
        }
        for mt in spec.motion_transforms
    )
    witness_motion_transforms = tuple(
        {
            "input_port": mt.input_port,
            "input_dof": mt.input_dof,
            "output_port": mt.output_port,
            "output_dof": mt.output_dof,
            "ratio_input_to_output": mt.ratio_input_to_output,
            "sign": mt.sign,
            "tolerance_pct": mt.tolerance_pct,
        }
        for mt in compiled.witness_motion_transforms
    )

    model = NonlinearModel(
        nodes=tuple(ctx.nodes),
        elements=tuple(ctx.elements),
        input_port=input_port,
        output_port=output_port,
        motion_transforms=motion_transforms,
        witness_motion_transforms=witness_motion_transforms,
        mode=mode.value,
        model_warnings=tuple(ctx.warnings),
        pivot_moment_springs=tuple(ctx.pivot_moment_springs),
        pivot_grounded_dofs=tuple(ctx.pivot_grounded_dofs),
    )

    # Connectivity check — if disconnected, raise typed exception.
    assert_connected(model)

    # Propagate lever provenance onto compiled.metadata. The CompiledCandidate
    # is frozen, so we mutate the underlying dict in place — metadata is a
    # plain mapping, not a frozen dataclass attribute.
    if ctx.lever_metadata:
        first = ctx.lever_metadata[0]
        compiled.metadata.setdefault(
            "lever_input_moment_arm_mm", first["lever_input_moment_arm_mm"]
        )
        compiled.metadata.setdefault(
            "lever_output_moment_arm_mm", first["lever_output_moment_arm_mm"]
        )
        compiled.metadata.setdefault(
            "lever_geometric_ratio", first["lever_geometric_ratio"]
        )
        compiled.metadata.setdefault("lever_provenance", list(ctx.lever_metadata))

    return model
