"""Displacement-controlled finite motion of a 2D plate cut from a single blank."""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter

import numpy as np
from numpy.typing import ArrayLike
from scipy import sparse
from scipy.sparse.linalg import SuperLU, splu
from shapely.geometry import Point, Polygon

from flexure_designer_gen3.builder.plate_limits import PlateLimits
from flexure_designer_gen3.builder.realized_mesh import (
    FlexureMeshSpec,
    _corner_geometry,
    _dN_T6,
    graded_mesh,
)

# Degree-four triangle rule, with weights normalized to sum to one. The straight-sided
# T6 makes F affine, so this integrates the St Venant-Kirchhoff strain energy exactly.
_QUADRATURE = tuple(
    (barycentric, weight)
    for a, b, weight in (
        (0.445948490915965, 0.108103018168070, 0.223381589678011),
        (0.091576213509771, 0.816847572980459, 0.109951743655322),
    )
    for barycentric in ((a, a, b), (a, b, a), (b, a, a))
)
# Outline, mesh size and time limits are in plate_limits and come in as an argument.
# They decide only whether a trace starts and when it stops, so this source, which
# the plate signature hashes, does not change when they do.
_MAX_TARGETS = 81
_MAX_STEPS = 160
_MAX_NEWTON_ITERATIONS = 12
_MAX_STEP_MM = 0.10
_MIN_STEP_MM = 0.0005
_TANGENT_PIVOT_FLOOR = 1e-11


@dataclass
class _Response:
    internal_force: np.ndarray
    stiffness: sparse.csr_matrix | None
    energy_density: np.ndarray
    von_mises: np.ndarray
    min_det: float


