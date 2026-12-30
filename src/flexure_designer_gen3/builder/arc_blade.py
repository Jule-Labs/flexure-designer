"""Circular-arc blade represented by straight, stress-free beam chords."""

from __future__ import annotations

import io
import math
import sys
from dataclasses import dataclass
from numbers import Real
from operator import index

from flexure_designer_gen3.builder.fragments import namespace
from flexure_designer_gen3.builder.variable_section import BeamSegment, SteppedChain
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearNode


def _cut_dxf(*contours: list[tuple[float, float, float]]) -> bytes:
    """Write closed CUT polylines from (x, y, bulge) vertices in millimetres."""
    from ezdxf import units
    from ezdxf.filemanagement import new

    doc = new("R2000", units=units.MM)
    doc.layers.add("CUT", color=1)
    model = doc.modelspace()
    for contour in contours:
        model.add_lwpolyline(contour, format="xyb", close=True, dxfattribs={"layer": "CUT"})
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


@dataclass(frozen=True)
class ArcBlade:
    """Uniform circular blade with a centreline radius and signed sweep.

    The centreline starts at (0, 0), tangent to +X. A positive sweep
    bends toward +Y; a negative sweep mirrors it across the X axis.
    """

    radius_mm: float
    sweep_deg: float
    thickness_mm: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.radius_mm) and self.radius_mm > 0):
            raise ValueError("radius_mm must be finite and positive")
        if not (math.isfinite(self.sweep_deg) and 0 < abs(self.sweep_deg) <= 180):
            raise ValueError("sweep_deg must satisfy 0 < abs(sweep_deg) <= 180")
        if not (math.isfinite(self.thickness_mm) and 0 < self.thickness_mm / 2 < self.radius_mm):
            raise ValueError("thickness_mm must be finite and positive with positive inner radius")

    @property
    def length_mm(self) -> float:
        """Continuous centreline arc length."""
        return self.radius_mm * math.radians(abs(self.sweep_deg))

    def segments_for_error(self, max_error_mm: float) -> int:
        """Smallest chain count meeting the nominal centreline chord error in mm."""
        if (
            isinstance(max_error_mm, bool)
            or not isinstance(max_error_mm, Real)
            or not math.isfinite(max_error_mm)
            or max_error_mm <= 0
        ):
            raise ValueError("max_error_mm must be finite and positive")
        sweep = math.radians(abs(self.sweep_deg))

        def meets_limit(count: int) -> bool:
            # Midpoint sagitta R(1 - cos(sweep / 2n)), stable at small angles.
            sine = math.sin(sweep / (4 * count))
            return self.radius_mm * sine * (2 * sine) <= max_error_mm

        # An n-element chain needs n + 1 nodes. Find a bracket without
        # creating any nodes, then search the monotone error on integer counts.
        low, high = 1, 2
        while not meets_limit(high):
            if high == sys.maxsize - 1:
                raise ValueError("max_error_mm requires too many nodes for a chain")
            low, high = high, min(high * 2, sys.maxsize - 1)
        while high - low > 1:
            mid = (low + high) // 2
            if meets_limit(mid):
                high = mid
            else:
                low = mid
        return high

    def _sector_vertices(
        self, inner_offset: float, outer_offset: float
    ) -> list[tuple[float, float, float]]:
        """Closed DXF sector, offsets measured radially out from the centreline."""
        outer = self.radius_mm + outer_offset
        inner = self.radius_mm + inner_offset
        direction = math.copysign(1.0, self.sweep_deg)
        angle = math.radians(abs(self.sweep_deg))
        # DXF bulge encodes the signed sweep to the next vertex. Return along
        # the inner edge in reverse. The two end faces have zero bulge.
        bulge = direction * math.tan(angle / 4)
        sine = 0.0 if abs(self.sweep_deg) == 180 else math.sin(angle)
        rise = 2 * math.sin(angle / 2) ** 2

        def end(r: float, offset: float) -> tuple[float, float]:
            return r * sine, direction * (offset + r * rise)

        outer_end = end(outer, -outer_offset)
        inner_end = end(inner, -inner_offset)
        if (
            not 0 < inner < outer
            or not bulge
            or not all(map(math.isfinite, (*outer_end, *inner_end, outer)))
            or outer_end == inner_end
            or outer_end == (0, -direction * outer_offset)
            or inner_end == (0, -direction * inner_offset)
        ):
            raise ValueError("Arc dimensions cannot be represented in the DXF outline")

        return [
            (0, -direction * outer_offset, bulge),
            (*outer_end, 0),
            (*inner_end, -bulge),
            (0, -direction * inner_offset, 0),
        ]

    def outline_dxf_bytes(self) -> bytes:
        """Nominal blade in mm, with circular sides and radial ends on CUT."""
        half = self.thickness_mm / 2
        return _cut_dxf(self._sector_vertices(-half, half))

    def chain(
        self,
        n_segments: int,
        *,
        E_mpa: float,
        depth_mm: float,
        instance_id: str,
    ) -> SteppedChain:
        """Build equally spaced nodes and uniform Euler-Bernoulli chord elements.

        Segment stations measure cumulative chord length; element rest lengths
        are their actual node distances so the initial curved shape is stress-free.
        Assign boundary conditions on the returned nodes. Solve the assembled frame.
        The straight-axis stepped_compliance formula does not apply to a curved chain.
        """
        n = index(n_segments)
        if n < 2:
            raise ValueError("n_segments must be >= 2")
        if not (math.isfinite(E_mpa) and E_mpa > 0 and math.isfinite(depth_mm) and depth_mm > 0):
            raise ValueError("E_mpa and depth_mm must be finite and positive")

        sweep = math.radians(abs(self.sweep_deg))
        direction = math.copysign(1.0, self.sweep_deg)
        nodes = []
        for i in range(n + 1):
            angle = sweep * i / n
            role = "blade_start" if i == 0 else "blade_end" if i == n else "blade_interior"
            nodes.append(
                NonlinearNode(
                    name=namespace(instance_id, f"n{i}"),
                    x_mm=self.radius_mm * math.sin(angle),
                    y_mm=direction * self.radius_mm * (2 * math.sin(angle / 2) ** 2),
                    role=role,
                    fixed=False,
                )
            )

        elements = []
        segments = []
        station = 0.0
        for i, (a, b) in enumerate(zip(nodes[:-1], nodes[1:], strict=True)):
            length = math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm)
            if not math.isfinite(length) or length <= 0:
                raise ValueError("Degenerate chord length")
            segments.append(BeamSegment(station, station + length, self.thickness_mm))
            station += length
            elements.append(
                CorotationalBeamElement(
                    name=namespace(instance_id, f"e{i}"),
                    node_a=a.name,
                    node_b=b.name,
                    E_mpa=E_mpa,
                    area_mm2=self.thickness_mm * depth_mm,
                    inertia_mm4=depth_mm * self.thickness_mm**3 / 12.0,
                    length_mm=length,
                    family="blade",
                    blade_count=1,
                )
            )
        return SteppedChain(tuple(nodes), tuple(elements), tuple(segments))
