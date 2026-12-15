"""Primitive + composite family factories.

build_primitive_candidate(family, params) -> ArchitectureCandidate with
one FlexureEdge of the given family between mount and output.

build_composite_candidate(family_id, spec=None) -> ArchitectureCandidate with
multiple stages, each its own FlexureEdge between consecutive bodies.

Family-aware witness sign metadata
----------------------------------
Each composite family declares the canonical kinematic sign of every
witness edge the compiler will emit. The mapping is keyed by family_id
and then by FlexureEdge.name (the deterministic edge names produced by
the factories below). The compiler reads this metadata via
:func:`witness_sign_for_edge` so per-stage witness MotionTransforms
record the family-correct sign instead of inheriting the top-level
transform sign (Phase H 2026-05-08 H6 corrected reviewer packet,
Finding 1).

Convention values: ``"same"`` (output moves with input) or ``"opposite"``
(output inverts input direction).

Per-family table (rationale in the comment block above the dict):

* ``compound_only`` — single edge between input and output; no witnesses
  emitted, so the entry is an empty dict.
* ``lever_then_compound`` — lever stage inverts (input → carrier
  ``opposite``); the compound stage in this composition also inverts
  (``opposite``), so the two flips compose to top-level ``same``. The
  compound-flips observation is the empirical Day 33 H6 fingerprint:
  carrier moves -y from the lever, output moves +y, giving signed
  ratio carrier/output ≈ -0.5.
* ``stacked_compound`` — two compound parallelogram stages; each is
  intrinsically translational (same direction).
* ``compound_then_lever`` — compound stage same, lever stage opposite,
  net top-level opposite (single net inversion).
* ``lever_then_lever`` — both lever stages opposite, plus a rigid
  parallel-blade coupler (same), giving top-level same overall.
"""
from __future__ import annotations

import math
from typing import Mapping

from flexure_designer_gen3.architecture import (
    COMPOSITE_FAMILIES,
    PRIMITIVE_FAMILIES,
    ArchitectureCandidate,
    FlexureEdge,
    RigidBodyNode,
    compatible_primitives,
    validate_candidate,
)
from flexure_designer_gen3.schemas import sample_default_params, validate_params
from flexure_designer_gen3.spec import FlexureProblemSpec, Region


# Per-family / per-edge expected witness sign. Source-of-truth for
# :func:`flexure_designer_gen3.compiler._emit_witness_transforms`.
# Values are MotionTransform.sign labels: ``"same"`` or ``"opposite"``.
COMPOSITE_WITNESS_SIGNS: dict[str, dict[str, str]] = {
    "compound_only": {},
    "lever_then_compound": {
        "stage_a_lever": "opposite",
        "stage_b_compound_parallelogram": "opposite",
    },
    "stacked_compound": {
        "stage_a_compound_parallelogram": "same",
        "stage_b_compound_parallelogram": "same",
    },
    "compound_then_lever": {
        "stage_a_compound_parallelogram": "same",
        "stage_b_lever": "opposite",
    },
    "lever_then_lever": {
        "stage_a_lever": "opposite",
        "stage_b_lever": "opposite",
        "stage_b_coupler": "same",
    },
    # Day 81 Q49 (b): single-stage 4-bar parallelogram for 1:1 collinear
    # translation. Input → output is direct (rigid actuator stem); the
    # parallelogram blades are between intermediate frame and stage bodies
    # and are rigid couplers (not part of the input → output kinematic chain).
    # No witnesses emitted — same convention as compound_only.
    "parallel_guide": {},
    # Day 90 first-experiment scaffold: V-arm bridge amplifier. Research-
    # tier; no per-stage witnesses emitted in v0 (mirrors the
    # parallel_guide convention so multi-stage compiler logic stays
    # unrelied-on for first-experiment scope).
    "bridge_amplifier": {},
    # Day 93 first-experiment scaffold: Scott-Russell single-arm linkage.
    # Asymmetric; no per-stage witnesses emitted in v0 — same convention
    # as bridge_amplifier / parallel_guide.
    "scott_russell": {},
    # Day 97+ first-class compiler (Task 3 Day 97 landed commit 64bf8c7).
    # compound_parallelogram is a single-stage carrier flexure; no per-stage
    # witnesses emitted in v0 (mirrors the parallel_guide / bridge_amplifier /
    # scott_russell convention so multi-stage compiler logic stays unrelied-on
    # for first-experiment scope).
    "compound_parallelogram": {},
}


# Per-family top-level kinematic sign. Source-of-truth for
# verify-time spec-vs-family sign-mismatch filtering
# (Q37a operational closure, Day 36 reviewer Finding 2, 2026-05-08).
#
# Each entry is the canonical sign of the family's top-level
# input -> output relation, derived by composing the per-stage
# witness signs in COMPOSITE_WITNESS_SIGNS:
#
# * ``compound_only`` — single same-direction stage; net "same".
# * ``lever_then_compound`` — two opposite stages compose to "same".
# * ``stacked_compound`` — two same stages compose to "same".
# * ``compound_then_lever`` — same * opposite = single net inversion;
#   net "opposite". Day 35/36 finite-stroke evidence: canonical seed
#   -1.97; verified picks -1.099, -1.214, -1.499.
# * ``lever_then_lever`` — opposite * opposite * (rigid coupler "same")
#   = "same".
COMPOSITE_TOP_LEVEL_SIGN: dict[str, str] = {
    "compound_only": "same",
    "lever_then_compound": "same",
    "stacked_compound": "same",
    "compound_then_lever": "opposite",
    "lever_then_lever": "same",
    # Day 81 Q49 (b): 1:1 collinear translation with same sign per
    # parallel_guide_v0 spec (motion_transforms[0].sign = "same").
    "parallel_guide": "same",
    # Day 90 first-experiment scaffold: bridge amplifier with sign="same"
    # per spec (motion_transforms[0].sign = "same"). Top-level sign
    # convention may need revisiting once kinematic-validity confirms a
    # non-trivial output direction; keeping "same" matches the v0 spec.
    "bridge_amplifier": "same",
    # Day 93 first-experiment scaffold: Scott-Russell single-arm linkage.
    # Asymmetric construction; spec sign="opposite" (+y input → −x output
    # via CCW arm rotation about the midpoint pivot; Q-SR-1(a) resolved
    # 2026-06-09). No per-stage witnesses emitted in v0 — mirrors the
    # bridge_amplifier / parallel_guide convention so multi-stage compiler
    # logic stays unrelied-on for first-experiment scope.
    "scott_russell": "opposite",
    # Day 97+ first-class compiler (Task 3 Day 97 landed commit 64bf8c7).
    # compound_parallelogram is a single-stage carrier flexure with
    # same-sign collinear translation (input axis → output axis, same
    # direction per design spec §2).
    "compound_parallelogram": "same",
}


def top_level_sign_for_family(family_id: str) -> str | None:
    """Return the canonical top-level kinematic sign for ``family_id``,
    or ``None`` if the family has no entry registered.

    Used by :func:`flexure_designer_gen3.nonlinear_verify.select_for_verify`
    to skip candidates whose family-declared top-level sign disagrees with
    the spec's primary motion_transform sign (Q37a operational closure).
    Returning ``None`` is conservative: callers treat it as "no declared
    sign, do not filter" so primitive families and unknown composites
    continue to flow through verify unchanged.
    """
    return COMPOSITE_TOP_LEVEL_SIGN.get(family_id)


def witness_sign_for_edge(family_id: str, edge_name: str) -> str | None:
    """Return the canonical witness sign for ``edge_name`` within
    composite ``family_id``, or ``None`` if no entry is registered.

    The compiler uses ``None`` as a signal that the edge is not part of
    the family's declared witness chain (e.g. ``mount_anchor``) — the
    compiler skips emitting a witness for those edges, preserving the
    pre-fix behaviour for non-declared edges.
    """
    table = COMPOSITE_WITNESS_SIGNS.get(family_id)
    if table is None:
        return None
    return table.get(edge_name)


# ---------------------------------------------------------------------------
# Day 98 retroactive review P1-C: canonical genome_active_params lookup.
# Pre-Day-98 archives were written without genome_active_params on
# parallel_blade flexures (the field was null). The reload path in
# search._load_architecture_candidate must re-apply the factory policy
# so that reloaded canonical seeds carry the same lock as freshly-spawned
# candidates.  This table mirrors what the factories emit; it is intentionally
# separate from the factory code so the loader stays decoupled from the full
# construction logic.
# ---------------------------------------------------------------------------