class _Plate:
    """Total-Lagrangian plane stress with two translational DOFs per node."""

    def __init__(
        self, points: np.ndarray, elements: np.ndarray, depth: float, young: float, poisson: float
    ) -> None:
        self.size = 2 * len(points)
        area2, gb, gc = _corner_geometry(points, elements)
        if not np.all(np.isfinite(area2)) or np.any(np.abs(area2) <= 1e-13):
            raise ValueError("degenerate_mesh")
        self.dofs = (2 * elements[:, :, None] + np.arange(2)).reshape(-1, 12)
        # Assemble into a fixed CSR pattern. Only the data change during continuation.
        pair_keys = (self.dofs[:, :, None] * self.size + self.dofs[:, None, :]).ravel()
        keys, self.scatter = np.unique(pair_keys, return_inverse=True)
        rows, self.columns = np.divmod(keys, self.size)
        self.row_ptr = np.concatenate(([0], np.cumsum(np.bincount(rows, minlength=self.size))))
        self.material = (
            young
            / (1 - poisson**2)
            * np.array([[1, poisson, 0], [poisson, 1, 0], [0, 0, (1 - poisson) / 2]])
        )
        self.thickness_coupling = poisson / (1 - poisson)
        bary_gradients = np.stack((gb, gc), axis=-1)
        self.gradients = [_dN_T6(barycentric) @ bary_gradients for barycentric, _ in _QUADRATURE]
        self.volumes = np.array([weight * depth * np.abs(area2) / 2 for _, weight in _QUADRATURE])

    def evaluate(self, displacement: np.ndarray, *, tangent: bool) -> _Response:
        local_disp = displacement[self.dofs].reshape(-1, 6, 2)
        local_force = np.zeros(self.dofs.shape)
        local_tangent = np.zeros((len(self.dofs), 12, 12)) if tangent else None
        energy = np.empty_like(self.volumes)
        von_mises = np.empty_like(self.volumes)
        min_det = np.inf
        for i, (grad, weight) in enumerate(zip(self.gradients, self.volumes, strict=True)):
            grad_disp = local_disp.transpose(0, 2, 1) @ grad
            deformation = grad_disp + np.eye(2)
            determinant = (
                deformation[:, 0, 0] * deformation[:, 1, 1]
                - deformation[:, 0, 1] * deformation[:, 1, 0]
            )
            min_det = min(min_det, float(determinant.min()))
            # Compute Green strain from the displacement gradient, without subtracting nearly
            # equal squares at the undeformed state. Use engineering shear in the material law.
            quadratic = grad_disp.transpose(0, 2, 1) @ grad_disp
            strain = np.column_stack(
                (
                    grad_disp[:, 0, 0] + 0.5 * quadratic[:, 0, 0],
                    grad_disp[:, 1, 1] + 0.5 * quadratic[:, 1, 1],
                    grad_disp[:, 0, 1] + grad_disp[:, 1, 0] + quadratic[:, 0, 1],
                )
            )
            stress = strain @ self.material
            stress_tensor = stress[:, ((0, 2), (2, 1))]  # second Piola–Kirchhoff stress
            nominal_stress = deformation @ stress_tensor
            force_at_point = (grad @ nominal_stress.transpose(0, 2, 1)).reshape(-1, 12)
            local_force += force_at_point * weight[:, None]
            energy[i] = 0.5 * np.sum(strain * stress, axis=1)
            # For plane stress S33=0. Include the implied thickness stretch in the
            # current volume when pushing the second Piola–Kirchhoff stress to Cauchy stress.
            implied_strain_zz = -self.thickness_coupling * (strain[:, 0] + strain[:, 1])
            thickness_squared = 1 + 2 * implied_strain_zz
            if min_det <= 0 or np.any(thickness_squared <= 0) or not np.isfinite(determinant).all():
                return _Response(np.full(self.size, np.nan), None, energy, von_mises, min_det)
            cauchy = (nominal_stress @ deformation.transpose(0, 2, 1)) / (
                determinant * np.sqrt(thickness_squared)
            )[:, None, None]
            xx, yy, xy = cauchy[:, 0, 0], cauchy[:, 1, 1], cauchy[:, 0, 1]
            von_mises[i] = np.sqrt((xx - yy) ** 2 + xx * yy + 3 * xy**2)
            if local_tangent is not None:
                # Derivative of the engineering Green strain with respect to the nodal DOFs.
                gx, gy = grad[:, :, 0, None], grad[:, :, 1, None]
                fx, fy = deformation[:, None, :, 0], deformation[:, None, :, 1]
                strain_gradient = np.stack((gx * fx, gy * fy, gx * fy + gy * fx), axis=1)
                strain_gradient = strain_gradient.reshape(-1, 3, 12)
                constitutive = strain_gradient.transpose(0, 2, 1) @ (
                    self.material @ strain_gradient
                )
                geometric = grad @ stress_tensor @ grad.transpose(0, 2, 1)
                local_tangent += weight[:, None, None] * constitutive
                geometric *= weight[:, None, None]
                local_tangent[:, 0::2, 0::2] += geometric
                local_tangent[:, 1::2, 1::2] += geometric

        matrix = None
        if local_tangent is not None:
            local_tangent = 0.5 * (local_tangent + local_tangent.transpose(0, 2, 1))
            values = np.bincount(self.scatter, weights=local_tangent.ravel())
            matrix = sparse.csr_matrix(
                (values, self.columns, self.row_ptr), shape=(self.size, self.size)
            )
        force = np.bincount(self.dofs.ravel(), weights=local_force.ravel(), minlength=self.size)
        return _Response(force, matrix, energy, von_mises, min_det)


