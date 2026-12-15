"""Screen a moving rail using an Euler–Bernoulli beam graph of the plate."""

from __future__ import annotations

from math import cos, dist, hypot, isclose, isfinite, sin, sqrt
from time import monotonic
from typing import TYPE_CHECKING, Any

import numpy as np
from scipy.optimize import brentq
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import SuperLU, splu

from flexure_designer_gen3.builder.oop_frame import _assemble_3d, _lift_sections
from flexure_designer_gen3.nonlinear import NonlinearModel, NonlinearNode
from flexure_designer_gen3.nonlinear_corotational import (
    CorotationalResult,
    corotational_internal_force_and_tangent,
    solve_corotational,
)
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, _assemble
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.stage_layout import Stack


def _factor(matrix: np.ndarray, free: np.ndarray, plane: str) -> SuperLU:
    try:
        return splu(csc_matrix(matrix[np.ix_(free, free)]))
    except RuntimeError as exc:
        raise ValueError(f"{plane} stage stiffness matrix is singular") from exc


def _fit_profile(centered_x: np.ndarray, dy: np.ndarray) -> tuple[float, float, float]:
    mean = float(dy.mean())
    slope = float(centered_x @ (dy - mean) / (centered_x @ centered_x))
    bow = float(1e3 * np.max(np.abs(dy - mean - centered_x * slope)))
    return mean, 1e6 * slope, bow


def _seat_face_motion(
    node: NonlinearNode, motion: np.ndarray, face_center: np.ndarray
) -> np.ndarray:
    """Translate the beam node and rotate its rigid seat to the face center."""
    dx, dy = face_center - (node.x_mm, node.y_mm)
    angle = motion[2]
    c, s = cos(angle) - 1, sin(angle)
    return motion[:2] + (c * dx - s * dy, s * dx + c * dy)


def _linear_stress(
    model: NonlinearModel,
    nodes: dict[str, NonlinearNode],
    dofs: dict[str, tuple[int, int, int]],
    element_stiffness: list[np.ndarray],
    u: np.ndarray,
) -> float:
    """Peak axial plus bending stress in the linear frame at either beam end."""
    peak = 0.0
    for beam, k in zip(model.elements, element_stiffness, strict=True):
        a, b = nodes[beam.node_a], nodes[beam.node_b]
        x, y = b.x_mm - a.x_mm, b.y_mm - a.y_mm
        forces = k @ u[list(dofs[beam.node_a] + dofs[beam.node_b])]
        axial = abs((x * forces[3] + y * forces[4]) / hypot(x, y))
        moment = max(abs(forces[2]), abs(forces[5]))
        half_width = sqrt(3 * beam.inertia_mm4 / beam.area_mm2)
        peak = max(peak, axial / beam.area_mm2 + moment * half_width / beam.inertia_mm4)
    return float(peak)


def _nonlinear_stroke(
    model: NonlinearModel,
    load_signs: dict[str, float],
    fixed: list[tuple[str, int]],
    stroke: float,
    stack_compliance: float,
    linear_force: float,
    axis: int,
) -> tuple[float, CorotationalResult]:
    # Solve equilibria along the load path from zero and root-find the force
    # that closes the actuator's stroke budget. Scale the root by the linear
    # force estimate so one tolerance covers both soft and stiff stages.
    deadline = monotonic() + 20
    results: dict[float, tuple[float, CorotationalResult]] = {}

    def residual(scale: float) -> float:
        if scale == 0:
            return -1.0
        if scale in results:
            return results[scale][0]
        if monotonic() >= deadline:
            raise TimeoutError(f"nonlinear stage solve timed out at {stroke:g} mm actuator stroke")
        force = scale * linear_force
        result = solve_corotational(
            model,
            loads={
                node: (force * sign, 0.0, 0.0) if axis == 0 else (0.0, force * sign, 0.0)
                for node, sign in load_signs.items()
            },
            fixed_dofs=fixed,
            n_steps=12,
            max_iter=14,
            tol_rel=1e-7,
            tol_abs=1e-8,
        )
        if not result.converged:
            raise ValueError(result.failure_reason)
        relative = sum(
            sign * result.displacements_mm[result.dof_map[node][axis]]
            for node, sign in load_signs.items()
        )
        error = (relative + force * stack_compliance) / stroke - 1
        results[scale] = error, result
        return error

    low, high, scale = 0.0, None, 1.0
    failure = ""
    for _ in range(12):
        try:
            error = residual(scale)
        except (LinearSolveError, ValueError) as exc:
            high, failure = scale, str(exc)
        else:
            if abs(error) <= 1e-8:
                return scale * linear_force, results[scale][1]
            if error > 0:
                root = brentq(residual, low, scale, xtol=1e-10, rtol=1e-9, maxiter=20)
                return root * linear_force, results[root][1]
            low = scale
        scale = 2 * low if high is None else (low + high) / 2
    detail = f" ({failure})" if failure else ""
    raise ValueError(f"nonlinear stage could not reach {stroke:g} mm actuator stroke{detail}")