_CANONICAL_GAP_POLICY: dict[str, dict[str, tuple[str, ...]]] = {
    # lever_then_lever: stage_b_coupler (parallel_blade rigid coupler) and
    # mount_anchor (parallel_blade rigid coupler) are both locked.
    "lever_then_lever": {
        "stage_b_coupler": (),
        "mount_anchor": (),
    },
    # lever_then_compound: mount_anchor only (no stage-level rigid coupler).
    "lever_then_compound": {
        "mount_anchor": (),
    },
    # compound_then_lever: mount_anchor only.
    "compound_then_lever": {
        "mount_anchor": (),
    },
    # stacked_compound: mount_anchor only.
    "stacked_compound": {
        "mount_anchor": (),
    },
    # compound_only: mount_anchor only.
    "compound_only": {
        "mount_anchor": (),
    },
    # parallel_guide: already correctly writes genome_active_params=[] to
    # archives (non-null); reload path doesn't lose it.  Included here for
    # completeness in case future archives regress.
    "parallel_guide": {
        "mount_anchor": (),
    },
    # compound_parallelogram: mount_anchor is a frozen rigid coupler
    # (genome_active_params=() at factory construction time via _single_stage).
    # Guard against archive-reload silently re-enabling it if the persisted
    # form has genome_active_params: null.
    # Q-CP-1 Option B (2026-05-14): extended to include the four new v0b edges.
    "compound_parallelogram": {
        "mount_anchor": (),
        "mount_anchor_rigid_left": (),
        "mount_anchor_rigid_right": (),
        "mount_anchor_compliant_left": ("blade_thickness_mm", "n_blade_pairs"),
        "mount_anchor_compliant_right": (),  # frozen mirror; cloned via _CANONICAL_MIRROR_POLICY
    },
}


# Q-CP-1 Option B (2026-05-14): SIBLING table to _CANONICAL_GAP_POLICY.
# Records bilateral mirror pairs whose realized parameters must be cloned
# from primary to mirror at decode + archive-reload time. The archive-
# reload path consults this when a legacy archive's mirror edge is
# missing its `mirror_of` attribute (pre-Task-A3/A4 disk forms).
_CANONICAL_MIRROR_POLICY: dict[str, tuple[tuple[str, str], ...]] = {
    "compound_parallelogram": (
        ("mount_anchor_compliant_left", "mount_anchor_compliant_right"),
    ),
}


def get_canonical_mirror_pairs(family_id: str) -> tuple[tuple[str, str], ...]:
    """Return the canonical (primary, mirror) edge-name pairs for ``family_id``.

    Used by archive-reload paths to regenerate mirror edges from their
    primaries when the on-disk form predates the `FlexureEdge.mirror_of`
    attribute. Empty tuple for any family with no mirror pairs.
    """
    return _CANONICAL_MIRROR_POLICY.get(family_id, ())


def get_canonical_genome_active_params(
    family_id: str, edge_name: str
) -> tuple[str, ...] | None:
    """Return the canonical ``genome_active_params`` for a given
    ``(family_id, edge_name)`` pair.

    Used by :func:`flexure_designer_gen3.search._load_architecture_candidate`
    to re-apply the factory lock policy when loading a pre-Day-98 archive
    whose parallel_blade flexures were written with ``genome_active_params:
    null``.

    Returns:
        tuple[str, ...]: the canonical active-params policy (e.g. ``()`` for
            a frozen rigid coupler) if this edge is recognized in the family.
        None: edge not recognized; caller falls back to "all params
            searchable" (backward-compatible behavior for edge names that
            are genuinely unconstrained).
    """
    return _CANONICAL_GAP_POLICY.get(family_id, {}).get(edge_name)


def build_primitive_candidate(
    family: str,
    params: Mapping[str, float],
) -> ArchitectureCandidate:
    if family not in PRIMITIVE_FAMILIES:
        raise ValueError(f"unknown primitive family '{family}'")
    validate_params(family, params)
    bodies = (
        RigidBodyNode(name="mount", role="mount", region_hint=None),
        RigidBodyNode(name="output", role="output", region_hint=None),
    )
    edge = FlexureEdge(
        name=f"{family}_main",
        source="mount",
        target="output",
        family=family,
        params=dict(params),
    )
    candidate = ArchitectureCandidate(
        family_id=family,
        bodies=bodies,
        flexures=(edge,),
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _two_stage(
    family_id: str,
    stage_a_family: str,
    stage_b_family: str,
    spec: FlexureProblemSpec | None = None,
) -> ArchitectureCandidate:
    # Specialised stage-B lever layouts (Phase H stage-B grammar / task #214).
    # These families need carrier / intermediate-body placement that respects
    # the stage-B lever's geometric arm sum, so they branch into dedicated
    # factories before falling through to the generic two-stage path.
    if stage_b_family == "lever" and spec is not None:
        if stage_a_family == "compound_parallelogram":
            return _build_compound_then_lever(family_id, spec)
        if stage_a_family == "lever":
            return _build_lever_then_lever(family_id, spec)

    stage_a_params = sample_default_params(stage_a_family)
    stage_b_params = sample_default_params(stage_b_family)
    mount_anchor_params = sample_default_params("parallel_blade")

    # ---- Body region_hint generation -------------------------------------
    # For lever-containing composites (Phase H H2 grammar fix), carrier MUST
    # be placed off-axis from the input so the lever has a nonzero
    # perpendicular moment arm. The reviewer-packet "How I Would Fix The
    # Grammar" pinned layout: input centroid stays at the spec passive-body
    # location (or a domain-default fallback), pivot at
    # (input_x + input_arm_mm, input_y), carrier at
    # (input_x + input_arm_mm + output_arm_mm, input_y) on the same y-line so
    # the +y input load creates a real perpendicular torque. The carrier x
    # is mirrored to -x if going +x would leave the domain.
    carrier_hint: Region | None = None
    if stage_a_family == "lever" and spec is not None:
        # The default lever params (mid-range of LEVER_SCHEMA) can sum to
        # more than the WLI 80 mm domain admits with the input at x=40. Shrink
        # them in place so the seed candidate has a layout-compatible arm
        # sum. The search then mutates within the schema bounds; mutated
        # candidates that overflow the domain land on LeverGeometryMismatch
        # at compile time, which is correct rejection behaviour.
        _shrink_lever_arms_to_fit_domain(stage_a_params, spec)
        carrier_hint = _lever_carrier_region_hint(spec, stage_a_params)
    elif stage_b_family == "lever" and spec is not None:
        # No spec-driven layout available; v1 falls back to no hint here.
        _shrink_lever_arms_to_fit_domain(stage_b_params, spec)

    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("carrier", "carrier", carrier_hint),
        RigidBodyNode("output", "output", None),
    )
    flexures = (
        FlexureEdge(
            name=f"stage_a_{stage_a_family}",
            source="input",
            target="carrier",
            family=stage_a_family,
            params=stage_a_params,
        ),
        FlexureEdge(
            name=f"stage_b_{stage_b_family}",
            source="carrier",
            target="output",
            family=stage_b_family,
            params=stage_b_params,
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params=mount_anchor_params,
            genome_active_params=(),  # rigid coupler — blade_spacing_mm frozen
        ),
    )
    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={"reduction_split": 0.5},
    )
    validate_candidate(candidate)
    return candidate


# ---------------------------------------------------------------------------
# Stage-B lever helpers (task #214 grammar fix)
# ---------------------------------------------------------------------------


def _output_passive_region(spec: FlexureProblemSpec) -> Region | None:
    for body in spec.passive_bodies:
        if body.role == "output":
            return body.region
    return None


def _input_passive_region(spec: FlexureProblemSpec) -> Region | None:
    for body in spec.passive_bodies:
        if body.role == "input":
            return body.region
    return None


def _shrink_lever_arms_to_fit_distance(
    params: dict[str, float],
    max_arm_sum: float,
) -> None:
    """Proportionally shrink the lever arms to fit a target arm-sum cap."""
    input_arm = float(params.get("input_arm_mm", 0.0))
    output_arm = float(params.get("output_arm_mm", 0.0))
    arm_sum = input_arm + output_arm
    if arm_sum <= max_arm_sum or max_arm_sum <= 0.0:
        return
    target_sum = 0.95 * max_arm_sum
    if target_sum <= 0.0:
        return
    scale = target_sum / arm_sum
    from flexure_designer_gen3.schemas import LEVER_SCHEMA
    in_lo, in_hi = LEVER_SCHEMA["input_arm_mm"].lo, LEVER_SCHEMA["input_arm_mm"].hi
    out_lo, out_hi = LEVER_SCHEMA["output_arm_mm"].lo, LEVER_SCHEMA["output_arm_mm"].hi
    params["input_arm_mm"] = max(in_lo, min(in_hi, input_arm * scale))
    params["output_arm_mm"] = max(out_lo, min(out_hi, output_arm * scale))


