"""Portable, single-drive targets for editing and comparing Freeform revisions."""

from math import degrees
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from .composition import Composition


class BeamBrief(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    version: Literal[1] = 1
    stroke: float = Field(gt=0, le=100)
    ratio: float = Field(gt=0, le=10000)
    tolerance: float = Field(gt=0, lt=100)
    direction: Literal["same", "opposite", "unchecked"] = "unchecked"
    max_force: float | None = Field(default=None, gt=0)
    max_stress: float | None = Field(default=None, gt=0)
    max_drift: float | None = Field(default=None, gt=0)
    max_rotation_deg: float | None = Field(default=None, gt=0)
    min_cross: float | None = Field(default=None, gt=0)
    min_z: float | None = Field(default=None, gt=0)
    min_cross_n_mm: float | None = Field(default=None, gt=0)
    min_z_n_mm: float | None = Field(default=None, gt=0)
    max_travel_n_mm: float | None = Field(default=None, gt=0)
    input_id: str
    output_id: str
    mounts: list[str] = Field(min_length=1)
    input_axis: Literal["x", "y"]
    output_axis: Literal["x", "y"]

    def bind(self, comp: "Composition") -> None:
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