def _nonlinear_pair_stroke(
    model: NonlinearModel,
    directions: np.ndarray,
    seat_dofs: dict[str, tuple[int, int, int]],
    fixed: list[tuple[str, int]],
    free: np.ndarray,
    strokes: np.ndarray,
    stack_compliance: np.ndarray,
    linear_forces: np.ndarray,
) -> tuple[np.ndarray, CorotationalResult]:
    # Find the two forces together, using the frame tangent to differentiate
    # projected extension with respect to both stack forces at each equilibrium.
    deadline = monotonic() + 20
    accepted_forces = np.zeros(2)
    correction = linear_forces
    error_norm = float(np.max(np.abs(strokes)))
    target = 1e-8 * error_norm
    free_directions = directions[free]
    failure = ""
    for _ in range(12):
        if monotonic() >= deadline:
            raise ValueError("nonlinear stage solve timed out matching the two actuator strokes")
        forces = accepted_forces + correction
        load = directions @ forces
        try:
            result = solve_corotational(
                model,
                loads={
                    name: (float(load[x]), float(load[y]), 0.0)
                    for name, (x, y, _) in seat_dofs.items()
                },
                fixed_dofs=fixed,
                n_steps=12,
                max_iter=14,
                tol_rel=1e-7,
                tol_abs=1e-8,
            )
            if not result.converged:
                raise ValueError(result.failure_reason)
        except (LinearSolveError, ValueError) as exc:
            failure = str(exc)
            correction = correction / 2
            continue

        displacement = result.displacements_mm
        error = directions.T @ displacement + stack_compliance @ forces - strokes
        trial_norm = float(np.max(np.abs(error)))
        if trial_norm <= target:
            return forces, result
        if not isfinite(trial_norm) or trial_norm >= error_norm:
            correction = correction / 2
            continue

        error_norm = trial_norm
        accepted_forces = forces
        _, tangent = corotational_internal_force_and_tangent(model, displacement)
        response = _factor(tangent, free, "nonlinear in-plane").solve(free_directions)
        jacobian = free_directions.T @ response + stack_compliance
        try:
            correction = np.linalg.solve(jacobian, -error)
        except np.linalg.LinAlgError as exc:
            raise ValueError("nonlinear stage actuator compliance matrix is singular") from exc

    detail = f" ({failure})" if failure else ""
    raise ValueError(f"nonlinear stage could not match the two actuator strokes{detail}")