def _stage_b_carrier_region_hint_from_output(
    spec: FlexureProblemSpec,
    lever_b_params: Mapping[str, float],
) -> Region | None:
    """Carrier placement for ``compound_then_lever``.

    The stage-B lever runs ``carrier -> output``. Output is the spec passive
    output platform (fixed). Place the carrier off-axis from the output
    centroid so the geometric distance equals ``input_arm_b + output_arm_b``
    AND the perpendicular component (perpendicular to the y load axis) is
    non-zero. The carrier is dropped vertically below the output platform
    by a small clearance so it does not overlap the platform region.
    """
    output_region = _output_passive_region(spec)
    if output_region is None:
        return None

    out_cx = 0.5 * (output_region.x0 + output_region.x1)
    out_y0 = output_region.y0

    input_arm = float(lever_b_params.get("input_arm_mm", 0.0))
    output_arm = float(lever_b_params.get("output_arm_mm", 0.0))
    if input_arm <= 0.0 or output_arm <= 0.0:
        return None
    arm_sum = input_arm + output_arm

    half_w = 2.0
    half_h = 2.0
    margin = 1.0
    clearance_below_platform = 5.0  # mm carrier centroid offset below platform

    # Carrier sits below the output platform. Place its y so the carrier
    # rectangle clears the platform with a margin, then derive the x offset
    # from the geometric arm-sum constraint.
    out_centroid_y = 0.5 * (output_region.y0 + output_region.y1)
    carrier_cy = out_y0 - clearance_below_platform
    dy = out_centroid_y - carrier_cy
    if dy <= 0.0 or dy >= arm_sum:
        return None
    dx = math.sqrt(max(0.0, arm_sum * arm_sum - dy * dy))
    if dx < 0.5:
        return None  # near-degenerate perpendicular component

    for direction in (+1, -1):
        cx = out_cx + direction * dx
        x0 = cx - half_w
        x1 = cx + half_w
        y0 = carrier_cy - half_h
        y1 = carrier_cy + half_h
        if not (margin <= x0 and x1 <= spec.domain_width_mm - margin):
            continue
        if not (0.0 <= y0 and y1 <= spec.domain_height_mm):
            continue
        candidate = Region(x0=x0, y0=y0, x1=x1, y1=y1)
        # Avoid overlap with any spec passive body.
        bad = False
        for pb in spec.passive_bodies:
            if _regions_overlap(candidate, pb.region):
                bad = True
                break
        if bad:
            continue
        return candidate
    return None


def _stage_b_target_region_hint_from_carrier(
    spec: FlexureProblemSpec,
    carrier_region: Region,
    lever_b_params: Mapping[str, float],
) -> Region | None:
    """Place an intermediate ``stage_b_output`` body on a circle of radius
    ``arm_sum_b`` around the (already-placed) carrier, picking a direction
    that keeps it inside the domain, off-axis in x from the carrier, and
    clear of spec passive bodies.

    Used by ``lever_then_lever`` so stage-B chains from the stage-A carrier
    to a fresh intermediate body, which a rigid coupler then connects to
    the spec output platform.
    """
    input_arm = float(lever_b_params.get("input_arm_mm", 0.0))
    output_arm = float(lever_b_params.get("output_arm_mm", 0.0))
    if input_arm <= 0.0 or output_arm <= 0.0:
        return None
    arm_sum = input_arm + output_arm

    cx_c = 0.5 * (carrier_region.x0 + carrier_region.x1)
    cy_c = 0.5 * (carrier_region.y0 + carrier_region.y1)

    output_region = _output_passive_region(spec)
    if output_region is not None:
        out_cx = 0.5 * (output_region.x0 + output_region.x1)
        out_cy = 0.5 * (output_region.y0 + output_region.y1)
    else:
        out_cx = spec.domain_width_mm * 0.5
        out_cy = spec.domain_height_mm * 0.7

    # Initial direction: from carrier toward the output centroid (so the
    # rigid coupler that follows is short).
    dx0 = out_cx - cx_c
    dy0 = out_cy - cy_c
    norm = math.hypot(dx0, dy0)
    if norm == 0.0:
        ux, uy = -1.0, 0.0
    else:
        ux, uy = dx0 / norm, dy0 / norm
    perp_x, perp_y = -uy, ux  # 90° rotation

    half_w = 2.0
    half_h = 2.0
    margin = 1.0
    min_perp = 2.0  # mm minimum x-perpendicular component for stage-B arms

    # Try angles and lateral signs to find a valid placement. Larger angles
    # increase the x-perpendicular component when the toward-output direction
    # is mostly vertical.
    angle_candidates = (0, 15, 30, 45, 60, 75)
    for sign in (+1, -1):
        for angle_deg in angle_candidates:
            rad = math.radians(angle_deg)
            new_ux = ux * math.cos(rad) + sign * perp_x * math.sin(rad)
            new_uy = uy * math.cos(rad) + sign * perp_y * math.sin(rad)
            tx = cx_c + arm_sum * new_ux
            ty = cy_c + arm_sum * new_uy
            x_perp = abs(tx - cx_c)
            if x_perp < min_perp:
                continue
            x0 = tx - half_w
            x1 = tx + half_w
            y0 = ty - half_h
            y1 = ty + half_h
            if not (margin <= x0 and x1 <= spec.domain_width_mm - margin):
                continue
            if not (margin <= y0 and y1 <= spec.domain_height_mm - margin):
                continue
            candidate = Region(x0=x0, y0=y0, x1=x1, y1=y1)
            if _regions_overlap(candidate, carrier_region):
                continue
            bad = False
            for pb in spec.passive_bodies:
                if _regions_overlap(candidate, pb.region):
                    bad = True
                    break
            if bad:
                continue
            return candidate
    return None


def _regions_overlap(a: Region, b: Region) -> bool:
    return not (a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0)


def _build_compound_then_lever(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Composite factory for ``compound_then_lever``.

    Stage-A is a compound parallelogram (input -> carrier). Stage-B is a
    lever (carrier -> output). The carrier is placed off-axis from the
    spec output platform so the geometric distance carrier -> output
    matches the lever's arm sum AND has a non-zero perpendicular moment
    arm in the load-perpendicular direction.
    """
    stage_a_params = sample_default_params("compound_parallelogram")
    stage_b_params = sample_default_params("lever")
    mount_anchor_params = sample_default_params("parallel_blade")

    # Cap stage-B arm sum to fit the carrier-to-output geometry.
    output_region = _output_passive_region(spec)
    if output_region is not None:
        out_y0 = output_region.y0
        clearance = 5.0
        # The maximum arm sum is bounded by the diagonal from output centroid
        # to a far carrier slot below the platform inside the domain.
        out_cx = 0.5 * (output_region.x0 + output_region.x1)
        out_cy = 0.5 * (output_region.y0 + output_region.y1)
        carrier_cy = out_y0 - clearance
        max_dx = max(out_cx - 1.0, spec.domain_width_mm - 1.0 - out_cx)
        max_dy = out_cy - carrier_cy
        cap = math.hypot(max_dx, max_dy) - 0.5
        _shrink_lever_arms_to_fit_distance(stage_b_params, cap)

    carrier_hint = _stage_b_carrier_region_hint_from_output(spec, stage_b_params)

    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("carrier", "carrier", carrier_hint),
        RigidBodyNode("output", "output", None),
    )
    flexures = (
        FlexureEdge(
            name="stage_a_compound_parallelogram",
            source="input",
            target="carrier",
            family="compound_parallelogram",
            params=stage_a_params,
        ),
        FlexureEdge(
            name="stage_b_lever",
            source="carrier",
            target="output",
            family="lever",
            params=stage_b_params,
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params=mount_anchor_params,
            genome_active_params=(),  # rigid coupler — blade_spacing_mm frozen
        ),
    )
    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={"reduction_split": 0.5},
    )
    validate_candidate(candidate)
    return candidate


def _build_lever_then_lever(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Composite factory for ``lever_then_lever``.

    Stage-A is a lever (input -> carrier). Stage-B is a second lever
    (carrier -> stage_b_output). A rigid parallel-blade coupler then
    connects ``stage_b_output`` to the spec output platform.

    Layout:

    - input passive region drives stage-A's carrier hint via
      ``_lever_carrier_region_hint`` (carrier off-axis from input on the
      input y line).
    - stage_b_output is placed on a circle of radius ``input_arm_b +
      output_arm_b`` around the carrier, in a direction toward the output
      platform, biased to keep a non-zero x-perpendicular component for
      both stage-B moment arms.
    """
    stage_a_params = sample_default_params("lever")
    stage_b_params = sample_default_params("lever")
    mount_anchor_params = sample_default_params("parallel_blade")
    coupler_params = sample_default_params("parallel_blade")

    # Stage-A: shrink to fit input -> carrier, then build carrier hint.
    _shrink_lever_arms_to_fit_domain(stage_a_params, spec)
    carrier_hint = _lever_carrier_region_hint(spec, stage_a_params)

    # Stage-B: shrink so the radius around the carrier stays inside the
    # domain. Without an explicit cap we use the full domain diagonal.
    if carrier_hint is not None:
        cx_c = 0.5 * (carrier_hint.x0 + carrier_hint.x1)
        cy_c = 0.5 * (carrier_hint.y0 + carrier_hint.y1)
        max_radius = min(
            cx_c - 1.0,
            spec.domain_width_mm - 1.0 - cx_c,
            spec.domain_height_mm - 1.0 - cy_c,
            cy_c - 1.0,
        )
        max_radius = max(max_radius, 0.0)
        # Carrier diagonal: take the larger of axial and diagonal extents.
        diag_cap = math.hypot(
            max(cx_c - 1.0, spec.domain_width_mm - 1.0 - cx_c),
            spec.domain_height_mm - 1.0 - cy_c,
        )
        cap = max(max_radius, diag_cap) - 0.5
        _shrink_lever_arms_to_fit_distance(stage_b_params, cap)

    stage_b_target_hint: Region | None = None
    if carrier_hint is not None:
        stage_b_target_hint = _stage_b_target_region_hint_from_carrier(
            spec, carrier_hint, stage_b_params
        )

    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("carrier", "carrier", carrier_hint),
        RigidBodyNode("stage_b_output", "carrier", stage_b_target_hint),
        RigidBodyNode("output", "output", None),
    )
    flexures = (
        FlexureEdge(
            name="stage_a_lever",
            source="input",
            target="carrier",
            family="lever",
            params=stage_a_params,
        ),
        FlexureEdge(
            name="stage_b_lever",
            source="carrier",
            target="stage_b_output",
            family="lever",
            params=stage_b_params,
        ),
        FlexureEdge(
            name="stage_b_coupler",
            source="stage_b_output",
            target="output",
            family="parallel_blade",
            params=coupler_params,
            genome_active_params=(),  # rigid coupler — blade_spacing_mm frozen
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params=mount_anchor_params,
            genome_active_params=(),  # rigid coupler — blade_spacing_mm frozen
        ),
    )
    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={"reduction_split": 0.5},
    )
    validate_candidate(candidate)
    return candidate


