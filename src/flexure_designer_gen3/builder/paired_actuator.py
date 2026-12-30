"""Linear Freeform response to a collinear internal force pair (#25)."""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, solve_linear_frame

from .composition import Composition, composition_from_dict
from .lowering import lower_composition_to_model


def paired_response(
    comp: Composition,
    *,
    stroke_mm: float | None = None,
    force_n: float | None = None,
    free_stroke_mm: float | None = None,
    actuator_stiffness_n_mm: float | None = None,
) -> dict:
    """Open (+) or close (-) the gap between exactly two input anchors.

    Prescribe force, loaded gap change, or a free stroke with axial stiffness.
    Anchor force and stroke settings belong to the separate single-input analysis.
    """
    commands = [v for v in (stroke_mm, free_stroke_mm, force_n) if v is not None]
    if len(commands) != 1:
        raise ValueError("Specify exactly one of stroke_mm, free_stroke_mm or force_n.")
    if (free_stroke_mm is None) != (actuator_stiffness_n_mm is None):
        raise ValueError("Supply actuator stiffness only with a free stroke, and vice versa.")
    command = commands[0]
    if type(command) not in (int, float) or not math.isfinite(command) or not command:
        unit_label = "force in N" if force_n is not None else "stroke in mm"
        raise ValueError(f"Specify a finite nonzero {unit_label}.")
    stiffness = actuator_stiffness_n_mm
    if stiffness is not None and (
        type(stiffness) not in (int, float) or not math.isfinite(stiffness) or stiffness <= 0
    ):
        raise ValueError("Actuator stiffness must be finite and positive in N/mm.")
    inputs = [a for a in comp.anchors if a.role == "input"]
    outputs = [a for a in comp.anchors if a.role == "output"]
    if len(inputs) != 2 or len(outputs) != 1:
        raise ValueError("Use exactly two inputs and one output.")
    if len({m.instance_id for m in comp.modules}) != len(comp.modules):
        raise ValueError("Module IDs must be unique.")
    if len({a.id for a in comp.anchors}) != len(comp.anchors):
        raise ValueError("Anchor IDs must be unique.")
    for module in comp.modules:
        for key in ("thickness_mm", "out_of_plane_thickness_mm"):
            if key in module.parameters:
                value = module.parameters[key]
                # Composition JSON may encode user-entered numeric values as
                # strings. Accept those, but keep booleans out (float(True) is 1).
                try:
                    numeric_value = float(value) if type(value) in (int, float, str) else math.nan
                except (TypeError, ValueError, OverflowError):
                    numeric_value = math.nan
                if not math.isfinite(numeric_value) or numeric_value <= 0:
                    raise ValueError(f"{module.instance_id}: {key} must be finite and positive.")
    axis = inputs[0].force_axis
    if axis not in ("x", "y") or inputs[1].force_axis != axis:
        raise ValueError("Both inputs must use the same X or Y force axis.")
    if outputs[0].motion_axis not in ("x", "y"):
        raise ValueError("Choose an X or Y output axis.")
    lo = lower_composition_to_model(comp)
    ports = dict(lo.anchor_nodes)
    if len(ports) != len(comp.anchors):
        raise ValueError("Snap every input, output and mount onto a port.")
    if all(e.family == "rigid_stub" for e in lo.model.elements):
        raise ValueError("Include at least one compliant element.")
    for element in lo.model.elements:
        properties = (element.E_mpa, element.area_mm2, element.inertia_mm4)
        if any(not math.isfinite(v) or v <= 0 for v in properties):
            raise ValueError(f"{element.name}: expected positive finite beam properties.")
    pos = {n.name: (n.x_mm, n.y_mm) for n in lo.model.nodes}
    if not all(math.isfinite(v) for xy in pos.values() for v in xy):
        raise ValueError("Node positions must be finite.")
    idx = 0 if axis == "x" else 1
    low, high = sorted(inputs, key=lambda a: pos[ports[a.id]][idx])
    left, right = ports[low.id], ports[high.id]
    gap = pos[right][idx] - pos[left][idx]
    if gap <= 0 or abs(pos[right][1 - idx] - pos[left][1 - idx]) > 1e-8:
        raise ValueError("Use distinct ports collinear with the force axis.")
    if force_n is None and gap + command <= 0:
        raise ValueError("The closing stroke must leave a positive gap.")

    fixed = set(lo.fixed_dofs).union(get_pivot_grounded_dofs(lo.model))
    if (left, idx) in fixed or (right, idx) in fixed or lo.output_dof in fixed:
        raise ValueError("The actuator and output axes must be free.")
    # Relative loading can hide a floating frame even with zero net force.
    x0, y0 = pos[left]
    modes = []
    for name, dof in fixed:
        x, y = pos[name]
        modes.append(((1, 0, y0 - y), (0, 1, x - x0), (0, 0, 1))[dof])
    if not modes or np.linalg.matrix_rank(modes) < 3:
        raise ValueError("Mounts must restrain all rigid-body motion.")

    unit = (1.0, 0.0, 0.0) if idx == 0 else (0.0, 1.0, 0.0)
    try:
        result = solve_linear_frame(
            lo.model,
            loads={left: tuple(-v for v in unit), right: unit},
            fixed_dofs=sorted(fixed),
            moment_springs=get_pivot_moment_springs(lo.model),
        )
    except LinearSolveError as exc:
        raise ValueError(f"Cannot solve the paired frame: {exc}") from exc

    def travel(name, dof):
        return float(result.displacements_mm[result.dof_map[name][dof]])

    a, b = travel(left, idx), travel(right, idx)
    compliance = b - a
    if not math.isfinite(compliance) or compliance <= 0:
        raise ValueError("No positive relative compliance.")
    # The free stroke equals frame travel plus elastic deflection of the actuator.
    actuator_compliance = 0.0 if stiffness is None else 1.0 / stiffness
    force = force_n if force_n is not None else command / (compliance + actuator_compliance)
    loaded = stroke_mm if stroke_mm is not None else compliance * force
    if gap + loaded <= 0:
        raise ValueError("The closing load must leave a positive gap.")
    if not loaded or not force:
        raise ValueError("Paired response is below numerical resolution.")
    output = travel(*lo.output_dof) * force
    if not all(map(math.isfinite, (force, loaded, a * force, b * force, output, output / loaded))):
        raise ValueError("Nonfinite paired response.")
    report = {
        "model": "linear-in-plane",
        "drive_axis": axis,
        "relative_stroke_mm": loaded,
        "initial_gap_mm": gap,
        "inputs": [
            {"id": low.id, "force_n": -force, "travel_mm": a * force},
            {"id": high.id, "force_n": force, "travel_mm": b * force},
        ],
        "output_id": outputs[0].id,
        "output_axis": outputs[0].motion_axis,
        "output_mm": output,
        "signed_displacement_gain": output / loaded,
    }

    if stiffness is not None:
        report.update(
            free_stroke_mm=command,
            actuator_stiffness_n_mm=stiffness,
            signed_free_stroke_gain=output / command,
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("composition", type=Path)
    drive = parser.add_mutually_exclusive_group(required=True)
    drive.add_argument("--force-n", type=float, help="signed force at the high port (+ opens)")
    drive.add_argument("--stroke-mm", type=float, help="prescribed loaded gap change")
    drive.add_argument("--free-stroke-mm", type=float, help="unloaded actuator stroke")
    parser.add_argument("--actuator-stiffness-n-mm", type=float, help="required with free stroke")
    args = parser.parse_args()
    try:
        data = json.loads(args.composition.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("kind") != "builder_composition":
            raise ValueError("Supply a Freeform builder composition JSON file.")
        comp = composition_from_dict(data)
        report = paired_response(
            comp,
            stroke_mm=args.stroke_mm,
            force_n=args.force_n,
            free_stroke_mm=args.free_stroke_mm,
            actuator_stiffness_n_mm=args.actuator_stiffness_n_mm,
        )
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