def _pair_stroke(
    model: NonlinearModel,
    dofs: dict[str, tuple[int, int, int]],
    fixed: list[tuple[str, int]],
    free: np.ndarray,
    factor: SuperLU,
    actuators: tuple[Stack, ...],
    strokes: np.ndarray,
    stack_compliance: float,
    nonlinear: bool,
) -> tuple[np.ndarray, np.ndarray, CorotationalResult | None, np.ndarray, np.ndarray]:
    directions = np.zeros((3 * len(dofs), 2))
    seat_dofs = {}
    for i, stack in enumerate(actuators):
        if not isclose(hypot(*stack.axis), 1.0, rel_tol=1e-9):
            raise ValueError("stage actuator axes must be unit vectors")
        directions[list(dofs[stack.drive][:2]), i] = stack.axis
        directions[list(dofs[stack.reaction][:2]), i] = -np.asarray(stack.axis)
        seat_dofs[stack.drive] = dofs[stack.drive]
        seat_dofs[stack.reaction] = dofs[stack.reaction]

    free_directions = directions[free]
    response = factor.solve(free_directions)
    compliance = free_directions.T @ response
    if not np.all(np.isfinite(compliance)) or np.any(compliance.diagonal() <= 0):
        raise ValueError("stage actuator compliances must be finite and positive")
    spring_compliance = stack_compliance * np.eye(2)
    total_compliance = compliance + spring_compliance
    try:
        forces = np.linalg.solve(total_compliance, strokes)
    except np.linalg.LinAlgError as exc:
        raise ValueError("stage actuator compliance matrix is singular") from exc

    if nonlinear:
        forces, result = _nonlinear_pair_stroke(
            model, directions, seat_dofs, fixed, free, strokes, spring_compliance, forces
        )
        return forces, result.displacements_mm, result, free_directions, total_compliance
    displacement = np.zeros(len(directions))
    displacement[free] = response @ forces
    return forces, displacement, None, free_directions, total_compliance