def _positive_factor(stiffness: sparse.csc_matrix) -> tuple[SuperLU, float]:
    diagonal = stiffness.diagonal()
    if not np.all(np.isfinite(stiffness.data)) or np.any(diagonal <= 0):
        raise ValueError("nonpositive_free_tangent")
    try:
        factor = splu(
            stiffness,
            permc_spec="MMD_AT_PLUS_A",
            diag_pivot_thresh=0.0,
            options={"SymmetricMode": True, "Equil": False},
        )
    except RuntimeError as exc:
        raise ValueError("singular_free_tangent") from exc
    # With matching permutations and no row pivoting, these are the LDLᵀ pivots of
    # the symmetrically permuted stiffness. Their signs reveal the free-DOF inertia.
    if not np.array_equal(factor.perm_r, factor.perm_c):
        raise ValueError("singular_free_tangent")
    pivot_ratio = float(np.min(factor.U.diagonal() / diagonal[np.argsort(factor.perm_r)]))
    if not np.isfinite(pivot_ratio) or pivot_ratio <= _TANGENT_PIVOT_FLOOR:
        raise ValueError("nonpositive_free_tangent")
    return factor, pivot_ratio


@dataclass
class _Equilibrium:
    displacement: np.ndarray
    direction: np.ndarray
    response: _Response
    slope: float
    pivot_ratio: float


def _equilibrium(
    displacement: np.ndarray,
    response: _Response,
    factor: SuperLU,
    pivot_ratio: float,
    free: np.ndarray,
    drive: np.ndarray,
) -> _Equilibrium:
    direction = np.zeros_like(displacement)
    direction[drive] = -1.0
    stiffness = response.stiffness
    assert stiffness is not None
    direction[free] = factor.solve(-(stiffness @ direction)[free])
    slope = -float(np.sum((stiffness @ direction)[drive]))
    return _Equilibrium(displacement, direction, response, slope, pivot_ratio)


def _advance(
    plate: _Plate,
    previous: _Equilibrium,
    travel: float,
    step: float,
    free: np.ndarray,
    drive: np.ndarray,
    deadline: float,
) -> _Equilibrium:
    prediction = previous.direction * step
    estimate = previous.displacement + prediction
    estimate[drive] = -travel
    previous_force = abs(float(np.sum(previous.response.internal_force[drive])))
    scale = max(previous_force, abs(previous.slope * step))
    tolerance = 5e-7 * scale + 1e-6
    for _ in range(_MAX_NEWTON_ITERATIONS):
        if perf_counter() > deadline:
            raise ValueError("time_limit")
        response = plate.evaluate(estimate, tangent=True)
        if response.stiffness is None or not np.all(np.isfinite(response.internal_force)):
            raise ValueError("invalid_deformation")
        factor, pivot_ratio = _positive_factor(response.stiffness[free, :][:, free].tocsc())
        residual = response.internal_force[free]
        if np.linalg.norm(residual, np.inf) <= tolerance:
            pred_size = max(abs(step), float(np.linalg.norm(prediction, np.inf)))
            if np.linalg.norm(estimate - previous.displacement - prediction, np.inf) > (
                0.30 * pred_size
            ):
                raise ValueError("branch_prediction_error")
            return _equilibrium(estimate, response, factor, pivot_ratio, free, drive)

        correction = factor.solve(-residual)
        residual_norm = np.linalg.norm(residual)
        for fraction in (1.0, 0.5, 0.25, 0.125, 0.0625):
            trial = estimate.copy()
            trial[free] += fraction * correction
            trial_response = plate.evaluate(trial, tangent=False)
            if np.linalg.norm(trial_response.internal_force[free]) < residual_norm:
                estimate = trial
                break
        else:
            raise ValueError("newton_line_search_failed")
    raise ValueError("newton_iteration_limit")


def _sample(
    plate: _Plate,
    equilibrium: _Equilibrium,
    travel: float,
    target_index: int,
    free: np.ndarray,
    drive: np.ndarray,
    preceding_steps: int,
) -> dict:
    response = equilibrium.response
    weights = (response.energy_density * plate.volumes).ravel()
    stress = response.von_mises.ravel()
    total_energy = float(np.sum(weights))
    stress_sample = 0.0
    if total_energy > 0:
        sort = np.argsort(stress)
        cdf = np.cumsum(weights[sort])
        stress_sample = float(stress[sort[np.searchsorted(cdf, 0.95 * total_energy)]])
    return {
        "travel_mm": float(travel),
        "target_index": target_index,
        "force_n": -float(np.sum(response.internal_force[drive])),
        "stress_mpa": stress_sample,
        "peak_stress_mpa": float(np.max(stress)),
        "drive_dx_mm": float(np.mean(equilibrium.displacement[drive - 1])),
        "residual_n": float(np.linalg.norm(response.internal_force[free], np.inf)),
        "energy_n_mm": total_energy,
        "tangent_n_per_mm": equilibrium.slope,
        "min_tangent_pivot_ratio": equilibrium.pivot_ratio,
        "min_det_f": response.min_det,
        "substeps": preceding_steps,
    }


