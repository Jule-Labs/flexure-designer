"""Screen an edited Freeform composition with its coupled small-displacement frame."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from math import hypot, isfinite, sqrt

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from shapely import Geometry, STRtree
from shapely.errors import GEOSException

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import (
    _SNAP_TOL_MM,
    LoweredModel,
    lower_composition_to_model,
)
from flexure_designer_gen3.builder.manufacturability_gate import (
    _OVERLAP_EPS_MM2,
    _contact_regions,
)
from flexure_designer_gen3.builder.render_members import render_members
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, _assemble


def validated_frame(comp: Composition) -> LoweredModel:
    """Resolve and check a mounted single-drive frame before applying loads."""
    inputs = [anchor for anchor in comp.anchors if anchor.role == "input"]
    outputs = [anchor for anchor in comp.anchors if anchor.role == "output"]
    mounts = [anchor for anchor in comp.anchors if anchor.role == "mount"]
    if len(inputs) != 1 or len(outputs) != 1:
        raise ValueError("Freeform optimization requires exactly one input and one output anchor.")
    if inputs[0].force_axis not in ("x", "y") or outputs[0].motion_axis not in ("x", "y"):
        raise ValueError("Choose X or Y for the Freeform input and output axes.")
    if not mounts:
        raise ValueError("Add at least one mount anchor to ground the Freeform composition.")
    if len({module.instance_id for module in comp.modules}) != len(comp.modules):
        raise ValueError("Freeform modules must have unique instance IDs.")
    if any(not isfinite(value) for anchor in comp.anchors for value in (anchor.x_mm, anchor.y_mm)):
        raise ValueError("Freeform anchor coordinates must be finite.")

    try:
        lowered = lower_composition_to_model(comp)
    except (ArithmeticError, KeyError, TypeError, ValueError, GEOSException) as exc:
        raise ValueError(f"Could not assemble the Freeform composition: {exc}") from exc
    model = lowered.model
    if not lowered.input_dof[0]:
        raise ValueError(f"Snap input anchor {inputs[0].id!r} onto a module port.")
    if lowered.input_dof in lowered.fixed_dofs:
        raise ValueError("The chosen Freeform input axis is fixed by a mount.")
    if lowered.output_dof in lowered.fixed_dofs:
        raise ValueError("The chosen Freeform output axis is fixed by a mount.")

    nodes = {node.name: node for node in model.nodes}
    if any(not isfinite(value) for node in model.nodes for value in (node.x_mm, node.y_mm)):
        raise ValueError("Freeform frame node coordinates must be finite.")
    fixed_dofs = set(lowered.fixed_dofs)
    axis_indices = {"x": 0, "y": 1, "rz": 2}
    for anchor in mounts:
        if not anchor.pin_dofs or any(axis not in axis_indices for axis in anchor.pin_dofs):
            raise ValueError(f"Choose valid fixed axes for mount anchor {anchor.id!r}.")
        if not any(
            all((node.name, axis_indices[axis]) in fixed_dofs for axis in anchor.pin_dofs)
            and hypot(node.x_mm - anchor.x_mm, node.y_mm - anchor.y_mm) <= _SNAP_TOL_MM
            for node in model.nodes
        ):
            raise ValueError(f"Snap mount anchor {anchor.id!r} onto a module port.")

    # A prescribed drive must not mask missing ground constraints on the frame.
    origin = nodes[lowered.input_dof[0]]
    span = max(1.0, *(hypot(n.x_mm - origin.x_mm, n.y_mm - origin.y_mm) for n in model.nodes))
    if not isfinite(span):
        raise ValueError("The span of the Freeform frame is too large to solve.")
    rigid_modes = []
    for name, dof in fixed_dofs:
        node = nodes[name]
        if dof == 0:
            rigid_modes.append((1.0, 0.0, (origin.y_mm - node.y_mm) / span))
        elif dof == 1:
            rigid_modes.append((0.0, 1.0, (node.x_mm - origin.x_mm) / span))
        else:
            rigid_modes.append((0.0, 0.0, 1.0))
    if np.linalg.matrix_rank(rigid_modes) < 3:
        raise ValueError("Freeform mounts leave an unrestrained rigid-body motion.")

    if any(
        not isfinite(value) or value <= 0
        for element in model.elements
        for value in (element.E_mpa, element.area_mm2, element.inertia_mm4)
    ):
        raise ValueError("Freeform beam properties must be positive and finite.")
    if all(element.family == "rigid_stub" for element in model.elements):
        raise ValueError("Freeform optimization requires at least one compliant beam.")

    return lowered


def evaluate(comp: Composition, stroke: float) -> dict[str, float]:
    """Impose positive input stroke (mm) and read the selected output anchor.

    Drift is a percentage of the absolute axial output motion. Tilt is in
    microradians. Stress is the peak axial plus bending stress in the compliant
    beams (MPa). Rigid body surrogates do not contribute to the stress readout.
    """
    if not isfinite(stroke) or stroke <= 0:
        raise ValueError("Freeform optimization requires a positive finite input stroke.")
    lowered = validated_frame(comp)
    model = lowered.model
    nodes = {node.name: node for node in model.nodes}
    fixed_dofs = set(lowered.fixed_dofs)
    try:
        stiffness, dofs, element_stiffness = _assemble(model, model.pivot_moment_springs)
        input_name, input_axis = lowered.input_dof
        output_name, output_axis = lowered.output_dof
        drive = dofs[input_name][input_axis]
        free = np.ones(len(stiffness), dtype=bool)
        for name, dof in fixed_dofs:
            free[dofs[name][dof]] = False
        free[drive] = False
        displacement = np.zeros(len(stiffness))
        displacement[drive] = stroke
        if free.any():
            factor = cho_factor(stiffness[np.ix_(free, free)])
            displacement[free] = cho_solve(factor, -stiffness[free, drive] * stroke)
    except (LinearSolveError, np.linalg.LinAlgError, ValueError) as exc:
        raise ValueError(f"Freeform frame could not be solved: {exc}") from exc

    force = float(stiffness[drive, :] @ displacement)
    output_axial = float(displacement[dofs[output_name][output_axis]])
    travel = abs(output_axial)
    if travel <= stroke * 1e-12:
        raise ValueError("The Freeform output has no measurable travel along its selected axis.")
    if force <= 0:
        raise ValueError("The Freeform frame did not produce a positive drive reaction.")

    peak_stress = 0.0
    for beam, block in zip(model.elements, element_stiffness, strict=True):
        if beam.family == "rigid_stub":
            continue
        a, b = nodes[beam.node_a], nodes[beam.node_b]
        dx, dy = b.x_mm - a.x_mm, b.y_mm - a.y_mm
        end_forces = block @ displacement[list(dofs[beam.node_a] + dofs[beam.node_b])]
        axial = abs((dx * end_forces[3] + dy * end_forces[4]) / hypot(dx, dy))
        moment = max(abs(end_forces[2]), abs(end_forces[5]))
        half_thickness = sqrt(3 * beam.inertia_mm4 / beam.area_mm2)
        stress = axial / beam.area_mm2 + moment * half_thickness / beam.inertia_mm4
        if not isfinite(stress):
            raise ValueError("The Freeform frame produced non-finite beam stress.")
        peak_stress = max(peak_stress, float(stress))

    metrics = {
        "ratio": stroke / travel,
        "travel_mm": travel,
        "force": force,
        "input_side_um": 1e3 * abs(float(displacement[dofs[input_name][1 - input_axis]])),
        "drift": 100 * abs(float(displacement[dofs[output_name][1 - output_axis]])) / travel,
        "tilt": 1e6 * abs(float(displacement[dofs[output_name][2]])),
        "stress": peak_stress,
        "output_sign": 1 if output_axial > 0 else -1,
    }
    if not all(isfinite(value) for value in metrics.values()):
        raise ValueError("The Freeform frame produced non-finite motion or force.")
    return metrics


def _polygons(comp: Composition) -> dict[str, Geometry]:
    assembly = render_members(comp)
    if assembly.skipped_ids:
        ids = ", ".join(assembly.skipped_ids)
        raise ValueError(f"Could not render Freeform modules {ids} for the overlap check.")
    return {member.instance_id: member.polygon for member in assembly.members}


def overlap_guard(
    comp: Composition, obstacles: tuple[Geometry, ...] = ()
) -> Callable[[Composition], None]:
    """Build a static overlap check relative to the source geometry and its joint regions."""
    licenses = _contact_regions(comp)

    def overlaps(polygons: dict[str, Geometry]) -> Iterator[tuple[tuple[str, str], Geometry]]:
        ids = sorted(polygons)
        shapes = [polygons[member_id] for member_id in ids]
        left, right = STRtree(shapes).query(shapes, predicate="intersects")
        for a, b in zip(left, right, strict=True):
            if a >= b:
                continue
            pair = (ids[a], ids[b])
            overlap = shapes[a].intersection(shapes[b])
            license_region = licenses.get(frozenset(pair))
            if license_region is not None:
                overlap = overlap.difference(license_region)
            if overlap.area > 0:
                yield pair, overlap

    try:
        baseline = dict(overlaps(_polygons(comp)))
    except GEOSException as exc:
        raise ValueError(f"Could not check the source Freeform geometry: {exc}") from exc

    def check(candidate: Composition) -> None:
        try:
            polygons = _polygons(candidate)
            if any(zone.intersects(poly) for zone in obstacles for poly in polygons.values()):
                raise ValueError("A Freeform part meets a keep-out from the interface design.")
            for pair, overlap in overlaps(polygons):
                previous = baseline.get(pair)
                added = overlap if previous is None else overlap.difference(previous)
                if added.area > _OVERLAP_EPS_MM2:
                    raise ValueError(
                        f"Freeform edit causes a new overlap between {pair[0]} and {pair[1]}."
                    )
        except GEOSException as exc:
            raise ValueError(f"Could not check the edited Freeform geometry: {exc}") from exc

    return check
