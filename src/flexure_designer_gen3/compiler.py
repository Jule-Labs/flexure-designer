"""Architecture -> evaluation models compiler.

Outputs:
- CompiledCandidate with MultiPortProblem (linear FEA via Gen 2)
- BeamNetwork (PRBM/triage)
- polish_regions (bounded design regions for local SIMP)
- witness_motion_transforms (intermediate stage motion expectations)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Mapping

from flexure_designer_gen3.architecture import ArchitectureCandidate, FlexureEdge, RigidBodyNode
from flexure_designer_gen3.spec import (
    FlexureProblemSpec,
    MotionTransform,
    PassiveBodySpec,
    Region,
)
from flexure_designer_gen3.triage import BeamNetwork  # circular: see Task 10

if TYPE_CHECKING:
    pass

_log = logging.getLogger(__name__)


class CompilationError(Exception):
    """Raised when an architecture candidate cannot be compiled."""


@dataclass(frozen=True)
class CompiledCandidate:
    spec: FlexureProblemSpec
    candidate: ArchitectureCandidate
    multi_port_problem: object  # Gen 2 MultiPortProblem (typed loosely to avoid import cost in tests)
    beam_network: BeamNetwork
    polish_regions: tuple[Region, ...]
    witness_motion_transforms: tuple[MotionTransform, ...]
    metadata: dict = field(default_factory=dict)


def _regions_overlap(a: Region, b: Region) -> bool:
    return not (a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0)


def _allocate_body_region(body: RigidBodyNode, spec: FlexureProblemSpec) -> Region:
    """Use region_hint if provided; otherwise fall back to passive_bodies/mount lookup.

    Carrier bodies without a spec entry receive an auto-allocated region in
    the middle third of the domain (a coarse placeholder until Task 8 adds
    proper geometry layout).
    """
    if body.region_hint is not None:
        return body.region_hint
    if body.role == "mount" and spec.mounts:
        return spec.mounts[0]
    for passive in spec.passive_bodies:
        if passive.role == body.role and passive.name == body.name:
            return passive.region
    # Carrier and grounded_reaction bodies not in the spec get a default mid-domain strip.
    if body.role in ("carrier", "grounded_reaction", "input"):
        w = spec.domain_width_mm
        h = spec.domain_height_mm
        return Region(
            x0=w * 0.1,
            y0=h * 0.35,
            x1=w * 0.9,
            y1=h * 0.65,
        )
    raise CompilationError(
        f"body '{body.name}' role={body.role} has no region_hint and no spec match"
    )


def _regenerate_lever_dependent_region_hints(
    candidate: ArchitectureCandidate,
    spec: FlexureProblemSpec,
) -> ArchitectureCandidate:
    """Return a candidate whose lever-dependent body region_hints are
    derived from the CURRENT genome parameters.

    Phase H P1 #1 fix: search-side mutations to ``input_arm_mm`` /
    ``output_arm_mm`` must not be paired with a seed-time carrier hint.
    Without this regeneration, mutated levers compile to bodies whose
    centroid distance disagrees with the parameter arm sum, and the H1
    nonlinear compiler raises ``LeverGeometryMismatch`` for bookkeeping
    reasons unrelated to the architecture itself.

    Behaviour:

    - For each lever edge whose ``source`` is the spec's input passive body
      (i.e., the load-port-driven side), the ``target`` body's region_hint
      is recomputed via :func:`flexure_designer_gen3.families._lever_carrier_region_hint`.
    - For each lever edge whose ``target`` is a carrier body without a
      direct spec passive entry, the same recomputation applies.
    - All other bodies are left untouched.

    If no lever edges exist or no recomputation succeeds, the input
    candidate is returned unchanged.
    """
    # Late import to avoid a circular module load (families imports
    # compiler indirectly via schemas/architecture).
    from flexure_designer_gen3.families import (
        _lever_carrier_region_hint,
        _stage_b_carrier_region_hint_from_output,
        _stage_b_target_region_hint_from_carrier,
    )

    # Collect spec passive body roles for quick lookup.
    spec_passive_roles: dict[str, str] = {b.name: b.role for b in spec.passive_bodies}
    spec_passive_names: set[str] = set(spec_passive_roles.keys())

    new_bodies = list(candidate.bodies)
    changed = False

    # ---- Stage-A lever regeneration ---------------------------------------
    # Find lever edges whose source is the spec input — the canonical
    # "stage A" pattern from lever_then_compound. The carrier (target) hint
    # is recomputed from current input_arm/output_arm so search-mutated
    # arm parameters stay synchronised with the carrier centroid.
    for edge in candidate.flexures:
        if edge.family != "lever":
            continue
        if spec_passive_roles.get(edge.source) != "input":
            continue
        if edge.target in spec_passive_names:
            continue
        new_hint = _lever_carrier_region_hint(spec, edge.params)
        if new_hint is None:
            continue
        for i, body in enumerate(new_bodies):
            if body.name == edge.target:
                if body.region_hint == new_hint:
                    break
                new_bodies[i] = RigidBodyNode(
                    name=body.name,
                    role=body.role,
                    region_hint=new_hint,
                )
                changed = True
                break

    # ---- Stage-B lever regeneration (compound_then_lever pattern) ---------
    # Lever edge whose target IS the spec output platform: place the SOURCE
    # body (the carrier) off-axis from the output centroid by the lever arm
    # sum. This is task #214's compound_then_lever case — and any other
    # composite where the lever runs <intermediate> -> spec_output.
    for edge in candidate.flexures:
        if edge.family != "lever":
            continue
        if spec_passive_roles.get(edge.target) != "output":
            continue
        if edge.source in spec_passive_names:
            continue
        new_hint = _stage_b_carrier_region_hint_from_output(spec, edge.params)
        if new_hint is None:
            continue
        for i, body in enumerate(new_bodies):
            if body.name == edge.source:
                if body.region_hint == new_hint:
                    break
                new_bodies[i] = RigidBodyNode(
                    name=body.name,
                    role=body.role,
                    region_hint=new_hint,
                )
                changed = True
                break

    # ---- Stage-B lever regeneration (lever_then_lever pattern) ------------
    # Lever edge whose source is a non-spec body (carrier) AND whose target
    # is also a non-spec body (intermediate stage_b_output): place the
    # target on a circle of radius arm_sum around the (already-regenerated)
    # source carrier. Run AFTER the stage-A pass so we use the fresh
    # carrier position.
    for edge in candidate.flexures:
        if edge.family != "lever":
            continue
        if spec_passive_roles.get(edge.source) == "input":
            continue  # stage-A pattern; already handled
        if spec_passive_roles.get(edge.target) == "output":
            continue  # compound_then_lever pattern; already handled
        if edge.source in spec_passive_names or edge.target in spec_passive_names:
            continue  # only intermediate-to-intermediate stage-B chains
        # Need a current source region (carrier) to project from. It may
        # have been updated by the stage-A pass above.
        source_body = next(
            (b for b in new_bodies if b.name == edge.source), None
        )
        if source_body is None or source_body.region_hint is None:
            continue
        new_hint = _stage_b_target_region_hint_from_carrier(
            spec, source_body.region_hint, edge.params
        )
        if new_hint is None:
            continue
        for i, body in enumerate(new_bodies):
            if body.name == edge.target:
                if body.region_hint == new_hint:
                    break
                new_bodies[i] = RigidBodyNode(
                    name=body.name,
                    role=body.role,
                    region_hint=new_hint,
                )
                changed = True
                break

    if not changed:
        return candidate
    return ArchitectureCandidate(
        family_id=candidate.family_id,
        bodies=tuple(new_bodies),
        flexures=candidate.flexures,
        symmetry=candidate.symmetry,
        global_params=candidate.global_params,
    )


def _check_no_overlap(regions_by_body: dict[str, Region]) -> None:
    items = list(regions_by_body.items())
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            name_a, r_a = items[i]
            name_b, r_b = items[j]
            if _regions_overlap(r_a, r_b):
                raise CompilationError(
                    f"bodies '{name_a}' and '{name_b}' overlap in geometry"
                )


def _emit_witness_transforms(
    candidate: ArchitectureCandidate,
    spec: FlexureProblemSpec,
) -> tuple[MotionTransform, ...]:
    """For composite candidates, emit per-stage MotionTransforms.

    Pattern: for each FlexureEdge whose source/target are both passive,
    emit a transform from source -> target with a per-stage ratio drawn
    from the global_params reduction_split.

    **Family-aware witness sign semantics** (Phase H follow-up,
    2026-05-08 H6 corrected reviewer packet, Finding 1): the per-stage
    witness ``sign`` is read from
    :data:`flexure_designer_gen3.families.COMPOSITE_WITNESS_SIGNS` keyed
    on the candidate's ``family_id`` and the edge name. Stages whose
    family kinematics legitimately invert direction (e.g. lever stages
    in ``lever_then_compound``, ``compound_then_lever``,
    ``lever_then_lever``; the compound stage as configured in
    ``lever_then_compound``) carry ``sign="opposite"``; translational
    stages and rigid couplers carry ``sign="same"``.

    Edges absent from the family's table (e.g. ``mount_anchor``) are
    skipped entirely — they are kinematic plumbing, not part of the
    user-facing input → output chain. This matches the pre-fix
    behaviour of filtering out mount edges and is a stricter form of
    that filter (any non-declared edge is excluded, not only
    mount-touching edges).
    """
    if not spec.motion_transforms:
        return ()
    # Late import to avoid a circular load (families imports
    # compiler indirectly via schemas/architecture).
    from flexure_designer_gen3.families import COMPOSITE_WITNESS_SIGNS

    top = spec.motion_transforms[0]
    family_signs: Mapping[str, str] = COMPOSITE_WITNESS_SIGNS.get(
        candidate.family_id, {}
    )

    # Stages: every flexure edge whose name is registered as a witness
    # in the family's per-edge sign table. Edges outside the table
    # (e.g. ``mount_anchor``) are not part of the witness chain.
    stages = [edge for edge in candidate.flexures if edge.name in family_signs]
    if len(stages) <= 1:
        return ()

    # Split ratio geometrically: ratio**1/n per stage.
    n_stages = len(stages)
    per_stage = top.ratio_input_to_output ** (1.0 / n_stages)

    transforms: list[MotionTransform] = []
    for edge in stages:
        sign_label = family_signs[edge.name]
        transforms.append(
            MotionTransform(
                input_port=edge.source,
                input_dof=top.input_dof,
                output_port=edge.target,
                output_dof=top.output_dof,
                ratio_input_to_output=per_stage,
                sign=sign_label,
                tolerance_pct=top.tolerance_pct + 5.0,  # looser per-stage
            )
        )
    return tuple(transforms)


def compile_candidate(
    spec: FlexureProblemSpec,
    candidate: ArchitectureCandidate,
) -> CompiledCandidate:
    """Compile an architecture candidate into evaluation models.

    Phase 7 covers the skeleton: body region allocation + overlap checks
    + witness emission. Phase 8 (Task 8) completes the worked example
    for lever_then_compound including MultiPortProblem construction.

    Phase H P1 #1 fix (2026-05-07 reviewer packet): for any candidate whose
    flexure graph contains a ``lever`` edge, the carrier (or other lever-
    dependent body) ``region_hint`` is recomputed from the CURRENT genome
    parameters before region allocation. This keeps the body layout
    synchronised with mutated ``input_arm_mm`` / ``output_arm_mm`` values
    so search-mutated genomes remain geometry-consistent at H1 time.
    """
    # Lever-aware layout regeneration: any time we compile we re-derive the
    # carrier region from the current genome's lever parameters, replacing
    # any seed-time region_hint with one that matches the new arm sum. The
    # seed-time hint was ONE valid layout for the seed parameters; once the
    # search mutates the arms, the seed-time hint becomes stale.
    candidate = _regenerate_lever_dependent_region_hints(candidate, spec)

    # Allocate regions for all bodies
    regions_by_body: dict[str, Region] = {}
    for body in candidate.bodies:
        regions_by_body[body.name] = _allocate_body_region(body, spec)
    _check_no_overlap(regions_by_body)

    # Domain bounds check
    for name, region in regions_by_body.items():
        if (region.x0 < 0 or region.y0 < 0 or
                region.x1 > spec.domain_width_mm or
                region.y1 > spec.domain_height_mm):
            raise CompilationError(
                f"body '{name}' region={region} extends outside domain "
                f"({spec.domain_width_mm} x {spec.domain_height_mm})"
            )

    # Fabrication floor check on flexure thickness/width parameters
    floor = spec.fabrication.min_feature_mm
    for edge in candidate.flexures:
        for key, value in edge.params.items():
            if "thickness" in key and value < floor:
                raise CompilationError(
                    f"edge '{edge.name}' {key}={value} below min_feature_mm={floor}"
                )

    # Build polish regions: one per flexure edge, sized as the bounding box
    # between source and target bodies (minus the bodies themselves).
    polish_regions: list[Region] = []
    for edge in candidate.flexures:
        src = regions_by_body[edge.source]
        dst = regions_by_body[edge.target]
        polish = Region(
            x0=min(src.x0, dst.x0),
            y0=min(src.y1, dst.y1),  # above source, below target
            x1=max(src.x1, dst.x1),
            y1=max(src.y0, dst.y0),
        )
        if polish.x1 <= polish.x0 or polish.y1 <= polish.y0:
            # bodies are side-by-side or weird ordering; let Task 8 handle these cases
            continue
        polish_regions.append(polish)

    witness = _emit_witness_transforms(candidate, spec)

    # Multi-port problem + beam network are stubbed out in this task;
    # Task 8 implements them in full for the worked example.
    from flexure_designer_gen3.triage import build_beam_network_stub

    beam_network = build_beam_network_stub(candidate, regions_by_body)
    multi_port_problem = _build_multiport_stub(spec, candidate, regions_by_body, polish_regions)

    metadata = {"compiler_phase": "param_sensitive_v1"}

    # ---- Lever provenance (Phase H H2 grammar fix) ------------------------
    # The H2 reviewer packet (2026-05-07) requires every compiled lever-
    # containing candidate to publish its perpendicular moment arms and
    # geometric arm ratio so the search/triage and the H2 magnitude gate can
    # detect colinear (degenerate) geometry. The fields below derive purely
    # from spec + candidate parameters + body region centroids; they do NOT
    # require the H1 NonlinearModel to be compiled first.
    lever_provenance = _emit_lever_provenance(candidate, regions_by_body, spec)
    if lever_provenance:
        first = lever_provenance[0]
        metadata["lever_input_moment_arm_mm"] = first["lever_input_moment_arm_mm"]
        metadata["lever_output_moment_arm_mm"] = first["lever_output_moment_arm_mm"]
        metadata["lever_geometric_ratio"] = first["lever_geometric_ratio"]
        metadata["lever_provenance"] = lever_provenance

        # Stage-B lever fields + overall composite geometric ratio.
        # Identify stage-B as either the second lever in the provenance list
        # (lever_then_lever) or the first (and only) lever when its source
        # is NOT the spec input passive body — i.e., compound_then_lever's
        # carrier -> output stage. The composite ratio is the product of
        # all lever stages' ratios; for single-lever composites it equals
        # the only lever's ratio.
        spec_passive_roles = {b.name: b.role for b in spec.passive_bodies}
        stage_a_prov = None
        stage_b_prov = None
        for p in lever_provenance:
            edge_name = p["edge"]
            edge_obj = next(
                (e for e in candidate.flexures if e.name == edge_name),
                None,
            )
            if edge_obj is None:
                continue
            if spec_passive_roles.get(edge_obj.source) == "input":
                stage_a_prov = p
            else:
                stage_b_prov = p
        # Fallback: lever_then_lever may use edge name conventions instead.
        if stage_b_prov is None:
            for p in lever_provenance:
                if "stage_b" in p["edge"]:
                    stage_b_prov = p
                    break
        if stage_a_prov is None:
            for p in lever_provenance:
                if "stage_a" in p["edge"]:
                    stage_a_prov = p
                    break

        if stage_b_prov is not None:
            metadata["lever_b_input_moment_arm_mm"] = stage_b_prov[
                "lever_input_moment_arm_mm"
            ]
            metadata["lever_b_output_moment_arm_mm"] = stage_b_prov[
                "lever_output_moment_arm_mm"
            ]
            metadata["lever_b_geometric_ratio"] = stage_b_prov[
                "lever_geometric_ratio"
            ]

        composite = 1.0
        for p in lever_provenance:
            composite *= float(p["lever_geometric_ratio"])
        metadata["composite_geometric_ratio"] = composite

    return CompiledCandidate(
        spec=spec,
        candidate=candidate,
        multi_port_problem=multi_port_problem,
        beam_network=beam_network,
        polish_regions=tuple(polish_regions),
        witness_motion_transforms=witness,
        metadata=metadata,
    )


def _emit_lever_provenance(
    candidate: ArchitectureCandidate,
    regions_by_body: dict[str, Region],
    spec: FlexureProblemSpec,
) -> list[dict]:
    """Return one provenance dict per lever edge in the candidate.

    Each dict carries:

    - ``edge``: the FlexureEdge name.
    - ``lever_input_moment_arm_mm``: perpendicular distance from the source
      centroid to the proportionally-placed pivot, perpendicular to the
      dominant load axis.
    - ``lever_output_moment_arm_mm``: perpendicular distance from the pivot
      to the target centroid.
    - ``lever_geometric_ratio``: ``output_arm_mm / input_arm_mm``.
    - ``pivot_x_mm``, ``pivot_y_mm``: the pivot location used by H1.
    - ``load_axis``: the dominant load DOF (``"x"`` or ``"y"``) used to
      compute the perpendicular component.
    """
    out: list[dict] = []
    load_axis = _dominant_load_axis(spec)
    for edge in candidate.flexures:
        if edge.family != "lever":
            continue
        if edge.source not in regions_by_body or edge.target not in regions_by_body:
            continue
        params = edge.params
        input_arm = float(params.get("input_arm_mm", 0.0))
        output_arm = float(params.get("output_arm_mm", 0.0))
        if input_arm <= 0 or output_arm <= 0:
            continue
        src = regions_by_body[edge.source]
        dst = regions_by_body[edge.target]
        sx, sy = 0.5 * (src.x0 + src.x1), 0.5 * (src.y0 + src.y1)
        dx, dy = 0.5 * (dst.x0 + dst.x1), 0.5 * (dst.y0 + dst.y1)
        arm_total = input_arm + output_arm
        t_frac = input_arm / arm_total
        px = sx + t_frac * (dx - sx)
        py = sy + t_frac * (dy - sy)
        if load_axis == "y":
            arm_in_perp = abs(sx - px)
            arm_out_perp = abs(px - dx)
        else:
            arm_in_perp = abs(sy - py)
            arm_out_perp = abs(py - dy)
        out.append({
            "edge": edge.name,
            "lever_input_moment_arm_mm": float(arm_in_perp),
            "lever_output_moment_arm_mm": float(arm_out_perp),
            "lever_geometric_ratio": float(output_arm / input_arm),
            "pivot_x_mm": float(px),
            "pivot_y_mm": float(py),
            "load_axis": load_axis,
        })
    return out


def _dominant_load_axis(spec: FlexureProblemSpec) -> str:
    """Return the dominant load DOF (``"x"`` or ``"y"``) for the spec.

    Mirrors :func:`flexure_designer_gen3.nonlinear_compiler._dominant_load_axis`
    so the candidate's metadata and the H1 compiler agree.
    """
    if not spec.load_cases or not spec.load_cases[0].forces:
        return "y"
    by_dof = {"x": 0.0, "y": 0.0}
    for _port, dof, force_n in spec.load_cases[0].forces:
        by_dof[dof] = by_dof.get(dof, 0.0) + abs(force_n)
    return "x" if by_dof["x"] > by_dof["y"] else "y"


def _emit_compound_parallelogram_voids(
    edge: FlexureEdge,
    regions_by_body: dict[str, Region],
    fab_min: float,
):
    """Emit void keepouts and a carrier strip for a compound_parallelogram edge.

    The compound parallelogram pattern places two stages of thin vertical blades
    separated by a rigid intermediate carrier band.  Between consecutive blades
    the material is void so SIMP must build flexure paths around them.

    Parameters
    ----------
    edge:
        The FlexureEdge with family=="compound_parallelogram".
    regions_by_body:
        Mapping from body name -> Gen 3 Region (x0/y0/x1/y1).
    fab_min:
        Minimum feature size (mm).  Used as a numerical guard.

    Returns
    -------
    voids : list of Gen2Region
        Void keepout regions to add to fixed_void_regions.
    carriers : list of Gen2Region
        Rigid carrier strip region(s) to add to passive_solid_regions.
    notes : list of str
        Human-readable diagnostic notes (emitted when geometry is degenerate).
    """
    from flexure_designer_next.problem import Region as Gen2Region

    voids: list = []
    carriers: list = []
    notes: list[str] = []

    src_region = regions_by_body[edge.source]  # body A (below)
    dst_region = regions_by_body[edge.target]  # body B (above)

    y_bottom = src_region.y1   # top of source body
    y_top = dst_region.y0      # bottom of target body
    total_span = y_top - y_bottom

    if total_span <= 0.0:
        notes.append(
            f"edge '{edge.name}': source body top ({y_bottom}) >= target body bottom ({y_top}); "
            "skipping void emission"
        )
        return voids, carriers, notes

    params = edge.params
    carrier_height = float(params["carrier_height_mm"])
    n_blades = int(round(float(params["n_blade_pairs"])))
    blade_thickness = float(params["blade_thickness_mm"])

    # Each blade stage gets half the span minus the carrier.
    stage_height = (total_span - carrier_height) / 2.0
    if stage_height <= 0.0:
        notes.append(
            f"edge '{edge.name}': carrier_height ({carrier_height} mm) leaves no room for blade "
            f"stages (total_span={total_span} mm); skipping void emission"
        )
        return voids, carriers, notes

    # Carrier strip y extents (sits at the midpoint between source and target).
    carrier_y0 = y_bottom + stage_height
    carrier_y1 = carrier_y0 + carrier_height

    # Carrier strip x extents: overlap of source and target x ranges.
    domain_x_left = max(src_region.x0, dst_region.x0)
    domain_x_right = min(src_region.x1, dst_region.x1)
    edge_width = domain_x_right - domain_x_left

    if edge_width <= 0.0:
        notes.append(
            f"edge '{edge.name}': source and target bodies do not overlap in x; "
            "skipping void emission"
        )
        return voids, carriers, notes

    # Emit carrier strip as a passive solid.
    carriers.append(
        Gen2Region(
            x_min_mm=domain_x_left,
            y_min_mm=carrier_y0,
            x_max_mm=domain_x_right,
            y_max_mm=carrier_y1,
        )
    )

    # Compute void slot width.
    total_blade_thickness = n_blades * blade_thickness
    total_void_width = edge_width - total_blade_thickness

    if total_void_width <= 0.0:
        notes.append(
            f"edge '{edge.name}': blades too thick to fit "
            f"({n_blades} x {blade_thickness} mm > {edge_width} mm domain width); "
            "skipping void emission, using uniform domain"
        )
        return voids, carriers, notes

    void_width = total_void_width / (n_blades + 1)

    if void_width < fab_min:
        notes.append(
            f"edge '{edge.name}': computed void width {void_width:.3f} mm < fab floor "
            f"{fab_min} mm; voids will be narrow but are still emitted"
        )

    # Stage y-bands: lower stage and upper stage.
    stage_bands = [
        (y_bottom, carrier_y0),   # lower stage: source top -> carrier bottom
        (carrier_y1, y_top),       # upper stage: carrier top -> target bottom
    ]

    for i in range(n_blades + 1):
        void_x0 = domain_x_left + i * (void_width + blade_thickness)
        void_x1 = void_x0 + void_width
        if void_x1 <= void_x0:
            continue  # numerical guard
        for stage_y0, stage_y1 in stage_bands:
            if stage_y1 <= stage_y0:
                continue  # degenerate stage
            voids.append(
                Gen2Region(
                    x_min_mm=void_x0,
                    y_min_mm=stage_y0,
                    x_max_mm=void_x1,
                    y_max_mm=stage_y1,
                )
            )

    return voids, carriers, notes


def _emit_lever_voids(
    edge: FlexureEdge,
    regions_by_body: dict[str, Region],
    mount_region: Region,
    fab_min: float,
):
    """Emit void keepouts and a mount stub for a lever edge.

    The lever flexure places a horizontal arm between source (input) and
    target (carrier) bodies.  A notched fulcrum along the arm acts as the
    pivot; a vertical mount stub connects the fulcrum to the mount band so
    the pivot is grounded.

    Parameters
    ----------
    edge:
        The FlexureEdge with family=="lever".
    regions_by_body:
        Mapping from body name -> Gen 3 Region (x0/y0/x1/y1).
    mount_region:
        The mount body's region (used to anchor the mount stub).
    fab_min:
        Minimum feature size (mm).  Used as a numerical guard.

    Returns
    -------
    voids : list of Gen2Region
        Void keepout regions to add to fixed_void_regions.
    stubs : list of Gen2Region
        Mount-stub passive solid region(s) to add to passive_solid_regions.
    notes : list of str
        Human-readable diagnostic notes (emitted when geometry is degenerate).
    """
    from flexure_designer_next.problem import Region as Gen2Region

    voids: list = []
    stubs: list = []
    notes: list[str] = []

    src_region = regions_by_body[edge.source]  # input body (below)
    dst_region = regions_by_body[edge.target]  # carrier body (above)

    params = edge.params
    lever_thickness = float(params["lever_thickness_mm"])
    pivot_thickness = float(params["pivot_thickness_mm"])
    input_arm = float(params["input_arm_mm"])
    output_arm = float(params["output_arm_mm"])

    # Fabrication floor guards
    if pivot_thickness < fab_min:
        notes.append(
            f"edge '{edge.name}': pivot_thickness_mm ({pivot_thickness}) < fab_min "
            f"({fab_min}); skipping lever void emission"
        )
        return voids, stubs, notes
    if lever_thickness < 2.0 * fab_min:
        notes.append(
            f"edge '{edge.name}': lever_thickness_mm ({lever_thickness}) < 2 * fab_min "
            f"({fab_min}); skipping lever void emission"
        )
        return voids, stubs, notes

    # x-overlap of source and target bodies
    x_left = max(src_region.x0, dst_region.x0)
    x_right = min(src_region.x1, dst_region.x1)
    if x_right <= x_left:
        notes.append(
            f"edge '{edge.name}': source and target bodies do not overlap in x "
            f"(x_left={x_left}, x_right={x_right}); skipping lever void emission"
        )
        return voids, stubs, notes

    arm_length = x_right - x_left

    # Arm centerline y: midpoint of the gap between source top and target bottom
    y_bottom_gap = src_region.y1   # top of source body
    y_top_gap = dst_region.y0      # bottom of target body
    if y_top_gap <= y_bottom_gap:
        notes.append(
            f"edge '{edge.name}': source body top ({y_bottom_gap}) >= target body bottom "
            f"({y_top_gap}); skipping lever void emission"
        )
        return voids, stubs, notes

    y_arm = 0.5 * (y_bottom_gap + y_top_gap)
    arm_y0 = y_arm - lever_thickness / 2.0
    arm_y1 = y_arm + lever_thickness / 2.0

    # Scale arm lengths to fit if necessary (preserve ratio)
    total_arm = input_arm + output_arm
    if total_arm > arm_length:
        scale = arm_length / total_arm
        input_arm = input_arm * scale
        output_arm = output_arm * scale

    # Convention: input side is left (toward source body centroid),
    # output side is right (toward target body centroid).
    # Source centroid x vs target centroid x to decide mirroring.
    src_cx = 0.5 * (src_region.x0 + src_region.x1)
    dst_cx = 0.5 * (dst_region.x0 + dst_region.x1)
    if src_cx > dst_cx:
        # Source is to the right; mirror: output side is left, input side right
        fulcrum_x = x_left + output_arm
    else:
        fulcrum_x = x_left + input_arm

    # Sanity check: fulcrum must lie within the arm span
    if not (x_left < fulcrum_x < x_right):
        notes.append(
            f"edge '{edge.name}': fulcrum_x={fulcrum_x:.3f} outside arm span "
            f"[{x_left}, {x_right}]; skipping lever void emission"
        )
        return voids, stubs, notes

    # --- Void 1: upper void above the arm ---
    upper_void_y0 = arm_y1
    upper_void_y1 = y_top_gap
    if upper_void_y1 > upper_void_y0:
        voids.append(
            Gen2Region(
                x_min_mm=x_left,
                y_min_mm=upper_void_y0,
                x_max_mm=x_right,
                y_max_mm=upper_void_y1,
            )
        )

    # --- Voids 2a/2b: lower void below the arm, split by the mount stub ---
    # Mount stub occupies x in [fulcrum_x - pivot_thickness/2, fulcrum_x + pivot_thickness/2]
    # Use a small buffer (0.5 mm) to avoid numerical overlap with stub.
    stub_half = pivot_thickness / 2.0
    stub_buffer = 0.5
    lower_void_y0 = y_bottom_gap
    lower_void_y1 = arm_y0

    if lower_void_y1 > lower_void_y0:
        left_piece_x1 = fulcrum_x - stub_half - stub_buffer
        right_piece_x0 = fulcrum_x + stub_half + stub_buffer

        # Left piece
        if left_piece_x1 > x_left:
            voids.append(
                Gen2Region(
                    x_min_mm=x_left,
                    y_min_mm=lower_void_y0,
                    x_max_mm=left_piece_x1,
                    y_max_mm=lower_void_y1,
                )
            )

        # Right piece
        if right_piece_x0 < x_right:
            voids.append(
                Gen2Region(
                    x_min_mm=right_piece_x0,
                    y_min_mm=lower_void_y0,
                    x_max_mm=x_right,
                    y_max_mm=lower_void_y1,
                )
            )

    # --- Voids 3a/3b: pivot notch voids that intrude into the arm ---
    # These carve 60% of the arm's height (leaving 40% as the pivot strip),
    # centered vertically, on either side of the fulcrum up to ±pivot_thickness/2.
    notch_height = lever_thickness * 0.6
    notch_y0 = y_arm - notch_height / 2.0
    notch_y1 = y_arm + notch_height / 2.0

    # Left notch: from x_left to fulcrum_x - pivot_thickness/2
    left_notch_x1 = fulcrum_x - stub_half
    if left_notch_x1 > x_left and notch_y1 > notch_y0:
        voids.append(
            Gen2Region(
                x_min_mm=x_left,
                y_min_mm=notch_y0,
                x_max_mm=left_notch_x1,
                y_max_mm=notch_y1,
            )
        )

    # Right notch: from fulcrum_x + pivot_thickness/2 to x_right
    right_notch_x0 = fulcrum_x + stub_half
    if right_notch_x0 < x_right and notch_y1 > notch_y0:
        voids.append(
            Gen2Region(
                x_min_mm=right_notch_x0,
                y_min_mm=notch_y0,
                x_max_mm=x_right,
                y_max_mm=notch_y1,
            )
        )

    # --- Passive solid: mount stub ---
    # Vertical strip connecting fulcrum to mount band
    stub_x0 = fulcrum_x - stub_half
    stub_x1 = fulcrum_x + stub_half
    stub_y0 = mount_region.y1   # top of mount band
    stub_y1 = arm_y0            # bottom of arm

    if stub_y1 > stub_y0 and stub_x1 > stub_x0:
        stubs.append(
            Gen2Region(
                x_min_mm=stub_x0,
                y_min_mm=stub_y0,
                x_max_mm=stub_x1,
                y_max_mm=stub_y1,
            )
        )
    elif stub_y1 <= stub_y0:
        notes.append(
            f"edge '{edge.name}': mount stub has zero/negative height "
            f"(stub_y0={stub_y0:.3f}, stub_y1={stub_y1:.3f}); stub not emitted"
        )

    return voids, stubs, notes


def _build_multiport_stub(
    spec: FlexureProblemSpec,
    candidate: ArchitectureCandidate,
    regions_by_body: dict[str, Region],
    polish_regions: list[Region],
):
    """Build a real Gen 2 MultiPortProblem from the compiled architecture.

    Replaces the Task 7 stub. Converts Gen 3 Region (x0/y0/x1/y1) to
    Gen 2 Region (x_min_mm/y_min_mm/x_max_mm/y_max_mm), creates Ports,
    LoadCase, Measurements, and ObjectiveTerms from the spec, and assembles
    a MultiPortProblem ready for compute_loss.
    """
    from flexure_designer_next.experiments import aluminum_6061_t6
    from flexure_designer_next.multi_port_problem import (
        AppliedForce,
        LoadCase,
        Measurement,
        MultiPortProblem,
        ObjectiveTerm,
    )
    from flexure_designer_next.problem import Port as Gen2Port
    from flexure_designer_next.problem import Region as Gen2Region

    def to_gen2(r: Region) -> Gen2Region:
        return Gen2Region(
            x_min_mm=r.x0,
            y_min_mm=r.y0,
            x_max_mm=r.x1,
            y_max_mm=r.y1,
        )

    # Fixed solid regions come from spec mounts
    fixed_solid_regions = tuple(to_gen2(m) for m in spec.mounts)

    # Passive solid regions + ports from non-mount bodies
    passive_solid_regions: list[Gen2Region] = []
    ports: list[Gen2Port] = []
    output_body_name: str = "output"

    # Collect which dofs are needed for each body based on motion_transforms.
    # Any body that is an input_port or output_port of a MotionTransform needs
    # a port registered for each dof it participates in.  The y-dof port is
    # always registered for every non-mount body (it carries the primary stroke
    # measurement).  An x-dof port is registered when:
    #   (a) the body is the output body (cross-coupling measurement), OR
    #   (b) the body appears as an input/output endpoint for an x-dof transform.
    body_needs_x_port: set[str] = set()
    for mt in spec.motion_transforms:
        if mt.input_dof == "x":
            body_needs_x_port.add(mt.input_port)
        if mt.output_dof == "x":
            body_needs_x_port.add(mt.output_port)

    for body in candidate.bodies:
        if body.role == "mount":
            continue
        gen2_region = to_gen2(regions_by_body[body.name])
        passive_solid_regions.append(gen2_region)
        # Primary y-dof port named after the body
        ports.append(Gen2Port(name=body.name, region=gen2_region, dof="y"))
        if body.role == "output":
            output_body_name = body.name
            # Additional x-dof port for cross-coupling measurement (always)
            ports.append(
                Gen2Port(name=f"{body.name}_x", region=gen2_region, dof="x")
            )
        elif body.name in body_needs_x_port:
            # Non-output body needs x-dof port for a multi-DOF transform.
            ports.append(
                Gen2Port(name=f"{body.name}_x", region=gen2_region, dof="x")
            )

    # --- compound_parallelogram void emission ---
    # For each CP edge, emit blade-slot voids (fixed_void_regions) and a
    # per-edge carrier strip (passive_solid_regions).
    fixed_void_regions: list[Gen2Region] = []
    fab_min = spec.fabrication.min_feature_mm
    compiler_notes: list[str] = []

    for edge in candidate.flexures:
        if edge.family != "compound_parallelogram":
            continue
        # Both source and target must exist in the region map.
        if edge.source not in regions_by_body or edge.target not in regions_by_body:
            continue
        edge_voids, edge_carriers, edge_notes = _emit_compound_parallelogram_voids(
            edge, regions_by_body, fab_min
        )
        fixed_void_regions.extend(edge_voids)
        passive_solid_regions.extend(edge_carriers)
        compiler_notes.extend(edge_notes)

    # --- lever void emission ---
    # For each lever edge, emit arm-clearance voids (fixed_void_regions) and a
    # pivot mount-stub (passive_solid_regions).
    mount_region: Region | None = None
    for body in candidate.bodies:
        if body.role == "mount":
            mount_region = regions_by_body[body.name]
            break

    if mount_region is not None:
        for edge in candidate.flexures:
            if edge.family != "lever":
                continue
            if edge.source not in regions_by_body or edge.target not in regions_by_body:
                continue
            edge_voids, edge_stubs, edge_notes = _emit_lever_voids(
                edge, regions_by_body, mount_region, fab_min
            )
            fixed_void_regions.extend(edge_voids)
            passive_solid_regions.extend(edge_stubs)
            compiler_notes.extend(edge_notes)

    if compiler_notes:
        for note in compiler_notes:
            _log.debug("compiler: %s", note)

    # Load case from first spec load case
    lc_spec = spec.load_cases[0] if spec.load_cases else None
    applied_forces: list[AppliedForce] = []
    lc_name = "prod"
    if lc_spec is not None:
        lc_name = lc_spec.name
        for port_name, dof, force_n in lc_spec.forces:
            applied_forces.append(
                AppliedForce(port=port_name, dof=dof, force_n=force_n)
            )
    load_case = LoadCase(name=lc_name, applied_forces=tuple(applied_forces))

    # Compute witness transforms here so we can inspect transform endpoints.
    # (witness is also computed after this function returns, but we need it now
    # to decide which extra measurements to add.)
    witness_for_meas = _emit_witness_transforms(candidate, spec)

    # Collect all body names that participate in any transform endpoint
    # (top-level spec transforms + witness transforms).
    transform_body_names: set[str] = set()
    for mt in list(spec.motion_transforms) + list(witness_for_meas):
        transform_body_names.add(mt.input_port)
        transform_body_names.add(mt.output_port)

    # Measurements: y-mean, x-mean, tilt_T on the output body
    out = output_body_name
    measurements_list: list[Measurement] = [
        Measurement(
            name="output_y_mean",
            load_case=lc_name,
            port=out,
            dof="y",
            kind="mean",
        ),
        Measurement(
            name="output_x_mean",
            load_case=lc_name,
            port=f"{out}_x",
            dof="x",
            kind="mean",
        ),
        Measurement(
            name="output_tilt_T",
            load_case=lc_name,
            port=out,
            dof="y",
            kind="tilt_T",
        ),
    ]

    # Add y-mean (and where needed x-mean) measurements for every non-output
    # body that participates in a transform endpoint and has a port registered
    # in this problem.
    #
    # Day 91: we now also register x-mean measurements for bodies that appear
    # as an x-dof endpoint in any motion_transform.  The corresponding x-dof
    # port was already registered above (body_needs_x_port).  Without this,
    # the compiler would silently skip transform_ratio_band terms for x-dof
    # transforms (the "silent skip" path at compiler.py:1115-1123).
    registered_port_names: set[str] = {p.name for p in ports}
    existing_meas_names: set[str] = {m.name for m in measurements_list}
    for body_name in sorted(transform_body_names):
        if body_name == out:
            continue  # output_y_mean (and output_x_mean) already added above
        meas_name = f"{body_name}_y_mean"
        if meas_name not in existing_meas_names:
            if body_name in registered_port_names:
                measurements_list.append(
                    Measurement(
                        name=meas_name,
                        load_case=lc_name,
                        port=body_name,
                        dof="y",
                        kind="mean",
                    )
                )
                existing_meas_names.add(meas_name)
        # x-mean: register when this body has an x-dof port (i.e. it appears
        # as an x-dof endpoint in a motion_transform OR is the output body).
        x_port_name = f"{body_name}_x"
        x_meas_name = f"{body_name}_x_mean"
        if x_meas_name not in existing_meas_names and x_port_name in registered_port_names:
            measurements_list.append(
                Measurement(
                    name=x_meas_name,
                    load_case=lc_name,
                    port=x_port_name,
                    dof="x",
                    kind="mean",
                )
            )
            existing_meas_names.add(x_meas_name)

    measurements = tuple(measurements_list)

    # Objective terms (only when motion_targets are defined)
    if spec.motion_targets:
        mt = spec.motion_targets[0]
        cc_cap = spec.parasitic_limits[0].max_ratio if spec.parasitic_limits else 0.01
        stroke_norm = mt.target_mm
        objective_terms: tuple[ObjectiveTerm, ...] = (
            ObjectiveTerm(
                name="output_stroke",
                kind="stroke_band",
                measurements=("output_y_mean",),
                target=mt.target_mm,
                band_pct=mt.band_pct,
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
                cap=cc_cap,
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
                weight=1e-2,
                normalization_scale=mt.target_mm,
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
        )

        # Emit one transform_ratio_band term per top-level MotionTransform.
        # Day 91: objective names include the dof to avoid namespace collisions
        # when two transforms share the same (input_port, output_port).
        #
        # Day 91 error semantics:
        # - If an endpoint body IS present in the candidate but its measurement
        #   was not registered → HARD ERROR (compiler logic bug; the registration
        #   loop above should have caught it).
        # - If an endpoint body is NOT present in the candidate at all → skip
        #   gracefully.  This is a valid spec/candidate mismatch (e.g. compound_only
        #   candidates have no separate input body, so the input→output transform
        #   from the WLI spec cannot be measured; the candidate is effectively
        #   tested as output-only).
        candidate_body_names: set[str] = {b.name for b in candidate.bodies}
        existing_meas_names_obj: set[str] = {m.name for m in measurements_list}
        for xform in spec.motion_transforms:
            in_meas = (
                f"{xform.input_port}_y_mean"
                if xform.input_dof == "y"
                else f"{xform.input_port}_x_mean"
            )
            out_meas = (
                f"{xform.output_port}_y_mean"
                if xform.output_dof == "y"
                else f"{xform.output_port}_x_mean"
            )
            if in_meas not in existing_meas_names_obj or out_meas not in existing_meas_names_obj:
                # Determine whether this is a compiler bug or a valid mismatch.
                in_body_present = xform.input_port in candidate_body_names
                out_body_present = xform.output_port in candidate_body_names
                if in_body_present and in_meas not in existing_meas_names_obj:
                    raise RuntimeError(
                        f"compiler: transform_ratio_band for transform "
                        f"{xform.input_port}.{xform.input_dof} → "
                        f"{xform.output_port}.{xform.output_dof}: "
                        f"body '{xform.input_port}' exists in candidate but "
                        f"measurement '{in_meas}' was not registered. "
                        f"This is a compiler bug — check the measurement registration logic."
                    )
                if out_body_present and out_meas not in existing_meas_names_obj:
                    raise RuntimeError(
                        f"compiler: transform_ratio_band for transform "
                        f"{xform.input_port}.{xform.input_dof} → "
                        f"{xform.output_port}.{xform.output_dof}: "
                        f"body '{xform.output_port}' exists in candidate but "
                        f"measurement '{out_meas}' was not registered. "
                        f"This is a compiler bug — check the measurement registration logic."
                    )
                # Endpoint body not in candidate → graceful skip (valid mismatch).
                _log.debug(
                    "compiler: skipping transform_ratio_band for %s.%s → %s.%s "
                    "(endpoint body not in candidate: in_body_present=%s, out_body_present=%s)",
                    xform.input_port, xform.input_dof,
                    xform.output_port, xform.output_dof,
                    in_body_present, out_body_present,
                )
                continue
            import os as _os
            relation_weight = float(_os.environ.get("GEN3_RELATION_WEIGHT", "1e4"))
            # DOF-qualified long name (Day 91 namespace-collision fix).
            obj_name = (
                f"transform_{xform.input_port}_{xform.input_dof}"
                f"_to_{xform.output_port}_{xform.output_dof}_ratio_band"
            )
            objective_terms = objective_terms + (
                ObjectiveTerm(
                    name=obj_name,
                    kind="transform_ratio_band",
                    measurements=(out_meas, in_meas),
                    target=xform.ratio_input_to_output,
                    band_pct=xform.tolerance_pct,
                    cap=None,
                    weight=relation_weight,
                    normalization_scale=None,
                    coefficients=None,
                    expected_sign=+1 if xform.sign == "same" else -1,
                ),
            )
    else:
        objective_terms = ()

    # Resolve material object from material_name string
    # Currently only Al6061T6 is supported; extend here as needed.
    material_name_lower = spec.material_name.lower().replace("-", "").replace("_", "")
    if "al" in material_name_lower and "6061" in material_name_lower:
        material = aluminum_6061_t6()
    else:
        # Fallback to Al6061T6 for unknown names; Task 9 can add proper error
        material = aluminum_6061_t6()

    target_stroke_mm = spec.motion_targets[0].target_mm if spec.motion_targets else 0.01

    return MultiPortProblem(
        domain_width_mm=spec.domain_width_mm,
        domain_height_mm=spec.domain_height_mm,
        plate_thickness_mm=spec.plate_thickness_mm,
        material=material,
        ports=tuple(ports),
        fixed_solid_regions=fixed_solid_regions,
        fixed_void_regions=tuple(fixed_void_regions),
        load_cases=(load_case,),
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
        passive_solid_regions=tuple(passive_solid_regions),
    )