def trace_plate(
    polygon: Polygon,
    *,
    depth_mm: float,
    fixed_x_mm: float,
    drive_xy: tuple[float, float],
    drive_radius_mm: float,
    targets_mm: ArrayLike,
    resolution: int,
    young_mpa: float = 200000.0,
    poisson: float = 0.3,
    limits: PlateLimits | None = None,
) -> dict:
    """Trace stable equilibria under prescribed vertical travel at the output land.

    Coordinates are absolute and y points up. Travel and actuator force are positive
    downward. Both translations are clamped at the two outer x edges. Only vertical
    translation is prescribed in the drive disc, and the targets must start at zero.
    Later zero targets reset to the undeformed state, so independent sweeps in
    either direction can use the same mesh. Failed legs end at the last stable
    step and resume only at a reset. Call from the main thread for Gmsh.

    The force derivative can be negative on a branch stable under displacement
    control. Stability checks the free tangent at computed states. Stress is the
    strain-energy-weighted 95th percentile of Gauss-point Cauchy von Mises stress,
    paired with the sampled maximum. Both can depend on mesh and corner geometry.
    `limits` defaults to PlateLimits(), not to the environment.
    """
    limits = PlateLimits() if limits is None else limits
    result = {
        "resolved": False,
        "reason": "invalid_input",
        "nodes": 0,
        "elements": 0,
        "samples": [],
    }
    if not isinstance(polygon, Polygon) or polygon.is_empty or not polygon.is_valid:
        result["reason"] = "invalid_connected_polygon"
        return result
    try:
        targets = np.asarray(targets_mm, dtype=float)
        center = np.asarray(drive_xy, dtype=float)
        inputs = np.asarray(
            [depth_mm, fixed_x_mm, drive_radius_mm, young_mpa, poisson], dtype=float
        )
    except (TypeError, ValueError):
        return result
    if (
        targets.ndim != 1
        or not 1 <= len(targets) <= _MAX_TARGETS
        or targets[0] != 0
        or not np.all(np.isfinite(targets))
        or center.shape != (2,)
        or not np.all(np.isfinite(center))
        or not np.all(np.isfinite(inputs))
        or min(inputs[:4]) <= 0
        or not -1.0 < inputs[4] < 0.5
        or resolution not in (1, 2)
    ):
        return result
    depth_mm, fixed_x_mm, drive_radius_mm, young_mpa, poisson = inputs

    if limits.outline_excess(polygon):
        result["reason"] = "geometry_limit"
        return result
    xmin, _, xmax, _ = polygon.bounds
    edge_tol = max(1e-8, fixed_x_mm * 1e-8)
    if abs(xmin + fixed_x_mm) > edge_tol or abs(xmax - fixed_x_mm) > edge_tol:
        result["reason"] = "fixed_edges_unresolved"
        return result
    if not polygon.covers(Point(*center)):
        result["reason"] = "drive_land_unresolved"
        return result
    started = perf_counter()
    deadline = started + limits.max_seconds
    spec = FlexureMeshSpec(
        elements_across=resolution,
        bulk_size_mm=3.0,
        min_size_mm=0.07,
        anchor_size_mm=min(3.0, max(0.07, drive_radius_mm / 2)),
    )
    try:
        points, elements = graded_mesh(polygon, spec, [center])
    except Exception as exc:
        result["reason"] = str(exc) if str(exc) == "gmsh_unavailable" else "meshing_failed"
        return result
    result.update(nodes=len(points), elements=len(elements), mesh_seconds=perf_counter() - started)
    if len(points) > limits.max_nodes or len(elements) > limits.max_elements:
        result["reason"] = "mesh_size_limit"
        return result
    left = np.flatnonzero(np.abs(points[:, 0] + fixed_x_mm) <= edge_tol)
    right = np.flatnonzero(np.abs(points[:, 0] - fixed_x_mm) <= edge_tol)
    drive_nodes = np.flatnonzero(np.linalg.norm(points - center, axis=1) <= drive_radius_mm)
    if min(len(left), len(right)) < 3:
        result["reason"] = "fixed_edges_unresolved"
        return result
    fixed_nodes = np.concatenate((left, right))
    if len(drive_nodes) < 3 or np.intersect1d(drive_nodes, fixed_nodes).size:
        result["reason"] = "drive_land_unresolved"
        return result
    drive = 2 * drive_nodes + 1
    fixed = (2 * fixed_nodes[:, None] + np.arange(2)).ravel()
    free = np.setdiff1d(np.arange(2 * len(points)), np.concatenate((fixed, drive)))
    result.update(fixed_nodes=len(fixed_nodes), drive_nodes=len(drive_nodes))
    try:
        plate = _Plate(points, elements, depth_mm, young_mpa, poisson)
        displacement = np.zeros(plate.size)
        response = plate.evaluate(displacement, tangent=True)
        if response.stiffness is None:
            raise ValueError("degenerate_mesh")
        factor, pivot_ratio = _positive_factor(response.stiffness[free, :][:, free].tocsc())
        rest = _equilibrium(displacement, response, factor, pivot_ratio, free, drive)
    except ValueError as exc:
        result["reason"] = str(exc)
        return result
    samples = result["samples"]
    failures: list[dict] = []
    result["failures"] = failures
    samples.append(_sample(plate, rest, 0.0, 0, free, drive, 0))
    state = rest
    travel = 0.0
    steps = 0
    step_limit = _MAX_STEP_MM
    branch_failed = False
    for index, target in enumerate(targets[1:], start=1):
        if target == 0:
            samples.append(_sample(plate, rest, 0.0, index, free, drive, 0))
            state = rest
            travel = 0.0
            step_limit = _MAX_STEP_MM
            branch_failed = False
            continue
        if branch_failed:
            continue
        preceding_steps = steps
        while abs(target - travel) > 1e-12:
            if steps >= _MAX_STEPS or perf_counter() > deadline:
                result.update(
                    reason="step_limit" if steps >= _MAX_STEPS else "time_limit",
                    reached_travel_mm=travel,
                    target_travel_mm=float(target),
                    wall_seconds=perf_counter() - started,
                )
                return result
            difference = float(target - travel)
            step = float(np.copysign(min(step_limit, abs(difference)), difference))
            next_travel = travel + step
            try:
                state = _advance(plate, state, next_travel, step, free, drive, deadline)
            except ValueError as exc:
                if abs(step) < 2 * _MIN_STEP_MM or str(exc) == "time_limit":
                    failure = {
                        "reason": str(exc),
                        "reached_travel_mm": travel,
                        "target_travel_mm": float(target),
                        "target_index": index,
                    }
                    failures.append(failure)
                    branch_failed = True
                    break
                step_limit = abs(step) / 2
                continue
            travel = next_travel
            steps += 1
            step_limit = min(_MAX_STEP_MM, step_limit * 1.5)
        if not branch_failed:
            samples.append(
                _sample(plate, state, target, index, free, drive, steps - preceding_steps)
            )
    if failures:
        result.update(
            reason=failures[0]["reason"],
            reached_travel_mm=failures[0]["reached_travel_mm"],
            target_travel_mm=failures[0]["target_travel_mm"],
        )
    else:
        result.update(resolved=True, reason="complete")
    result["wall_seconds"] = perf_counter() - started
    return result
