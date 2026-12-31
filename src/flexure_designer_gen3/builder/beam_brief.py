"""Portable, single-drive targets for editing and comparing Freeform revisions."""

from math import degrees
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class BeamBrief(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    version: Literal[1] = Field(1, description="Beam brief schema version.")
    stroke: float = Field(gt=0, le=100, description="Imposed input travel in mm.")
    ratio: float = Field(
        gt=0,
        le=10000,
        description="Input travel / output travel (dimensionless). Below 1 amplifies motion.",
    )
    tolerance: float = Field(gt=0, lt=100, description="Allowed relative ratio error in percent.")
    direction: Literal["same", "opposite", "unchecked"] = Field(
        "unchecked",
        description="Required output direction relative to positive input along the selected axes.",
    )
    max_force: float | None = Field(default=None, gt=0, description="Maximum input force in N.")
    max_stress: float | None = Field(default=None, gt=0, description="Maximum beam stress in MPa.")
    max_drift: float | None = Field(
        default=None,
        gt=0,
        description="Maximum transverse output drift as a percentage (%) of output travel.",
    )
    max_rotation_deg: float | None = Field(
        default=None, gt=0, description="Maximum absolute output tilt in degrees."
    )
    min_cross: float | None = Field(
        default=None,
        gt=0,
        description="Minimum transverse stiffness as a multiple of travel stiffness.",
    )
    min_z: float | None = Field(
        default=None,
        gt=0,
        description="Minimum out-of-plane stiffness as a multiple of travel stiffness.",
    )
    min_cross_n_mm: float | None = Field(
        default=None, gt=0, description="Minimum transverse stiffness in N/mm."
    )
    min_z_n_mm: float | None = Field(
        default=None, gt=0, description="Minimum out-of-plane stiffness in N/mm."
    )
    max_travel_n_mm: float | None = Field(
        default=None, gt=0, description="Maximum travel stiffness in N/mm."
    )
    input_id: str = Field(description="Input anchor ID.")
    output_id: str = Field(description="Output anchor ID.")
    mounts: list[str] = Field(min_length=1, description="IDs of all mount anchors.")
    input_axis: Literal["x", "y"] = Field(description="Axis of applied input travel.")
    output_axis: Literal["x", "y"] = Field(description="Axis of measured output travel.")

    def bind(self, comp):
        ports = [(a.id, a.role) for a in comp.anchors]
        expected = [(self.input_id, "input"), (self.output_id, "output")]
        expected.extend((name, "mount") for name in self.mounts)
        if sorted(ports) != sorted(expected) or len({p[0] for p in ports}) != len(ports):
            raise ValueError("The named ports changed. Assign mounts, input and output again.")
        for a in comp.anchors:
            if (a.role == "input" and a.force_axis != self.input_axis) or (
                a.role == "output" and a.motion_axis != self.output_axis
            ):
                raise ValueError("A motion axis changed. Reassign the brief to these ports.")

    def usage(self, comp, metrics):
        from .stiffness_map import stiffness_map

        self.bind(comp)
        actual = "same" if metrics["output_sign"] > 0 else "opposite"
        usage = {"ratio": abs(metrics["ratio"] / self.ratio - 1) * 100 / self.tolerance}
        if self.direction != "unchecked" and actual != self.direction:
            usage["direction"] = 2.0
        for key in ("force", "stress", "drift"):
            limit = getattr(self, "max_" + key)
            if limit is not None:
                usage[key] = abs(metrics[key]) / limit
        if self.max_rotation_deg is not None:
            usage["tilt"] = abs(degrees(metrics["tilt"] * 1e-6)) / self.max_rotation_deg
        limits = (
            self.min_cross,
            self.min_z,
            self.min_cross_n_mm,
            self.min_z_n_mm,
            self.max_travel_n_mm,
        )
        if any(value is not None for value in limits):
            k = stiffness_map(comp, travel_axis=self.output_axis).k
            axial = k[self.output_axis]
            cross = k["y" if self.output_axis == "x" else "x"]
            if not all(v is not None and v > 0 for v in (axial, cross, k["z"])):
                raise ValueError("Output stiffness unresolved. Check mounts and interfaces.")
            metrics.update(
                cross=cross / axial, z=k["z"] / axial, k_cross=cross, k_z=k["z"], k_travel=axial
            )
            for key, limit in zip(
                ("cross", "z", "k_cross", "k_z", "k_travel"), limits, strict=True
            ):
                if limit is not None:
                    usage[key] = metrics[key] / limit if key == "k_travel" else limit / metrics[key]
        return usage

    def compare(self, comp):
        from .freeform_seed import evaluate

        self.bind(comp)
        metrics = evaluate(comp, self.stroke)
        usage = self.usage(comp, metrics)
        metrics["direction"] = (
            "unchecked"
            if self.direction == "unchecked"
            else "contradiction"
            if "direction" in usage
            else "verified"
        )
        metrics["failed"] = [name for name, fraction in usage.items() if fraction > 1]
        return metrics