def _shrink_lever_arms_to_fit_domain(
    params: dict[str, float],
    spec: FlexureProblemSpec,
) -> None:
    """Mutate ``params`` in place so the lever arm sum fits the spec domain.

    The seed candidate's arm sum is bounded by how much off-axis room exists
    between the input passive body and the domain edge. We shrink both arms
    proportionally so the geometric ratio is preserved while the layout
    becomes feasible.

    LEVER_SCHEMA bounds (from schemas.py):
        input_arm_mm: 5..50
        output_arm_mm: 2..30
    Schema mins: 5 + 2 = 7 mm, schema maxes: 50 + 30 = 80 mm. Mid-range
    defaults sum to 43.5 mm, which overflows an 80 mm WLI domain with the
    input at x=40 (only ~34 mm of off-axis room is available).
    """
    input_region: "Region | None" = None
    for body in spec.passive_bodies:
        if body.role == "input":
            input_region = body.region
            break
    if input_region is None:
        return  # no anchor to shrink against

    input_cx = 0.5 * (input_region.x0 + input_region.x1)
    half_w = max(0.5 * (input_region.x1 - input_region.x0), 2.0)
    margin = 1.0

    # Maximum off-axis arm sum that fits in either +x or -x direction.
    max_sum_plus = spec.domain_width_mm - margin - half_w - input_cx
    max_sum_minus = input_cx - margin - half_w
    max_arm_sum = max(0.0, max(max_sum_plus, max_sum_minus))

    input_arm = float(params.get("input_arm_mm", 0.0))
    output_arm = float(params.get("output_arm_mm", 0.0))
    arm_sum = input_arm + output_arm
    if arm_sum <= max_arm_sum or max_arm_sum <= 0.0:
        return  # already fits or no room

    # Reserve a small headroom so floating-point noise does not push the
    # shrunken layout right back into the geometry-mismatch tolerance.
    target_sum = 0.95 * max_arm_sum
    if target_sum <= 0.0:
        return
    scale = target_sum / arm_sum
    from flexure_designer_gen3.schemas import LEVER_SCHEMA
    in_lo, in_hi = LEVER_SCHEMA["input_arm_mm"].lo, LEVER_SCHEMA["input_arm_mm"].hi
    out_lo, out_hi = LEVER_SCHEMA["output_arm_mm"].lo, LEVER_SCHEMA["output_arm_mm"].hi
    params["input_arm_mm"] = max(in_lo, min(in_hi, input_arm * scale))
    params["output_arm_mm"] = max(out_lo, min(out_hi, output_arm * scale))


def _lever_carrier_region_hint(
    spec: FlexureProblemSpec,
    lever_params: Mapping[str, float],
) -> Region | None:
    """Compute a carrier region_hint that gives the lever a real torque arm.

    Layout (per the H2 reviewer packet pin):

    - Input centroid at the spec's input passive body (typically (40, 11)
      for WLI v0).
    - Pivot at (input_cx + input_arm_mm, input_cy) — purely off-axis from
      the input along the perpendicular-to-load direction.
    - Carrier centred at (input_cx + input_arm_mm + output_arm_mm, input_cy)
      so the lever ends pivot one arm past the input and the other arm
      past the pivot. The lever's geometric ratio is therefore
      output_arm_mm / input_arm_mm and the carrier displaces opposite the
      input in the load direction (sign-flipping lever).
    - If shifting in +x would leave the spec domain, the layout is
      mirrored to -x. If both directions overflow (very long arms, very
      narrow spec) the function returns None — the compiler will then fall
      back to the existing mid-domain default and the H1 compiler's
      degeneracy check will reject the candidate at H1 build time, which
      is the correct behaviour.

    Returns None when no input passive body is in the spec or when no
    valid layout fits — callers retain the existing pre-fix behaviour in
    that case.
    """
    # Locate the input passive body. WLI v0 pins this; a spec without one
    # can't drive a lever layout from the load port directly.
    input_region: Region | None = None
    for body in spec.passive_bodies:
        if body.role == "input":
            input_region = body.region
            break
    if input_region is None:
        return None

    input_cx = 0.5 * (input_region.x0 + input_region.x1)
    input_cy = 0.5 * (input_region.y0 + input_region.y1)
    input_half_w = 0.5 * (input_region.x1 - input_region.x0)
    input_half_h = 0.5 * (input_region.y1 - input_region.y0)

    input_arm = float(lever_params.get("input_arm_mm", 0.0))
    output_arm = float(lever_params.get("output_arm_mm", 0.0))
    if input_arm <= 0.0 or output_arm <= 0.0:
        return None

    arm_sum = input_arm + output_arm

    # Carrier patch sized like the input pad, centred on the lever endpoint.
    half_w = max(input_half_w, 2.0)
    half_h = max(input_half_h, 2.0)

    margin = 1.0  # mm clearance from domain edge

    # Pivot the carrier on the chosen lever-side. The carrier must keep the
    # same y as the input so the +y load creates a perpendicular (x-direction)
    # moment arm. The H1 lever compiler will place the pivot proportionally
    # along the input -> carrier line by ``input_arm / (input_arm + output_arm)``,
    # so we only need to ensure the source-to-target geometric distance equals
    # ``arm_sum``.
    #
    # If the user's parameter sum exceeds what the domain can support along
    # +x or -x, the layout falls back to a None return. The H1 compiler then
    # raises ``LeverGeometryMismatch`` at compile time, which the search/
    # triage path turns into a rejected genome — preferable to silently
    # sizing the lever down and reporting a fabricated geometric ratio.
    for direction in (+1, -1):
        cx = input_cx + direction * arm_sum
        x0 = cx - half_w
        x1 = cx + half_w
        y0 = input_cy - half_h
        y1 = input_cy + half_h
        if (
            x0 >= margin
            and x1 <= spec.domain_width_mm - margin
            and y0 >= 0.0
            and y1 <= spec.domain_height_mm
        ):
            return Region(x0=x0, y0=y0, x1=x1, y1=y1)
    return None