def evaluate(
    model: NonlinearModel,
    *,
    rail: tuple[str, ...],
    drive: str | None = None,
    reaction: str | None = None,
    stroke: float,
    stack_k: float | None = None,
    nonlinear: bool = False,
    stiffness: bool = True,
    drive_axis: str = "y",
    actuators: tuple[Stack, ...] = (),
    mismatch_pct: float = 0.0,
) -> dict[str, Any]:
    """Evaluate signed rail motion for a prescribed actuator stroke in mm.

    Drive and reaction act along opposite directions of the local actuator
    axis. With `stack_k` in N/mm, `stroke` is free extension and includes the
    piezo compression under load. Otherwise it is the relative travel.

    Stiffness ratios use zero-load compliance at the middle rail sample
    with the drive free. When enabled, stiffness checks also report three
    independent upward unit loads along the rail. `rotation` is the linear
    moment stiffness in N·m/rad under opposite vertical loads at 1/8 and 7/8
    of the rail, with finite-stiffness internal stack commands held fixed.
    Tilt and bow use a linear fit of vertical travel versus nominal X.
    Report force in N, stress in MPa, tilt in microradians,
    bow in microns, drift in percent and translational displacements in mm.
    The drive angle is the drive rotation minus the reaction rotation in
    radians, positive counterclockwise.

    A pair in `actuators` uses each stack's axis and nodes. The second stack
    receives `stroke * (1 - mismatch_pct / 100)`. The paired input is the mean
    projected extension and the signed force is the one with greatest magnitude.
    `stacks` reports each actuator's extension in mm, force in N, seat gap
    variation in microns and signed transverse motion along (-axis_y, axis_x)
    at the pad nodes (`side_um`) and contact face centers (`face_side_um`). `drive_angle`
    and `seat_skew` correspond to the stack with greatest seat gap variation.
    """
    if not actuators and drive_axis not in ("x", "y"):
        raise ValueError("Invalid actuator axis.")
    axis = 0 if drive_axis == "x" else 1
    nodes = {node.name: node for node in model.nodes}
    if model.pivot_moment_springs or model.pivot_grounded_dofs:
        raise ValueError("the stage model requires physical beams and fully clamped bases")
    if not isfinite(stroke) or stroke == 0:
        raise ValueError("actuator stroke must be finite and nonzero")
    if stack_k is not None and (not isfinite(stack_k) or stack_k <= 0):
        raise ValueError("piezo stack stiffness must be finite and positive")
    if actuators and len(actuators) != 2:
        raise ValueError("a stage actuator pair must contain two stacks")
    endpoints = [(stack.drive, stack.reaction) for stack in actuators] or [(drive, reaction)]
    for drive_node, reaction_node in endpoints:
        if drive_node not in nodes or nodes[drive_node].fixed:
            raise ValueError("drive must be a free node in the stage model")
        if reaction_node is None and actuators:
            raise ValueError("each stack must have a reaction node")
        if reaction_node is not None and (
            reaction_node not in nodes or reaction_node == drive_node
        ):
            raise ValueError("reaction must be a stage node distinct from the drive")
    if len(rail) != 9 or any(name not in nodes or nodes[name].fixed for name in rail):
        raise ValueError("rail must name nine free nodes in the stage model")
    rail_x = np.array([nodes[name].x_mm for name in rail])
    rail_y = np.array([nodes[name].y_mm for name in rail])
    steps = np.diff(rail_x)
    if steps[0] <= 0 or not np.allclose(steps, steps[0]) or not np.allclose(rail_y, rail_y[0]):
        raise ValueError("rail nodes must be equally spaced left-to-right on a horizontal line")
    if not any(node.fixed for node in model.nodes):
        raise ValueError("stage model must have clamped base nodes")

    try:
        matrix, dofs, element_stiffness = _assemble(model, None)
    except (KeyError, LinearSolveError) as exc:
        raise ValueError(f"invalid stage beam graph ({exc})") from exc
    fixed = [(node.name, i) for node in model.nodes if node.fixed for i in range(3)]
    free = np.array([i for node in model.nodes if not node.fixed for i in dofs[node.name]])
    factor = _factor(matrix, free, "in-plane")
    stack_compliance = 0.0 if stack_k is None else 1.0 / stack_k
    nonlinear_result = None
    stacks = []
    if actuators:
        strokes = np.array([stroke, stroke * (1 - mismatch_pct / 100)])
        if not np.all(np.isfinite(strokes)):
            raise ValueError("both actuator strokes must be finite")
        forces, displacement, nonlinear_result, spring_directions, spring_matrix = _pair_stroke(
            model, dofs, fixed, free, factor, actuators, strokes, stack_compliance, nonlinear
        )
        angles = []
        for stack, stack_force in zip(actuators, forces, strict=True):
            drive_motion = displacement[list(dofs[stack.drive])]
            reaction_motion = displacement[list(dofs[stack.reaction])]
            ux, uy, angle = drive_motion - reaction_motion
            ax, ay = stack.axis
            corners = np.asarray(stack.corners)
            face_motion = _seat_face_motion(
                nodes[stack.drive], drive_motion, (corners[1] + corners[2]) / 2
            ) - _seat_face_motion(
                nodes[stack.reaction], reaction_motion, (corners[0] + corners[3]) / 2
            )
            width = dist(stack.corners[0], stack.corners[3])
            angles.append(float(angle))
            stacks.append(
                {
                    "input_mm": float(ax * ux + ay * uy),
                    "force": float(stack_force),
                    "seat_skew": float(1e3 * abs(angle) * width),
                    "side_um": float(1e3 * (-ay * ux + ax * uy)),
                    "face_side_um": float(1e3 * (face_motion @ (-ay, ax))),
                }
            )
        worst_seat = max(range(2), key=lambda i: stacks[i]["seat_skew"])
        drive_angle = angles[worst_seat]
        force = max(forces, key=abs)
        relative = sum(stack["input_mm"] for stack in stacks) / 2
    else:
        direction = np.zeros(len(matrix))
        load_signs = {drive: 1.0}
        if reaction is not None:
            load_signs[reaction] = -1.0
        for node, sign in load_signs.items():
            direction[dofs[node][axis]] = sign
        free_direction = direction[free]
        displacement = np.zeros(len(matrix))
        displacement[free] = factor.solve(free_direction)
        compliance = float(direction @ displacement)
        if not isfinite(compliance) or compliance <= 0:
            raise ValueError("stage actuator compliance must be finite and positive")
        force = stroke / (compliance + stack_compliance)
        spring_directions = free_direction[:, None]
        spring_matrix = np.array([[compliance + stack_compliance]])
        if nonlinear:
            try:
                force, nonlinear_result = _nonlinear_stroke(
                    model, load_signs, fixed, stroke, stack_compliance, force, axis
                )
            except TimeoutError as exc:
                raise ValueError(str(exc)) from exc
            displacement = nonlinear_result.displacements_mm
        else:
            displacement *= force
        relative = float(direction @ displacement)
        drive_angle = float(
            sum(sign * displacement[dofs[node][2]] for node, sign in load_signs.items())
        )

    if nonlinear_result is not None:
        stress = max(
            sample.axial_stress_proxy_mpa + sample.max_bending_stress_proxy_mpa
            for sample in sample_element_stresses(
                model, nonlinear_result, len(nonlinear_result.trajectory) - 1
            )
        )
    else:
        stress = _linear_stress(model, nodes, dofs, element_stiffness, displacement)

    cross = z = rotation = None
    loads = []
    centered_x = rail_x - rail_x.mean()
    if stiffness:
        middle = rail[4]
        load_indices = [1, 4, 7]
        free_x = np.searchsorted(free, dofs[middle][0])
        free_y = np.searchsorted(free, [dofs[name][1] for name in rail])
        xy_loads = np.zeros((len(free), 4))
        xy_loads[free_x, 0] = 1.0
        xy_loads[free_y[load_indices], [1, 2, 3]] = 1.0
        response = factor.solve(xy_loads)
        cx, cy = response[free_x, 0], response[free_y[4], 2]
        couple_response = response[:, 3] - response[:, 1]
        differential = couple_response[free_y[7]] - couple_response[free_y[1]]
        if stack_k is not None and (actuators or reaction is not None):
            # At fixed free stroke the axial forces oppose the stack extensions
            # from the bare couple. Reciprocity gives their work on the rail.
            extension = spring_directions.T @ couple_response
            differential -= extension @ np.linalg.solve(spring_matrix, extension)
        if not isfinite(differential) or differential <= 0:
            raise ValueError("rail couple compliance must be finite and positive")
        rotation = float(1e-3 * (rail_x[7] - rail_x[1]) ** 2 / differential)
        for index, dy in zip(load_indices, response[free_y, 1:].T, strict=True):
            mean, tilt, bow = _fit_profile(centered_x, dy)
            reading = {
                "x": float(rail_x[index]),
                "mean_um": 1e3 * mean,
                "tilt": tilt,
                "bow": bow,
                "spread_um": float(1e3 * np.ptp(dy)),
            }
            if not all(isfinite(value) for value in reading.values()):
                raise ValueError("rail unit load produced non-finite motion")
            loads.append(reading)

        matrix_3d, dofs_3d = _assemble_3d(model, _lift_sections(model.elements))
        free_3d = np.array(
            [dofs_3d[node.name] + i for node in model.nodes if not node.fixed for i in (2, 3, 4)]
        )
        free_z = np.searchsorted(free_3d, dofs_3d[middle] + 2)
        z_load = np.zeros(len(free_3d))
        z_load[free_z] = 1.0
        cz = _factor(matrix_3d, free_3d, "out-of-plane").solve(z_load)[free_z]
        if any(not isfinite(c) or c <= 0 for c in (cx, cy, cz)):
            raise ValueError("rail output compliances must be finite and positive")
        cross, z = float(cy / cx), float(cy / cz)

    rail_displacement = np.array([displacement[list(dofs[name][:2])] for name in rail])
    dx, dy = rail_displacement.T
    travel, tilt, bow = _fit_profile(centered_x, dy)
    if not np.all(np.isfinite(displacement)) or not isfinite(stress):
        raise ValueError("stage solve produced non-finite motion or stress")
    if travel == 0 or abs(travel) <= 1e-12 * abs(relative):
        raise ValueError("mean rail travel is zero at the requested actuator stroke")
    metrics = {
        "ratio": relative / travel,
        "force": float(force),
        "cross": cross,
        "z": z,
        "rotation": rotation,
        "drift": float(100 * np.max(np.abs(dx)) / abs(travel)),
        "tilt": tilt,
        "bow": bow,
        "stress": stress,
        "loads": loads,
        "samples": [
            {"x": float(x), "dx": float(ux), "dy": float(uy)}
            for x, ux, uy in zip(rail_x, dx, dy, strict=True)
        ],
        "input_mm": relative,
        "drive_angle": drive_angle,
        "travel_mm": travel,
        "displacement": {
            name: displacement[list(indices[:2])].tolist() for name, indices in dofs.items()
        },
    }
    if stacks:
        metrics["stacks"] = stacks
        metrics["seat_skew"] = stacks[worst_seat]["seat_skew"]
    return metrics
