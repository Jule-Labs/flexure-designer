"""Resource limits of the indexer plate check, set per server with environment variables.

The limits only decide whether a plate solve starts and when it stops. They never
change a resolved trace, so they are kept out of `plane_motion.py`, whose source is
part of the plate signature. Changing a limit therefore leaves the recorded traces
valid. Convergence and verification criteria stay in `plane_motion` and
`indexer_plate` and are not configurable.

The outline checks run before meshing, which took about 1 s for every indexer outline
measured, up to 4442 mm perimeter and 258 mm extent. The node, element and time limits
bound the solve, which is where the cost is. Measured costs are in issue #8: the
3253 mm aluminium layout needs 27 852 nodes and 45 s on mesh 2, and 59 222 nodes
took 87 s and 951 MiB. The outline defaults cover every `indexer.Cell` span. The
solve limits are the ones the plate check has always used.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields

# Field, environment variable and default.
_SETTINGS = (
    ("max_extent_mm", "FLEXURE_PLATE_MAX_EXTENT_MM", 300.0),
    ("max_vertices", "FLEXURE_PLATE_MAX_VERTICES", 3000),
    ("max_perimeter_mm", "FLEXURE_PLATE_MAX_PERIMETER_MM", 5000.0),
    ("max_nodes", "FLEXURE_PLATE_MAX_NODES", 36000),
    ("max_elements", "FLEXURE_PLATE_MAX_ELEMENTS", 17500),
    ("max_seconds", "FLEXURE_PLATE_MAX_SECONDS", 150.0),  # per mesh level
)
ENVIRONMENT = {name: env for name, env, _ in _SETTINGS}
# A mesh that took more than half of the time limit, or came within 10% of the node or
# element limit, is reported, so the user knows that a larger design may be refused.
# The fine meshes of the shipped examples use 71-93% of the node limit in about 40 s.
WARN_TIME_FRACTION = 0.5
WARN_SIZE_FRACTION = 0.9


@dataclass(frozen=True)
class PlateLimits:
    max_extent_mm: float = _SETTINGS[0][2]
    max_vertices: int = _SETTINGS[1][2]
    max_perimeter_mm: float = _SETTINGS[2][2]
    max_nodes: int = _SETTINGS[3][2]
    max_elements: int = _SETTINGS[4][2]
    max_seconds: float = _SETTINGS[5][2]

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if not value > 0 or value == float("inf"):
                raise ValueError(f"{ENVIRONMENT[field.name]} must be a positive finite number.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> PlateLimits:
        """Defaults, overridden by any FLEXURE_PLATE_MAX_* variable that is set."""
        environ = os.environ if environ is None else environ
        values = {}
        for name, env, default in _SETTINGS:
            text = environ.get(env, "").strip()
            if not text:
                continue
            try:
                values[name] = type(default)(float(text) if isinstance(default, float) else text)
            except ValueError:
                raise ValueError(f"{env} must be a number, not {text!r}.") from None
        return cls(**values)

    def outline_excess(self, polygon) -> list[str]:
        """Each outline limit that `polygon` exceeds, with the value and the variable."""
        xmin, ymin, xmax, ymax = polygon.bounds
        extent = max(xmax - xmin, ymax - ymin)
        vertices = len(polygon.exterior.coords) + sum(len(r.coords) for r in polygon.interiors)
        exceeded = []
        if extent > self.max_extent_mm:
            exceeded.append(
                f"largest extent {extent:.1f} mm exceeds {self.max_extent_mm:g} mm"
                f" ({ENVIRONMENT['max_extent_mm']})"
            )
        if vertices > self.max_vertices:
            exceeded.append(
                f"outline has {vertices} vertices, more than {self.max_vertices}"
                f" ({ENVIRONMENT['max_vertices']})"
            )
        if polygon.length > self.max_perimeter_mm:
            exceeded.append(
                f"outline perimeter {polygon.length:.0f} mm exceeds {self.max_perimeter_mm:g} mm"
                f" ({ENVIRONMENT['max_perimeter_mm']})"
            )
        return exceeded

    def stop_detail(self, raw: Mapping) -> str:
        """Which limit stopped an unresolved trace, or an empty string."""
        reason = raw.get("reason")
        if reason == "mesh_size_limit":
            parts = []
            if raw.get("nodes", 0) > self.max_nodes:
                parts.append(
                    f"{raw['nodes']} nodes, more than {self.max_nodes}"
                    f" ({ENVIRONMENT['max_nodes']})"
                )
            if raw.get("elements", 0) > self.max_elements:
                parts.append(
                    f"{raw['elements']} elements, more than {self.max_elements}"
                    f" ({ENVIRONMENT['max_elements']})"
                )
            return "; ".join(parts)
        if reason == "time_limit":
            return f"more than {self.max_seconds:g} s ({ENVIRONMENT['max_seconds']})"
        return ""

    def usage_warnings(self, raw: Mapping, label: str) -> list[str]:
        """Name the node, element and time limits that one mesh used heavily."""
        used = [
            ("nodes", raw.get("nodes", 0), self.max_nodes, "", WARN_SIZE_FRACTION),
            ("elements", raw.get("elements", 0), self.max_elements, "", WARN_SIZE_FRACTION),
            ("solve time", raw.get("wall_seconds", 0), self.max_seconds, " s", WARN_TIME_FRACTION),
        ]
        return [
            f"{label} used {value:.0f}{unit} of {limit:g}{unit} {name}"
            f" ({100 * value / limit:.0f}%). A larger design may be refused."
            for name, value, limit, unit, fraction in used
            if value > fraction * limit
        ]