def _single_stage(family_id: str, edge_family: str) -> ArchitectureCandidate:
    """3-body composite: mount + input + output, single edge from input → output."""
    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("output", "output", None),
    )
    flexures = (
        FlexureEdge(
            name=f"stage_{edge_family}",
            source="input",
            target="output",
            family=edge_family,
            params=sample_default_params(edge_family),
        ),
        FlexureEdge(
            name="mount_anchor",
            source="mount",
            target="input",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=(),  # rigid coupler — blade_spacing_mm frozen
        ),
    )
    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_compound_parallelogram_v0b(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Q-CP-1 Option B-bilateral compound_parallelogram (5 bodies).

    Body inventory: mount + 2 grounded_reaction junctions
    (junction_left, junction_right) + input + output. Edge inventory:
    4 mount_anchor edges (2 rigid_link with L-shape waypoints + 2
    mirrored compliant parallel_blade) plus the existing M4.2
    compound_parallelogram stage edge from input → output.

    The bilateral compliant pair shares its active genome parameters
    (blade_thickness_mm, n_blade_pairs) via the mirror_of attribute on
    mount_anchor_compliant_right. The Q-CP-1 Option B v0b spec uses
    +y motion and the standard 60×60×3 mm domain.

    See docs/superpowers/specs/2026-05-13-gen3-q-cp-1-option-b-rigid-link-mount-anchor-design-sketch.md Rev 3.
    """
    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )
    # Locate spec passive bodies by name (the C1 spec names them
    # exactly "junction_left", "junction_right", "input", "output").
    pb_by_name = {b.name: b for b in spec.passive_bodies}
    junction_left = pb_by_name["junction_left"]
    junction_right = pb_by_name["junction_right"]
    input_pb = pb_by_name["input"]
    output_pb = pb_by_name["output"]
    mount_region = spec.mounts[0]

    bodies = (
        RigidBodyNode("mount", "mount", mount_region),
        RigidBodyNode("junction_left", "grounded_reaction", junction_left.region),
        RigidBodyNode("junction_right", "grounded_reaction", junction_right.region),
        RigidBodyNode("input", "input", input_pb.region),
        RigidBodyNode("output", "output", output_pb.region),
    )

    # Waypoint at (input_centroid_x, input_centroid_y) — the L-shape kink.
    # The C1 spec gives input centroid at (30, 9). We compute it from the
    # spec region so any future spec tweak propagates correctly.
    inp_cx = 0.5 * (input_pb.region.x0 + input_pb.region.x1)
    inp_cy = 0.5 * (input_pb.region.y0 + input_pb.region.y1)
    waypoint = (float(inp_cx), float(inp_cy))

    flexures = (
        # Stage edge: input → output via compound_parallelogram primitive
        # (M4.2 behavior preserved; the stage compiler is unchanged).
        FlexureEdge(
            name="stage_compound_parallelogram",
            source="input",
            target="output",
            family="compound_parallelogram",
            params=sample_default_params("compound_parallelogram"),
        ),
        # Rigid L-shape leg, left: mount → waypoint → junction_left.
        FlexureEdge(
            name="mount_anchor_rigid_left",
            source="mount",
            target="junction_left",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
            waypoints=(waypoint,),
        ),
        # Rigid L-shape leg, right: mount → waypoint → junction_right.
        FlexureEdge(
            name="mount_anchor_rigid_right",
            source="mount",
            target="junction_right",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
            waypoints=(waypoint,),
        ),
        # Compliant horizontal flexure, left: junction_left → input.
        # PRIMARY edge — carries the searchable blade_thickness_mm /
        # n_blade_pairs values; the right edge mirrors these.
        FlexureEdge(
            name="mount_anchor_compliant_left",
            source="junction_left",
            target="input",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # Compliant horizontal flexure, right: junction_right → input.
        # MIRROR edge — frozen, clones primary's active params at decode
        # time via the Task A6 _apply_mirror_copy helper.
        FlexureEdge(
            name="mount_anchor_compliant_right",
            source="junction_right",
            target="input",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
            mirror_of="mount_anchor_compliant_left",
        ),
    )
    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_parallel_guide(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Q49 (b) — 4-bar parallelogram for 1:1 collinear translation.

    Body inventory (7 total): spec mount/input/output + 4 intermediate
    rigid bodies (frame_left_top, frame_left_bottom, stage_right_top,
    stage_right_bottom) placed at offset x to force compliant blade chord
    direction perpendicular to motion_axis.

    Edge inventory (7 total):
      Compliant blades (2): blade_top, blade_bottom — chord parallel to
        blade_axis (= +x for y-stroke spec).
      Rigid couplers (5): mount_anchor, frame_inner, stage_inner,
        stage_to_output, actuator_stem — all parallel_blade primitive
        with default-stiffness params; serve as quasi-rigid extensions.

    See ``docs/superpowers/specs/2026-05-10-gen3-parallel-guide-family-design-sketch.md``
    for the full design rationale (saturated through 5 reviewer cycles)
    and ``docs/superpowers/plans/2026-05-10-gen3-q49-parallel-guide-family.md``
    for the implementation plan.

    v0 scope: y-stroke and x-stroke specs (motion_transforms[0].input_dof
    in {"x", "y"}). Single blade-pair parallelogram (two blades, one per
    motion-axis end; no n_blade_pairs > 1 redundancy in v0).

    Day 89: x-stroke generalization. The y-stroke layout uses bodies
    frame_left_{bottom,top}, stage_right_{bottom,top} and blades
    blade_{bottom,top}. The x-stroke layout uses bodies
    frame_bottom_{left,right}, stage_top_{left,right} and blades
    blade_{left,right}. Body and edge names differ across axes so the
    existing y-stroke canonical seed (parallel_guide_cand_0001) keeps
    loading byte-identically. The structure (7 bodies / 7 edges / 2
    compliant blades / 5 rigid couplers) is identical across axes.
    """
    motion_dof = spec.motion_transforms[0].input_dof
    if motion_dof not in ("x", "y"):
        raise NotImplementedError(
            "parallel_guide requires motion_axis in {x, y}; "
            f"spec uses input_dof={motion_dof!r}"
        )

    def _hint(cx: float, cy: float, half: float = 3.0) -> Region:
        return Region(
            x0=cx - half, y0=cy - half,
            x1=cx + half, y1=cy + half,
        )

    # Day 83 reviewer F1 + F2 fix:
    # - The 5 rigid couplers (mount_anchor, frame_inner, stage_inner,
    #   stage_to_output, actuator_stem) carry genome_active_params=() so
    #   NSGA-II cannot mutate them; their params are frozen at factory
    #   defaults. Together they form the rigid frame extensions and the
    #   moving-stage actuator/leg connectors.
    # - The 2 compliant blades carry
    #   genome_active_params=("blade_thickness_mm", "n_blade_pairs") —
    #   only those two params actually affect the CR solver's stiffness.
    #   blade_length_mm and blade_spacing_mm are diagnostic-only per
    #   Day 54's "blade_length_mm fully ignored by H3/H4" pin (the solver
    #   uses node-to-node geometric distance L_0, not stored length_mm),
    #   so freezing them at factory defaults is the honest contract.
    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )

    if motion_dof == "y":
        # Y-stroke (Day 81 layout, unchanged).
        # Frame side at perp-low (x_left=5); stage side at perp-high (x_right).
        # Two blades stacked along motion-y at y_low=15 / y_high=45 with
        # chord parallel to +x (perpendicular to motion).
        domain_w = spec.domain_width_mm
        x_left = 5.0
        x_right = domain_w - 5.0
        y_low = 15.0
        y_high = 45.0
        bodies = (
            RigidBodyNode("mount", "mount", None),
            RigidBodyNode("input", "input", None),
            RigidBodyNode("frame_left_bottom", "carrier", _hint(x_left, y_low)),
            RigidBodyNode("frame_left_top", "carrier", _hint(x_left, y_high)),
            RigidBodyNode("stage_right_top", "carrier", _hint(x_right, y_high)),
            RigidBodyNode("stage_right_bottom", "carrier", _hint(x_right, y_low)),
            RigidBodyNode("output", "output", None),
        )
        flexures = (
            FlexureEdge(
                name="mount_anchor",
                source="mount", target="frame_left_bottom",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="frame_inner",
                source="frame_left_bottom", target="frame_left_top",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="blade_bottom",
                source="frame_left_bottom", target="stage_right_bottom",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            ),
            FlexureEdge(
                name="blade_top",
                source="frame_left_top", target="stage_right_top",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            ),
            FlexureEdge(
                name="stage_inner",
                source="stage_right_top", target="stage_right_bottom",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="stage_to_output",
                source="stage_right_bottom", target="output",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="actuator_stem",
                source="input", target="output",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
        )
    else:
        # X-stroke (Day 89 mirror layout).
        # Frame side at perp-low (y_bottom=5); stage side at perp-high
        # (y_top=domain_h-5). Two blades stacked along motion-x at
        # x_low=15 / x_high=45 with chord parallel to +y (perpendicular
        # to motion).
        domain_h = spec.domain_height_mm
        y_bottom = 5.0
        y_top = domain_h - 5.0
        x_low = 15.0
        x_high = 45.0
        bodies = (
            RigidBodyNode("mount", "mount", None),
            RigidBodyNode("input", "input", None),
            RigidBodyNode("frame_bottom_left", "carrier", _hint(x_low, y_bottom)),
            RigidBodyNode("frame_bottom_right", "carrier", _hint(x_high, y_bottom)),
            RigidBodyNode("stage_top_right", "carrier", _hint(x_high, y_top)),
            RigidBodyNode("stage_top_left", "carrier", _hint(x_low, y_top)),
            RigidBodyNode("output", "output", None),
        )
        flexures = (
            FlexureEdge(
                name="mount_anchor",
                source="mount", target="frame_bottom_left",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="frame_inner",
                source="frame_bottom_left", target="frame_bottom_right",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="blade_left",
                source="frame_bottom_left", target="stage_top_left",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            ),
            FlexureEdge(
                name="blade_right",
                source="frame_bottom_right", target="stage_top_right",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            ),
            FlexureEdge(
                name="stage_inner",
                source="stage_top_right", target="stage_top_left",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="stage_to_output",
                source="stage_top_left", target="output",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
            FlexureEdge(
                name="actuator_stem",
                source="input", target="output",
                family="parallel_blade",
                params=sample_default_params("parallel_blade"),
                genome_active_params=_RIGID_COUPLER_LOCK,
            ),
        )

    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry=None,
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_bridge_amplifier(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Day 90 first-experiment scaffold — V-arm bridge displacement amplifier.

    Body inventory (7 total):
      - ``mount`` (role=mount, region_hint=None — pulled from spec.mounts)
      - ``input`` (role=input, region_hint=None — pulled from spec passive_bodies)
      - ``output`` (role=output, region_hint=None — pulled from spec passive_bodies)
      - ``v_tip_left`` / ``v_tip_right`` (role=carrier, region_hints near
        outboard mount-corners at ``(10, 58)`` / ``(70, 58)``) — these
        bodies are anchored to the mount via rigid couplers.
      - ``apex_left`` / ``apex_right`` (role=carrier, region_hints
        flanking the output platform inboard at ``(30, 30)`` /
        ``(50, 30)``) — these are tied to the output by rigid stems
        from the input pad.

    Edge inventory (9 total):
      Compliant V-arms (4): ``arm_left_outer`` (v_tip_left ↔ apex_left),
      ``arm_left_inner`` (apex_left ↔ output), ``arm_right_outer``
      (v_tip_right ↔ apex_right), ``arm_right_inner`` (apex_right ↔
      output) — each ``parallel_blade`` primitive with searchable
      ``("blade_thickness_mm", "n_blade_pairs")``.
      Compliant axial-constraint blade (1): ``axial_blade`` (input ↔
      output) — stiff against +y bleed but compliant along the input
      axis.
      Rigid couplers (4): ``mount_to_v_tip_left``, ``mount_to_v_tip_right``
      (mount ↔ v_tip), ``input_stem_left``, ``input_stem_right`` (input ↔
      apex) — frozen at factory-default params.

    Total: 5 compliant blades + 4 rigid couplers = 9 edges.

    **Implied geometry** (after Day 90 first-compile overlap fix):
    v_tip at ``(10, 51)`` and apex at ``(26, 30)`` keeps the v_tip
    body region clear of the mount band (mount y ∈ [54, 60]) and the
    apex body region clear of the output platform (output x ∈ [30, 50]).
    Chord vector ``(16, -21)`` of length ≈ 26.4 mm; ``arm_angle
    = atan2(16, 21) ≈ 37.3°`` from the ``+y`` motion axis. Kinematic-
    limit amplification (rigid arms) ``= 1/tan(37.3°) ≈ 1.31`` per
    V-arm.

    **Kinematic prediction (Day 90 first experiment)**: the chosen
    layout is mirror-symmetric across ``x = 40``, with the input pad
    on the symmetry axis driving both apexes ``+y`` simultaneously via
    rigid input stems. Under that drive each apex rotates about its
    v_tip in opposite directions (left CCW, right CW), producing
    ``(+x, +y)`` motion at apex_left and ``(-x, +y)`` at apex_right.
    The transverse components cancel by symmetry → net output x is
    expected to be near 0. This is the textbook bridge-amplifier
    failure mode: a *single* V-arm pair with a symmetric drive cannot
    convert axial input into transverse output. A real bridge needs
    either (a) two arm-pairs forming an X-pattern with the input
    pad driving the *cross-section* (compression along y spreads x),
    or (b) breaking the mirror symmetry at the input. v0 ships the
    simpler layout per the Day 89 evening scoping pass; the failure
    mode is the *intended* finding.
    """
    # Defensive: bridge amplifier v0 has been written for an axial-input,
    # transverse-output spec. Fail clearly if the spec geometry doesn't
    # match the textbook orientation.
    if not spec.motion_transforms:
        raise ValueError(
            "bridge_amplifier requires at least one motion_transform"
        )
    transform = spec.motion_transforms[0]
    if transform.input_dof == transform.output_dof:
        raise NotImplementedError(
            "bridge_amplifier v0 requires perpendicular input/output "
            f"DOFs (textbook geometry); spec uses input_dof="
            f"{transform.input_dof!r} == output_dof={transform.output_dof!r}"
        )

    def _hint(cx: float, cy: float, half: float = 3.0) -> Region:
        return Region(
            x0=cx - half, y0=cy - half,
            x1=cx + half, y1=cy + half,
        )

    # Day 90 layout (80×60 domain, y-axial input, x-transverse output):
    # v_tips outboard near mount band (just below y=54 mount edge so
    # 6×6 region_hint clears the mount), apexes flanking the output
    # platform x-extent (output x ∈ [30, 50]; 6×6 apex regions sit
    # outside that band so they don't overlap the output region).
    v_tip_left_xy = (10.0, 51.0)
    v_tip_right_xy = (70.0, 51.0)
    apex_left_xy = (26.0, 30.0)
    apex_right_xy = (54.0, 30.0)

    # Day 83 (Q49 b) genome-active-params policy mirrored from
    # parallel_guide: rigid couplers carry () (frozen) and compliant
    # blades carry the 2-element searchable subset.
    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )

    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("v_tip_left", "carrier", _hint(*v_tip_left_xy)),
        RigidBodyNode("v_tip_right", "carrier", _hint(*v_tip_right_xy)),
        RigidBodyNode("apex_left", "carrier", _hint(*apex_left_xy)),
        RigidBodyNode("apex_right", "carrier", _hint(*apex_right_xy)),
        RigidBodyNode("output", "output", None),
    )

    flexures = (
        # Compliant V-arms (4 total — 2 per side, outer connects v_tip
        # to apex; inner connects apex to output platform).
        FlexureEdge(
            name="arm_left_outer",
            source="v_tip_left", target="apex_left",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        FlexureEdge(
            name="arm_left_inner",
            source="apex_left", target="output",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        FlexureEdge(
            name="arm_right_outer",
            source="v_tip_right", target="apex_right",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        FlexureEdge(
            name="arm_right_inner",
            source="apex_right", target="output",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # Rigid couplers (4 total): mount → v_tip and input → apex.
        FlexureEdge(
            name="mount_to_v_tip_left",
            source="mount", target="v_tip_left",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="mount_to_v_tip_right",
            source="mount", target="v_tip_right",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="input_stem_left",
            source="input", target="apex_left",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="input_stem_right",
            source="input", target="apex_right",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # Compliant axial-constraint blade (input ↔ output) — provides
        # parasitic-rotation suppression about the V apexes while
        # staying soft along the input axis. Searchable subset same as
        # the V-arms.
        FlexureEdge(
            name="axial_blade",
            source="input", target="output",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
    )

    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_bridge_compound_v0(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """M5 bridge_compound_v0 (2026-05-15): two angled compound-parallelogram
    arms converging on a central output bar.

    Body inventory (7 total): mount + input pad + 4 arm carriers (left/right
    lower/upper) + output bar.

    Edge inventory (9 total):
      Compliant blade pairs (5):
        ``bridge_compound__left_lower_blade_pair``  mount → arm_left_lower
        ``bridge_compound__left_upper_blade_pair``  arm_left_lower → arm_left_upper
          (mirror_of=left_lower)
        ``bridge_compound__right_lower_blade_pair`` mount → arm_right_lower
          (mirror_of=left_lower)
        ``bridge_compound__right_upper_blade_pair`` arm_right_lower → arm_right_upper
          (mirror_of=left_lower)
        ``bridge_compound__mount_to_input``         mount → input
      Rigid couplers (4):
        ``bridge_compound__left_arm_to_output``       arm_left_upper → output
        ``bridge_compound__right_arm_to_output``      arm_right_upper → output
        ``bridge_compound__input_to_arm_left_lower``  input → arm_left_lower
        ``bridge_compound__input_to_arm_right_lower`` input → arm_right_lower

    Symmetry: "x" — bilateral arms mirror across x=30 (domain centre).

    SCAFFOLD-TIER ONLY. No canonical-pool promotion. Pin B5-equivalent
    refined-CR convergence at n_seg=16 stays xfail-strict per Task M5-3.

    See:
    - docs/superpowers/specs/2026-05-15-gen3-m5-scaffold-tier-exploration-design.md
    - docs/superpowers/plans/2026-05-15-gen3-m5-scaffold-tier-exploration.md
    """
    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )

    pb_by_name = {b.name: b for b in spec.passive_bodies}
    input_pb = pb_by_name["input"]
    arm_left_lower_pb = pb_by_name["arm_left_lower"]
    arm_left_upper_pb = pb_by_name["arm_left_upper"]
    arm_right_lower_pb = pb_by_name["arm_right_lower"]
    arm_right_upper_pb = pb_by_name["arm_right_upper"]
    output_pb = pb_by_name["output"]
    mount_region = spec.mounts[0]

    bodies = (
        RigidBodyNode("mount", "mount", mount_region),
        RigidBodyNode("input", "input", input_pb.region),
        RigidBodyNode("arm_left_lower", "carrier", arm_left_lower_pb.region),
        RigidBodyNode("arm_left_upper", "carrier", arm_left_upper_pb.region),
        RigidBodyNode("arm_right_lower", "carrier", arm_right_lower_pb.region),
        RigidBodyNode("arm_right_upper", "carrier", arm_right_upper_pb.region),
        RigidBodyNode("output", "output", output_pb.region),
    )

    flexures = (
        # --- Left arm: lower blade pair (mount → arm_left_lower) ---
        # PRIMARY compliant edge; right-side mirrors share active params.
        FlexureEdge(
            name="bridge_compound__left_lower_blade_pair",
            source="mount",
            target="arm_left_lower",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # --- Left arm: upper blade pair (arm_left_lower → arm_left_upper) ---
        FlexureEdge(
            name="bridge_compound__left_upper_blade_pair",
            source="arm_left_lower",
            target="arm_left_upper",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            mirror_of="bridge_compound__left_lower_blade_pair",
        ),
        # --- Left arm: rigid coupler (arm_left_upper → output) ---
        FlexureEdge(
            name="bridge_compound__left_arm_to_output",
            source="arm_left_upper",
            target="output",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # --- Right arm: lower blade pair (mount → arm_right_lower) ---
        FlexureEdge(
            name="bridge_compound__right_lower_blade_pair",
            source="mount",
            target="arm_right_lower",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            mirror_of="bridge_compound__left_lower_blade_pair",
        ),
        # --- Right arm: upper blade pair (arm_right_lower → arm_right_upper) ---
        FlexureEdge(
            name="bridge_compound__right_upper_blade_pair",
            source="arm_right_lower",
            target="arm_right_upper",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            mirror_of="bridge_compound__left_lower_blade_pair",
        ),
        # --- Right arm: rigid coupler (arm_right_upper → output) ---
        FlexureEdge(
            name="bridge_compound__right_arm_to_output",
            source="arm_right_upper",
            target="output",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # --- Input pad → arm lower carriers (rigid, drives arm bottoms) ---
        FlexureEdge(
            name="bridge_compound__input_to_arm_left_lower",
            source="input",
            target="arm_left_lower",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="bridge_compound__input_to_arm_right_lower",
            source="input",
            target="arm_right_lower",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # --- Mount-to-input compliant anchor ---
        # Allows input pad y-motion; constrains x and theta via parallel
        # blade pair spanning the mount-to-input gap (horizontal chord).
        FlexureEdge(
            name="bridge_compound__mount_to_input",
            source="mount",
            target="input",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
    )

    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",  # bilateral arms mirror across x=30 (domain centre)
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_bridge_compound_v1(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """M5-v1 P-α diagnostic (2026-05-15): bridge_compound_v1 — two-stage
    M2 toggle-bridge mechanism per the Rev 3 sketch (commit 3983251) §6.

    Target physical gain G = output/input = 2.0; DSL ratio R = 0.5.

    Body inventory (7 + mount): mount + input + output + arm_left_base +
    arm_right_base + anchor_input + anchor_output. Anchor bodies sit at
    the same y-band as the input/output bodies they guide, enabling
    horizontal-chord parallel_blade y-only guides per reviewer F3.

    Edge inventory (8): 2 anchor-to-mount rigid_links + 2 horizontal-
    chord parallel_blade y-guides (input + output) + 2 toggle rigid_links
    (input pad to arm bases) + 2 bridge-arm rigid_links (arm bases to
    output bar). All edges use existing primitives.

    The toggle and bridge stages both rely on rigid_link's "rigid bar
    pinned at both ends" intent. The Gen 3 rigid_link compiles to
    rigid_stub corotational beams (frame-element semantics, not pin-
    jointed truss bars). Whether this delivers the ideal-model
    kinematics G ≈ 2.0 is exactly what the M5-v1-2.5 smoke tests.

    SCAFFOLD-TIER ONLY. No canonical-pool promotion. No
    FAMILY_GATE_POLICY entry until smoke is reviewed.

    See docs/superpowers/specs/2026-05-15-gen3-m5-bridge-compound-v1-wiring-design-sketch.md
    Rev 3 (commit 3983251) and docs/reviewer/2026-05-15-gen3-m5-bridge-v1-rev3-sketch-reviewer-packet.md.
    """
    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )

    pb_by_name = {b.name: b for b in spec.passive_bodies}
    input_pb = pb_by_name["input"]
    output_pb = pb_by_name["output"]
    arm_left_base_pb = pb_by_name["arm_left_base"]
    arm_right_base_pb = pb_by_name["arm_right_base"]
    anchor_input_pb = pb_by_name["anchor_input"]
    anchor_output_pb = pb_by_name["anchor_output"]
    mount_region = spec.mounts[0]

    bodies = (
        RigidBodyNode("mount", "mount", mount_region),
        RigidBodyNode("input", "input", input_pb.region),
        RigidBodyNode("output", "output", output_pb.region),
        RigidBodyNode("arm_left_base", "carrier", arm_left_base_pb.region),
        RigidBodyNode("arm_right_base", "carrier", arm_right_base_pb.region),
        RigidBodyNode("anchor_input", "grounded_reaction", anchor_input_pb.region),
        RigidBodyNode("anchor_output", "grounded_reaction", anchor_output_pb.region),
    )

    flexures = (
        # --- Anchor bodies to mount (rigid: grounds the reaction anchors) ---
        FlexureEdge(
            name="bridge_compound_v1__anchor_input_to_mount",
            source="mount",
            target="anchor_input",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="bridge_compound_v1__anchor_output_to_mount",
            source="mount",
            target="anchor_output",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # --- Y-only guides: horizontal-chord parallel_blade (F3) ---
        # anchor_input and input share the same y-centroid (≈31) so the
        # blade chord runs horizontal → stiff in x, compliant in y.
        FlexureEdge(
            name="bridge_compound_v1__input_y_guide",
            source="anchor_input",
            target="input",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # anchor_output and output share the same y-centroid (≈19) → same
        # horizontal-chord logic. Mirrors input_y_guide for active-param sharing.
        FlexureEdge(
            name="bridge_compound_v1__output_y_guide",
            source="anchor_output",
            target="output",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
            mirror_of="bridge_compound_v1__input_y_guide",
        ),
        # --- Toggle stage: input pad → arm bases (rigid links, bilateral) ---
        FlexureEdge(
            name="bridge_compound_v1__toggle_left",
            source="input",
            target="arm_left_base",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="bridge_compound_v1__toggle_right",
            source="input",
            target="arm_right_base",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
            mirror_of="bridge_compound_v1__toggle_left",
        ),
        # --- Bridge stage: arm bases → output bar (rigid links, bilateral) ---
        FlexureEdge(
            name="bridge_compound_v1__bridge_arm_left",
            source="arm_left_base",
            target="output",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="bridge_compound_v1__bridge_arm_right",
            source="arm_right_base",
            target="output",
            family="rigid_link",
            params=sample_default_params("rigid_link"),
            genome_active_params=_RIGID_COUPLER_LOCK,
            mirror_of="bridge_compound_v1__bridge_arm_left",
        ),
    )

    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry="x",
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def _build_scott_russell(
    family_id: str,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Day 93 first-experiment scaffold — Scott-Russell single-arm linkage.

    The Scott-Russell mechanism (Lobontiu, *Compliant Mechanisms*, 2002, §6)
    converts axial input (``+y``) into transverse output (``+x``) via a
    single rigid arm rotating about a grounded midpoint pivot.  Unlike the
    Day 90 bridge_amplifier (mirror-symmetric V-pair, zero transverse output
    by cancellation), the Scott-Russell layout is **asymmetric by
    construction** — no mirrored pair can cancel the transverse component.

    Three key collinear points on the rigid arm:
    - ``P_in``: constrained to axial-axis (+y) translation by
      ``axial_slider`` blade.
    - ``P_mid``: grounded to frame (mount) by ``ground_pivot`` blade.
      ``|P_in − P_mid| == |P_mid − P_out|`` is the collinearity identity
      that guarantees straight-line output motion.
    - ``P_out``: constrained to transverse-axis (+x) translation by
      ``transverse_slider`` blade.

    Body inventory (6 total):
      - ``mount`` (role=mount, region_hint=None — from spec.mounts)
      - ``input`` (role=input, region_hint=None — from spec passive_bodies)
      - ``output`` (role=output, region_hint=None — from spec passive_bodies)
      - ``p_in_carrier`` (role=carrier, region_hint≈(20, 28)) — arm low end
      - ``p_mid_carrier`` (role=carrier, region_hint≈(30, 31)) — midpoint
        of ``p_in → p_out`` chord; grounded by rotational pivot blade
      - ``p_out_carrier`` (role=carrier, region_hint≈(40, 34)) — arm high end

    Chord ``p_in → p_out`` = ``(20, 6)``, length ≈ 20.9 mm,
    ``α = atan2(20, 6) ≈ 73.3°``, ``tan(α) ≈ 3.36``.  Predicted
    realised amplification after 70–90% hinge-compliance reduction:
    **[2.35, 3.02]** (from design sketch §2).

    Edge inventory (7 total):
      Rigid arm halves (2):
        ``arm_in_half`` (p_in_carrier ↔ p_mid_carrier) — genome_active_params=()
        ``arm_out_half`` (p_mid_carrier ↔ p_out_carrier) — genome_active_params=()
      Compliant blades (3):
        ``ground_pivot`` (mount ↔ p_mid_carrier) — rotational; chord ≈ arm dir
        ``axial_slider`` (mount ↔ p_in_carrier) — permits +y; chord ⟂ +y (→ +x)
        ``transverse_slider`` (mount ↔ p_out_carrier) — permits +x; chord ⟂ +x (→ +y)
      Rigid stems (2):
        ``input_stem`` (input ↔ p_in_carrier) — ties input pad to P_in carrier
        ``output_stem`` (p_out_carrier ↔ output) — ties P_out carrier to output
          platform (Day 78 parallel_guide input-pad reachability bug fix, replayed)

    All compliant blades carry
    ``genome_active_params=("blade_thickness_mm", "n_blade_pairs")`` per
    the Day 83 Q49 (b) policy.  All rigid edges carry ``genome_active_params=()``.

    Symmetry: ``None`` — the design requires broken symmetry.  Setting
    ``symmetry="none"`` is the enforcement of the Day 90 / §4 design sketch
    commitment.

    See ``docs/superpowers/specs/2026-05-10-gen3-scott-russell-family-design-sketch.md``
    for full kinematic background, body/edge table, and risk analysis.
    """
    if not spec.motion_transforms:
        raise ValueError(
            "scott_russell requires at least one motion_transform"
        )
    transform = spec.motion_transforms[0]
    if transform.input_dof == transform.output_dof:
        raise NotImplementedError(
            "scott_russell v0 requires perpendicular input/output DOFs "
            f"(textbook geometry); spec uses input_dof="
            f"{transform.input_dof!r} == output_dof={transform.output_dof!r}"
        )

    def _hint(cx: float, cy: float, half: float = 3.0) -> Region:
        return Region(
            x0=cx - half, y0=cy - half,
            x1=cx + half, y1=cy + half,
        )

    # Body region_hints from design sketch §2.
    # Chord p_in → p_out = (20, 6); midpoint at (30, 31).
    # p_in at (20, 28), p_mid at (30, 31), p_out at (40, 34).
    p_in_xy = (20.0, 28.0)
    p_mid_xy = (30.0, 31.0)
    p_out_xy = (40.0, 34.0)

    _RIGID_COUPLER_LOCK: tuple[str, ...] = ()
    _COMPLIANT_BLADE_ACTIVE: tuple[str, ...] = (
        "blade_thickness_mm", "n_blade_pairs",
    )

    bodies = (
        RigidBodyNode("mount", "mount", None),
        RigidBodyNode("input", "input", None),
        RigidBodyNode("output", "output", None),
        RigidBodyNode("p_in_carrier", "carrier", _hint(*p_in_xy)),
        RigidBodyNode("p_mid_carrier", "carrier", _hint(*p_mid_xy)),
        RigidBodyNode("p_out_carrier", "carrier", _hint(*p_out_xy)),
    )

    flexures = (
        # --- Rigid arm halves (genome frozen) ---
        FlexureEdge(
            name="arm_in_half",
            source="p_in_carrier", target="p_mid_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        FlexureEdge(
            name="arm_out_half",
            source="p_mid_carrier", target="p_out_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # --- Compliant blades (2-param genome) ---
        # ground_pivot: grounded rotational pivot at arm midpoint (P_mid).
        # Chord direction ≈ arm direction (20, 6) normalised — designed to
        # carry the large axial reaction from input force as axial compression
        # along its chord while bending.
        FlexureEdge(
            name="ground_pivot",
            source="mount", target="p_mid_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # axial_slider: P_in slider — chord ⟂ axial_axis (+y), so blade
        # bends to permit +y translation of the arm low end.
        FlexureEdge(
            name="axial_slider",
            source="mount", target="p_in_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # transverse_slider: P_out slider — chord ⟂ transverse_axis (+x),
        # so blade bends to permit +x translation of the arm high end.
        FlexureEdge(
            name="transverse_slider",
            source="mount", target="p_out_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_COMPLIANT_BLADE_ACTIVE,
        ),
        # --- Rigid stems (genome frozen) ---
        # input_stem: ties input pad into p_in_carrier so the input passive
        # body is physically coupled to the arm low end (Day 78 reachability fix).
        FlexureEdge(
            name="input_stem",
            source="input", target="p_in_carrier",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
        # output_stem: ties p_out_carrier to the output passive body
        # so the output platform reads the arm high end's transverse motion.
        FlexureEdge(
            name="output_stem",
            source="p_out_carrier", target="output",
            family="parallel_blade",
            params=sample_default_params("parallel_blade"),
            genome_active_params=_RIGID_COUPLER_LOCK,
        ),
    )

    candidate = ArchitectureCandidate(
        family_id=family_id,
        bodies=bodies,
        flexures=flexures,
        symmetry=None,   # Design sketch §4: MUST declare None (no symmetry)
        global_params={},
    )
    validate_candidate(candidate)
    return candidate


def build_composite_candidate(
    family_id: str,
    spec: FlexureProblemSpec | None = None,
) -> ArchitectureCandidate:
    """Construct a composite-family architecture candidate.

    Parameters
    ----------
    family_id
        One of ``COMPOSITE_FAMILIES``.
    spec
        Optional :class:`FlexureProblemSpec`. When provided, lever-
        containing composites use the spec's input passive-body location
        to place the carrier off-axis (Phase H H2 grammar fix). Without a
        spec the function falls back to the pre-fix layout, which the H1
        compiler's degeneracy check will reject for lever families.
    """
    if family_id not in COMPOSITE_FAMILIES:
        raise ValueError(f"unknown composite family '{family_id}'")
    if family_id == "compound_only":
        return _single_stage(family_id, "compound_parallelogram")
    if family_id == "compound_parallelogram":
        # Q-CP-1 Option B (2026-05-14): v0b spec uses named grounded_reaction
        # junctions (junction_left, junction_right). Detect by passive-body
        # name pattern — robust against future v0c/v0d specs that might add
        # other passive bodies.
        if spec is not None and any(
            b.role == "grounded_reaction"
            and b.name in ("junction_left", "junction_right")
            for b in spec.passive_bodies
        ):
            return _build_compound_parallelogram_v0b(family_id, spec)
        # Default: M4.1 single-stage with the standard 3-body layout.
        return _single_stage(family_id, "compound_parallelogram")
    if family_id == "lever_then_compound":
        return _two_stage(family_id, "lever", "compound_parallelogram", spec=spec)
    if family_id == "compound_then_lever":
        return _two_stage(family_id, "compound_parallelogram", "lever", spec=spec)
    if family_id == "lever_then_lever":
        return _two_stage(family_id, "lever", "lever", spec=spec)
    if family_id == "stacked_compound":
        return _two_stage(family_id, "compound_parallelogram", "compound_parallelogram", spec=spec)
    if family_id == "parallel_guide":
        if spec is None:
            raise ValueError("parallel_guide family requires spec for layout")
        return _build_parallel_guide(family_id, spec)
    if family_id == "bridge_amplifier":
        if spec is None:
            raise ValueError("bridge_amplifier family requires spec for layout")
        return _build_bridge_amplifier(family_id, spec)
    if family_id == "bridge_compound":
        if spec is None:
            raise ValueError("bridge_compound family requires spec for layout")
        return _build_bridge_compound_v0(family_id, spec)
    if family_id == "bridge_compound_v1":
        if spec is None:
            raise ValueError("bridge_compound_v1 family requires spec for layout")
        return _build_bridge_compound_v1(family_id, spec)
    if family_id == "scott_russell":
        if spec is None:
            raise ValueError("scott_russell family requires spec for layout")
        return _build_scott_russell(family_id, spec)
    raise ValueError(f"composite family '{family_id}' has no factory")


def swap_primitive_in_slot(
    candidate: ArchitectureCandidate,
    slot_index: int,
    new_family: str,
) -> ArchitectureCandidate:
    """Replace the FlexureEdge at slot_index with a new family.

    Validates that:
    - slot_index is in valid range
    - new_family is compatible with the kinematic role of the old edge

    Raises ValueError if constraints violated.
    """
    if not (0 <= slot_index < len(candidate.flexures)):
        raise ValueError(f"slot_index {slot_index} out of range")
    old_edge = candidate.flexures[slot_index]
    compat = compatible_primitives(old_edge.family)
    if new_family not in compat:
        raise ValueError(
            f"family '{new_family}' incompatible with slot '{old_edge.family}' "
            f"(allowed: {sorted(compat)})"
        )
    new_edge = FlexureEdge(
        name=old_edge.name.replace(old_edge.family, new_family),
        source=old_edge.source,
        target=old_edge.target,
        family=new_family,
        params=sample_default_params(new_family),
    )
    new_flexures = list(candidate.flexures)
    new_flexures[slot_index] = new_edge
    return ArchitectureCandidate(
        family_id=candidate.family_id,
        bodies=candidate.bodies,
        flexures=tuple(new_flexures),
        symmetry=candidate.symmetry,
        global_params=candidate.global_params,
    )
