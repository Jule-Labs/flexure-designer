"""Linear actuator equilibrium and refinement checks for combined stage loads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.realized_mesh import _Factor


@dataclass(frozen=True)
class DriveResponse:
    """Work-conjugate axial compliance for the distributed actuator pad forces."""

    vectors: np.ndarray
    fields: np.ndarray
    compliance: np.ndarray
    total_compliance: np.ndarray

    @classmethod
    def from_pads(
        cls, factor: _Factor, weights: np.ndarray, axes: np.ndarray, stack_k: float | None
    ) -> DriveResponse:
        vectors = (weights[:, :, None] * axes[:, None, :]).reshape(len(weights), -1)
        fields = np.array(
            [factor.solve(weight, axis) for weight, axis in zip(weights, axes, strict=True)]
        )
        compliance = vectors @ fields.T
        if not np.isfinite(compliance).all() or np.any(compliance.diagonal() <= 0):
            raise RuntimeError("The actuator pads have no finite positive axial compliance.")
        compliance = (compliance + compliance.T) / 2
        total = compliance if stack_k is None else compliance + np.eye(len(weights)) / stack_k
        return cls(vectors, fields, compliance, total)

    def solve(
        self, command: np.ndarray, applied: np.ndarray | None = None
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return the nodal displacement (mm) and actuator forces (N).

        For a piezo the command splits into plate motion and compression
        of its own spring. For a prescribed input all the command becomes
        plate motion. Applied displacement comes from a load on the bare plate.
        """
        if applied is not None:
            command = command - self.vectors @ applied
        forces = np.linalg.solve(self.total_compliance, command)
        displacement = forces @ self.fields
        if applied is not None:
            displacement += applied
        return displacement.reshape(-1, 2), forces

    def couple_correction(self, response: np.ndarray) -> float:
        extension = self.vectors @ response
        return float(extension @ np.linalg.solve(self.total_compliance, extension))


def _changes(coarse: dict, fine: dict, floors: dict, relative_tolerance: float) -> dict:
    return {
        key: {
            "change": abs(fine[key] - coarse[key]),
            "tolerance": max(minimum, relative_tolerance * abs(fine[key])),
        }
        for key, minimum in floors.items()
        if fine.get(key) is not None
    }


def compare_cases(
    coarse: dict,
    fine: dict,
    stroke: float,
    *,
    relative_tolerance: float,
    mesh_agrees: bool,
    stress_tolerance: float,
) -> dict:
    """Check each endpoint and each actuator, with absolute floors near zero."""
    report = {}
    converged = mesh_agrees
    directions = ("extension", "contraction")
    force_floor = 1e-6 * max(abs(fine[direction]["force"]) for direction in directions)
    for direction in directions:
        lo, hi = coarse[direction], fine[direction]
        # Use the known drive command as a scale even if a dead load cancels
        # all mean output travel at one of the endpoints.
        motion_floor = max(0.001 * stroke, 1e-6)
        length = hi["samples"][-1]["x"] - hi["samples"][0]["x"]
        changes = _changes(
            lo,
            hi,
            {
                "travel_mm": motion_floor,
                "tilt": 1e6 * motion_floor / length,
                "bow": 1e3 * motion_floor,
                "spread_um": 1e3 * motion_floor,
                "rail_side_um": 1e3 * motion_floor,
                "input_mm": 1e-6 * stroke,
                "input_side_um": 0.001,
            },
            relative_tolerance,
        )
        if not hi["stacks"]:
            changes.update(_changes(lo, hi, {"force": force_floor}, relative_tolerance))
        changes.update(_changes(lo, hi, {"neck_stress": 1e-6}, stress_tolerance))
        stack_changes = [
            _changes(
                left,
                right,
                {
                    "force": force_floor,
                    "input_mm": 1e-6 * stroke,
                    "side_um": 0.001,
                    "face_side_um": 0.001,
                    "seat_skew": 0.001,
                    "seat_rotation_mrad": 0.0001,
                },
                relative_tolerance,
            )
            for left, right in zip(lo["stacks"], hi["stacks"], strict=True)
        ]
        agrees = mesh_agrees and all(
            item["change"] <= item["tolerance"]
            for reading in (changes, *stack_changes)
            for item in reading.values()
        )
        report[direction] = {
            "converged": agrees,
            "changes": changes,
            "stack_changes": stack_changes,
        }
        converged = converged and agrees
    return {**report, "converged": converged}
