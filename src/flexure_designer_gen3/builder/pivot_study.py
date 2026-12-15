"""Finite-angle, rotation-controlled screening of a two-leaf remote pivot."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, cos, radians, sin, tan
from typing import Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from scipy.linalg import eigh, solve
from scipy.optimize import brentq

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_corotational import corotational_internal_force_and_tangent
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError

_COARSE_SEGMENTS = 8
_FINE_SEGMENTS = 16
_MIN_RELATIVE_STIFFNESS = 1e-5
_QUARTER_TURN = np.array([[0.0, -1.0], [1.0, 0.0]])
_ASSUMPTIONS = (
    "Two uniform linearly elastic Euler–Bernoulli leaves with fixed ground clamps "
    "and exact rigid platform attachments. The target is a virtual point fixed to the platform.",
    "Quasistatic in-plane sweep from unloaded rest in both directions. The actuator "
    "prescribes the angle and applies a pure moment, with both translations free.",
    "Stability is checked for in-plane translation and internal leaf modes at held angles. "
    "The screen uses sampled equilibria on two beam meshes and an angular resolution check.",
    "The compensated variant adjusts the aim to cancel the rest-angle centre offset in the "
    "beam model, keeping the platform attachment spacing fixed.",
    "The screen excludes yield, fatigue, out-of-plane motion, clearance, contact and fabrication.",
)


class PivotRequest(BaseModel):
    """Geometry and signed sweep magnitude in millimetres and degrees."""

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", frozen=True)

    angle_deg: float = Field(1.0, gt=0, le=25)
    allowable_drift_mm: float = Field(0.02, gt=0)
    remote_center_offset_mm: float = Field(30.0, ge=5, le=100)
    convergence_half_angle_deg: float = Field(16.69924423399362, ge=5, le=45)
    blade_len_mm: float = Field(20.0, ge=8, le=80)
    blade_t_mm: float = Field(0.5, ge=0.1, le=3)
    out_of_plane_thickness_mm: float = Field(3.0, ge=0.2, le=30)
    youngs_modulus_mpa: float = Field(210000.0, ge=1000, le=1e6)

    @model_validator(mode="after")
    def require_slender_leaves(self) -> Self:
        if self.blade_len_mm < 12 * self.blade_t_mm:
            raise ValueError("Leaf length must be at least twelve times its in-plane thickness.")
        return self


@dataclass(frozen=True)
class _Geometry:
    attach: np.ndarray
    ground: np.ndarray
    target: np.ndarray
    aim: np.ndarray

    @classmethod
    def from_request(cls, request: PivotRequest, aim_offset: float) -> Self:
        offset = request.remote_center_offset_mm
        half_width = offset * tan(radians(request.convergence_half_angle_deg))
        attach = np.array([[-half_width, 0.0], [half_width, 0.0]])
        target = np.array([0.0, -offset])
        aim = np.array([0.0, -aim_offset])
        rays = attach - aim
        ground = attach + request.blade_len_mm * rays / np.linalg.norm(rays, axis=1)[:, None]
        return cls(attach, ground, target, aim)

    def as_dict(self) -> dict:
        return {
            "target_mm": self.target.tolist(),
            "aim_mm": self.aim.tolist(),
            "platform_origin_mm": [0.0, 0.0],
            "leaves": [
                {"ground_mm": ground.tolist(), "attach_mm": attach.tolist()}
                for ground, attach in zip(self.ground, self.attach, strict=True)
            ],
        }


@dataclass(frozen=True)
class _Pose:
    angle: float
    free: np.ndarray
    free_derivative: np.ndarray
    displacement: np.ndarray
    drift: np.ndarray
    drift_derivative: np.ndarray
    instantaneous_center: np.ndarray
    torque: float
    relative_stiffness: float
    residual: float


def _rotation(angle: float) -> np.ndarray:
    c, s = cos(angle), sin(angle)
    return np.array([[c, -s], [s, c]])


class _Frame:
    """The two leaf meshes share the two rigid platform translations."""

    def __init__(self, request: PivotRequest, geometry: _Geometry, segments: int) -> None:
        self.geometry = geometry
        self.n_nodes = segments + 1
        self.nodes = np.array(
            [
                np.linspace(ground, attach, self.n_nodes)
                for ground, attach in zip(geometry.ground, geometry.attach, strict=True)
            ]
        )
        area = request.out_of_plane_thickness_mm * request.blade_t_mm
        inertia = area * request.blade_t_mm**2 / 12
        # Scale the residual tolerance with section stiffness so multiplying
        # E or sheet thickness does not change the kinematic screen.
        self.residual_tolerance = 1e-12 * request.youngs_modulus_mpa * area
        nodes = []
        elements = []
        for leaf, positions in enumerate(self.nodes):
            for i, (x, y) in enumerate(positions):
                nodes.append(NonlinearNode(f"{leaf}_{i}", float(x), float(y), "leaf", i == 0))
            for i in range(segments):
                elements.append(
                    CorotationalBeamElement(
                        name=f"leaf_{leaf}_{i}",
                        node_a=f"{leaf}_{i}",
                        node_b=f"{leaf}_{i + 1}",
                        E_mpa=request.youngs_modulus_mpa,
                        area_mm2=area,
                        inertia_mm4=inertia,
                        length_mm=request.blade_len_mm / segments,
                        family="blade",
                        blade_count=1,
                    )
                )
        self.model = NonlinearModel(tuple(nodes), tuple(elements), "", "", (), (), "parametric", ())
        dofs = np.arange(3 * len(nodes)).reshape(2, self.n_nodes, 3)
        self.tips = dofs[:, -1]
        interior = dofs[:, 1:-1].reshape(-1)

        # u(q, angle) = lift @ q + imposed(angle). Interior rotations use leaf-length
        # scaling so the reduced residual has force units in all components.
        self.lift = np.zeros((dofs.size, 2 + interior.size))
        self.lift[self.tips[:, 0], 0] = 1
        self.lift[self.tips[:, 1], 1] = 1
        self.lift[interior, np.arange(2, self.lift.shape[1])] = np.tile(
            [1, 1, 1 / request.blade_len_mm], interior.size // 3
        )
        self.rest_free = np.zeros(self.lift.shape[1])
        _, _, _, self.rest_tangent = self._evaluate(self.rest_free, np.zeros(dofs.size))

    def _evaluate(
        self, free: np.ndarray, imposed: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        displacement = self.lift @ free + imposed
        force, tangent = corotational_internal_force_and_tangent(self.model, displacement)
        return displacement, force, tangent, self.lift.T @ tangent @ self.lift

    def pose(self, angle: float, initial_free: np.ndarray) -> _Pose:
        rotation = _rotation(angle)
        rotated_attach = self.geometry.attach @ rotation.T
        imposed = np.zeros(self.lift.shape[0])
        imposed[self.tips[:, :2]] = rotated_attach - self.geometry.attach
        imposed[self.tips[:, 2]] = angle
        imposed_derivative = np.zeros_like(imposed)
        imposed_derivative[self.tips[:, :2]] = rotated_attach @ _QUARTER_TURN.T
        imposed_derivative[self.tips[:, 2]] = 1

        try:
            free, displacement, force, tangent, reduced, residual = self._equilibrate(
                initial_free, imposed
            )
            minimum = float(
                eigh(reduced, self.rest_tangent, subset_by_index=[0, 0], eigvals_only=True)[0]
            )
            if minimum <= _MIN_RELATIVE_STIFFNESS:
                raise ValueError("The held-angle equilibrium loses in-plane stability.")
            # Differentiate projected equilibrium to find the pose tangent. The
            # block spans both platform translations and every internal leaf DOF.
            derivative = solve(reduced, -self.lift.T @ tangent @ imposed_derivative, assume_a="pos")
        except (np.linalg.LinAlgError, LinearSolveError) as exc:
            raise ValueError("The held-angle equilibrium tangent could not be resolved.") from exc

        rotated_target = rotation @ self.geometry.target
        drift = free[:2] + (rotated_target - self.geometry.target)
        drift_derivative = derivative[:2] + _QUARTER_TURN @ rotated_target
        instant_center = free[:2] + _QUARTER_TURN @ derivative[:2]
        torque = float(force @ imposed_derivative)
        return _Pose(
            angle,
            free,
            derivative,
            displacement,
            drift,
            drift_derivative,
            instant_center,
            torque,
            minimum,
            residual,
        )

    def _equilibrate(
        self, initial_free: np.ndarray, imposed: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
        free = initial_free
        displacement, force, tangent, reduced = self._evaluate(free, imposed)
        projected = self.lift.T @ force
        for _ in range(18):
            residual = float(np.linalg.norm(projected, ord=np.inf))
            if residual <= self.residual_tolerance:
                return free, displacement, force, tangent, reduced, residual
            step = solve(reduced, -projected, assume_a="sym")
            for backtrack in range(8):
                trial_free = free + 2.0 ** (-backtrack) * step
                trial = self._evaluate(trial_free, imposed)
                trial_projected = self.lift.T @ trial[1]
                if np.linalg.norm(trial_projected, ord=np.inf) < residual:
                    free, projected = trial_free, trial_projected
                    displacement, force, tangent, reduced = trial
                    break
            else:
                raise ValueError("The held-angle equilibrium iteration stalled.")
        raise ValueError("The held-angle equilibrium did not converge.")

    def sweep(self, edge: float, steps_per_side: int) -> list[_Pose]:
        rest = self.pose(0.0, self.rest_free)

        def branch(end: float) -> list[_Pose]:
            poses = [rest]
            for angle in np.linspace(0.0, end, steps_per_side + 1)[1:]:
                previous = poses[-1]
                predicted = previous.free + (angle - previous.angle) * previous.free_derivative
                try:
                    poses.append(self.pose(float(angle), predicted))
                except ValueError as exc:
                    raise ValueError(f"At {np.degrees(angle):.3f}°: {exc}") from exc
            return poses

        return branch(-edge)[:0:-1] + branch(edge)

    def sample(self, pose: _Pose) -> dict:
        node_translation = pose.displacement.reshape(2, self.n_nodes, 3)[:, :, :2]
        return {
            "angle_deg": float(np.degrees(pose.angle)),
            "drift_mm": float(np.linalg.norm(pose.drift)),
            "target_position_mm": (self.geometry.target + pose.drift).tolist(),
            "platform_translation_mm": pose.free[:2].tolist(),
            "instantaneous_center_mm": pose.instantaneous_center.tolist(),
            "actuation_torque_n_mm": pose.torque,
            "leaves_mm": (self.nodes + node_translation).tolist(),
        }


def _compensated_aim(request: PivotRequest) -> float:
    """Find the geometric aim that centres the infinitesimal response at rest."""
    offset = request.remote_center_offset_mm

    def error(aim_offset: float) -> float:
        geometry = _Geometry.from_request(request, aim_offset)
        # One Euler–Bernoulli element per leaf gives the exact linear tip law
        # with end forces and couples. The finite sweep still uses both meshes.
        frame = _Frame(request, geometry, 1)
        rest = frame.pose(0.0, frame.rest_free)
        return float(rest.instantaneous_center[1] - geometry.target[1])

    low, high = 0.5 * offset, 2 * offset
    if error(low) * error(high) > 0:
        raise ValueError("The beam model could not centre the rest response within the aim range.")
    return float(brentq(error, low, high, xtol=1e-11))


def _run_variant(request: PivotRequest, variant_id: str, label: str) -> dict:
    mesh_sizes = [_COARSE_SEGMENTS, _FINE_SEGMENTS]
    # The midpoint shift under angular refinement is checked in addition to the
    # spatial mesh shift. Each half sweep uses paired intervals of <= 0.25 deg.
    steps = 2 * max(8, ceil(request.angle_deg / 0.5))
    result = {
        "id": variant_id,
        "label": label,
        "passed": False,
        "resolved": False,
        "reason": "",
        "max_drift_mm": None,
        "max_drift_angle_deg": None,
        "screened_drift_mm": None,
        "rest_center_offset_mm": None,
        "max_instantaneous_center_migration_mm": None,
        "aim_offset_mm": None,
        "mesh_agreement_mm": None,
        "angular_resolution_mm": None,
        "min_relative_stiffness": None,
        "max_equilibrium_residual_n": None,
        "mesh_segments_per_leaf": mesh_sizes,
        "sample_spacing_deg": request.angle_deg / steps,
        "geometry": None,
        "samples": [],
    }
    try:
        aim_offset = request.remote_center_offset_mm
        if variant_id == "compensated":
            aim_offset = _compensated_aim(request)
        geometry = _Geometry.from_request(request, aim_offset)
        result.update(aim_offset_mm=aim_offset, geometry=geometry.as_dict())
        edge = radians(request.angle_deg)
        coarse = _Frame(request, geometry, mesh_sizes[0]).sweep(edge, steps)
        frame = _Frame(request, geometry, mesh_sizes[1])
        fine = frame.sweep(edge, steps)
    except ValueError as exc:
        result["reason"] = str(exc)
        return result

    fine_drift = np.array([pose.drift for pose in fine])
    coarse_drift = np.array([pose.drift for pose in coarse])
    mesh_error = float(np.linalg.norm(fine_drift - coarse_drift, axis=1).max())
    # A coarse angular mesh would miss the midpoint. Check its cubic Hermite
    # estimate against the midpoint actually solved on the dense angle mesh.
    gradient = np.array([pose.drift_derivative for pose in fine])
    spacing = edge / steps
    midpoints = (fine_drift[:-2:2] + fine_drift[2::2]) / 2
    midpoints += spacing * (gradient[:-2:2] - gradient[2::2]) / 4
    midpoint_error = float(np.linalg.norm(midpoints - fine_drift[1::2], axis=1).max())
    magnitudes = np.linalg.norm(fine_drift, axis=1)
    peak = int(np.argmax(magnitudes))
    maximum = float(magnitudes[peak])
    # Include any interior peak of the fine angular interpolant by bounding
    # its radial displacement with the cubic's Bézier control points.
    forward_controls = fine_drift[:-1] + spacing * gradient[:-1] / 3
    backward_controls = fine_drift[1:] - spacing * gradient[1:] / 3
    interpolant_bound = max(
        maximum,
        float(np.linalg.norm(forward_controls, axis=1).max()),
        float(np.linalg.norm(backward_controls, axis=1).max()),
    )
    angular_error = midpoint_error + interpolant_bound - maximum
    screened_drift = maximum + mesh_error + angular_error
    resolved = max(mesh_error, angular_error) <= max(1e-6, 0.02 * maximum)
    passed = resolved and screened_drift <= request.allowable_drift_mm
    if not resolved:
        reason = "The drift estimate did not agree across the beam meshes or angular resolutions."
    elif passed:
        reason = "The sampled drift plus the resolution differences stays within the limit."
    else:
        reason = "The drift screen exceeds the allowable displacement."
    rest_center = fine[steps].instantaneous_center
    result.update(
        passed=passed,
        resolved=resolved,
        reason=reason,
        max_drift_mm=maximum,
        max_drift_angle_deg=float(np.degrees(fine[peak].angle)),
        screened_drift_mm=screened_drift,
        rest_center_offset_mm=float(np.linalg.norm(rest_center - geometry.target)),
        max_instantaneous_center_migration_mm=max(
            float(np.linalg.norm(pose.instantaneous_center - rest_center)) for pose in fine
        ),
        mesh_agreement_mm=mesh_error,
        angular_resolution_mm=angular_error,
        min_relative_stiffness=min(pose.relative_stiffness for pose in coarse + fine),
        max_equilibrium_residual_n=max(pose.residual for pose in coarse + fine),
        samples=[frame.sample(pose) for pose in fine],
    )
    return result


def study(request: PivotRequest) -> dict:
    """Compare a geometrically aimed pivot to one centred at infinitesimal stroke."""
    variants = [
        _run_variant(request, "nominal", "Nominal aim"),
        _run_variant(request, "compensated", "Compensated aim"),
    ]
    preferred = min(
        (variant for variant in variants if variant["resolved"]),
        key=lambda variant: variant["screened_drift_mm"],
        default=None,
    )
    return {
        "request": request.model_dump(),
        "assumptions": list(_ASSUMPTIONS),
        "variants": variants,
        "recommended_variant": preferred["id"] if preferred else None,
    }
