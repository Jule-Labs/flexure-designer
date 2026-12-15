"""One-piece series indexer profile and sampled in-plane clearances, in mm."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from math import isfinite
from typing import Literal, Protocol, TypedDict

import numpy as np
from numpy.typing import NDArray
from shapely import distance, union_all
from shapely.affinity import affine_transform, translate
from shapely.geometry import LineString, Polygon, box

_GEOMETRY_TOL_MM = 1e-7
_CUT_GRID_MM = 1e-8
_Shape = Sequence[Sequence[float]] | NDArray[np.float64]
_Group = Literal["fixed", "fork", "output", "a", "b"]


class _Dimensions(Protocol):
    span_mm: float
    rise_mm: float
    blade_t_mm: float
    shuttle_mm: float
    spacing_mm: float
    gap_mm: float
    rail_mm: float
    frame_mm: float


class _PosePart(TypedDict):
    name: str
    group: _Group
    polygon: list[list[float]]
    holes: list[list[list[float]]]


class _Clearance(TypedDict):
    min_gap_mm: float
    pair: str
    at_mm: float
    samples: int


class _OutlineInfo(TypedDict):
    drive_xy: list[float]
    drive_bounds_mm: list[float]
    fixed_x_mm: float
    width_mm: float
    height_mm: float
    fork_crossbar_bounds_mm: list[float]
    fork_rail_bounds_mm: list[list[float]]
    fork_lower_tie_bounds_mm: list[float] | None
    fork_attachment_offset_mm: float
    a_tip_mid_y_mm: float
    b_tip_mid_y_mm: float
    tip_mid_spacing_mm: float
    drive_offset_mm: float


@dataclass(frozen=True)
class _Part:
    name: str
    group: _Group
    polygon: Polygon
    welds: tuple[str, ...] = ()
    seats: dict[str, Polygon] = field(default_factory=dict)

    def translate_y(self, offset: float) -> _Part:
        return _Part(self.name, self.group, translate(self.polygon, yoff=offset), self.welds)


@dataclass(frozen=True)
class _Layout:
    root_x: float
    mount_half_height: float
    a_rows: tuple[float, float]
    b_rows: tuple[float, float]
    frame: _Part
    mounts: tuple[_Part, ...]
    a_shuttle: _Part
    crossbar: _Part
    fork_rails: tuple[_Part, _Part]
    lower_tie: _Part
    output: _Part
    drive_land: Polygon


_FLANKS = ((-1, "left"), (1, "right"))
_ROWS = ("upper", "lower")


def _layout(g: _Dimensions) -> _Layout:
    if any(
        not isfinite(value) or value <= 0
        for value in (
            g.span_mm,
            g.rise_mm,
            g.blade_t_mm,
            g.shuttle_mm,
            g.spacing_mm,
            g.gap_mm,
            g.rail_mm,
            g.frame_mm,
        )
    ):
        raise ValueError("Series indexer dimensions must be positive and finite.")

    half_shuttle = g.shuttle_mm / 2
    root_x = g.span_mm / 2 + half_shuttle
    fork_x = root_x + g.rail_mm
    inner_x = fork_x + g.gap_mm
    outer_x = inner_x + g.frame_mm
    a_rows = (0.0, -g.spacing_mm)
    bar_top = a_rows[1] - g.gap_mm
    bar_bottom = bar_top - g.rail_mm
    b_upper = bar_bottom - g.gap_mm
    b_lower = b_upper - g.spacing_mm
    a_top = g.rise_mm + half_shuttle
    output_top = b_upper - g.rise_mm + half_shuttle
    drive_top = b_lower - g.rise_mm - half_shuttle
    drive_bottom = drive_top - g.shuttle_mm
    tie_top = drive_bottom - g.gap_mm
    tie_bottom = tie_top - g.rail_mm
    inner_bottom = tie_bottom - g.gap_mm
    inner_top = a_top + g.gap_mm
    outer = box(-outer_x, inner_bottom - g.frame_mm, outer_x, inner_top + g.frame_mm)
    opening = box(-inner_x, inner_bottom, inner_x, inner_top)
    frame = Polygon(outer.exterior.coords, [opening.exterior.coords])

    mount_half_height = min(g.spacing_mm / 4, g.gap_mm / 2, g.rail_mm / 2)
    if g.blade_t_mm / 2 >= min(mount_half_height, half_shuttle):
        raise ValueError("The blade is too thick for the indexer mount seats.")
    mounts = []
    for sign, flank in _FLANKS:
        left, right = sorted((sign * root_x, sign * inner_x))
        for row, y in zip(_ROWS, a_rows, strict=True):
            mounts.append(
                _Part(
                    f"A {row} {flank} mount",
                    "fixed",
                    box(left, y - mount_half_height, right, y + mount_half_height),
                    ("fixed frame",),
                )
            )

    return _Layout(
        root_x=root_x,
        mount_half_height=mount_half_height,
        a_rows=a_rows,
        b_rows=(b_upper, b_lower),
        frame=_Part("fixed frame", "fixed", frame),
        mounts=tuple(mounts),
        a_shuttle=_Part(
            "A shuttle",
            "fork",
            box(-half_shuttle, bar_top, half_shuttle, a_top),
            ("fork crossbar",),
        ),
        crossbar=_Part("fork crossbar", "fork", box(-fork_x, bar_bottom, fork_x, bar_top)),
        fork_rails=(
            _Part(
                "left fork rail",
                "fork",
                box(-fork_x, tie_top, -root_x, bar_bottom),
                ("fork crossbar", "fork lower tie"),
            ),
            _Part(
                "right fork rail",
                "fork",
                box(root_x, tie_top, fork_x, bar_bottom),
                ("fork crossbar", "fork lower tie"),
            ),
        ),
        lower_tie=_Part("fork lower tie", "fork", box(-fork_x, tie_bottom, fork_x, tie_top)),
        output=_Part(
            "B output shuttle", "output", box(-half_shuttle, drive_bottom, half_shuttle, output_top)
        ),
        drive_land=box(-half_shuttle, drive_bottom, half_shuttle, drive_top),
    )


def _blade(
    g: _Dimensions,
    shape: _Shape,
    displacement: float,
    mount_overlap: float,
    tip_overlap: float,
) -> Polygon:
    coordinates = np.array(shape, dtype=float)
    tip = np.array([g.span_mm / 2, g.rise_mm - displacement])
    if not (
        coordinates.ndim == 2
        and coordinates.shape[1] == 2
        and len(coordinates) >= 2
        and np.all(np.isfinite(coordinates))
        and np.allclose(coordinates[0], 0, atol=_GEOMETRY_TOL_MM, rtol=0)
        and np.allclose(coordinates[-1], tip, atol=_GEOMETRY_TOL_MM, rtol=0)
    ):
        raise ValueError("An indexer beam shape must run from its root to its displaced tip.")

    coordinates[0] = 0
    coordinates[-1] = tip
    if not np.all(np.diff(coordinates[:, 0]) > 0):
        raise ValueError("An indexer beam shape must have increasing root-to-tip x coordinates.")
    start = coordinates[1] - coordinates[0]
    end = coordinates[-1] - coordinates[-2]
    # Extend along the end tangents and clip to vertical planes inside the seats.
    # Mitred joins avoid very short edges at the camber samples.
    coordinates[0] -= (mount_overlap + g.blade_t_mm) / start[0] * start
    coordinates[-1] += (tip_overlap + g.blade_t_mm) / end[0] * end
    strip = LineString(coordinates).buffer(g.blade_t_mm / 2, cap_style="flat", join_style="mitre")
    _, ymin, _, ymax = strip.bounds
    polygon = strip.intersection(box(-mount_overlap, ymin, tip[0] + tip_overlap, ymax))
    if not isinstance(polygon, Polygon) or polygon.is_empty or not polygon.is_valid:
        raise ValueError("An indexer beam shape must form a single blade strip.")
    return polygon


def _parts(
    g: _Dimensions,
    layout: _Layout,
    a: float,
    z: float,
    shape_a: _Shape,
    shape_b: _Shape,
) -> list[_Part]:
    if not isfinite(a) or not isfinite(z) or not isfinite(a - z):
        raise ValueError("Indexer displacements must be finite.")
    parts = [layout.frame, *layout.mounts]
    parts.extend(
        p.translate_y(-a)
        for p in (layout.a_shuttle, layout.crossbar, *layout.fork_rails, layout.lower_tie)
        if p is not layout.lower_tie or getattr(g, "closed", True)
    )
    parts.append(layout.output.translate_y(z - a))

    root_overlap = min(g.blade_t_mm / 10, g.rail_mm / 2)
    tip_overlap = min(g.blade_t_mm / 10, g.shuttle_mm / 4)
    tip_seat_height = min(g.shuttle_mm / 2, g.spacing_mm / 4)
    cells: tuple[tuple[_Group, tuple[float, float], float, int, float, _Shape, str], ...] = (
        ("a", layout.a_rows, 0.0, 1, a, shape_a, layout.a_shuttle.name),
        ("b", layout.b_rows, -a, -1, z, shape_b, layout.output.name),
    )
    for group, rows, dy, orientation, q, shape, shuttle in cells:
        blade = _blade(g, shape, q, root_overlap, tip_overlap)
        for sign, flank in _FLANKS:
            root_x = sign * layout.root_x
            tip_x = sign * g.shuttle_mm / 2
            root_edges = sorted((root_x, root_x + sign * root_overlap))
            tip_edges = sorted((tip_x, tip_x - sign * tip_overlap))
            for row, rest_y in zip(_ROWS, rows, strict=True):
                y = rest_y + dy
                tip_y = y + orientation * (g.rise_mm - q)
                root = f"A {row} {flank} mount" if group == "a" else f"{flank} fork rail"
                parts.append(
                    _Part(
                        f"{group.upper()} {row} {flank} leaf",
                        group,
                        affine_transform(blade, [-sign, 0, 0, orientation, root_x, y]),
                        seats={
                            root: box(
                                root_edges[0],
                                y - layout.mount_half_height,
                                root_edges[1],
                                y + layout.mount_half_height,
                            ),
                            shuttle: box(
                                tip_edges[0],
                                tip_y - tip_seat_height,
                                tip_edges[1],
                                tip_y + tip_seat_height,
                            ),
                        },
                    )
                )
    return parts


def _nearest(parts: list[_Part]) -> tuple[float, str]:
    unrelated_left = []
    unrelated_right = []
    for i, j in combinations(range(len(parts)), 2):
        left, right = parts[i], parts[j]
        if right.name in left.welds or left.name in right.welds:
            continue
        seat = left.seats.get(right.name) or right.seats.get(left.name)
        if seat is None:
            unrelated_left.append(i)
            unrelated_right.append(j)
            continue
        # A registered seat omits only the local blade overlap with its pad.
        contact = left.polygon.intersection(right.polygon)
        if not contact.is_empty and not seat.buffer(_GEOMETRY_TOL_MM).covers(contact):
            return 0.0, f"{left.name} and {right.name}"

    polygons = np.array([part.polygon for part in parts], dtype=object)
    gaps = distance(polygons[unrelated_left], polygons[unrelated_right])
    index = int(np.argmin(gaps))
    left = parts[unrelated_left[index]]
    right = parts[unrelated_right[index]]
    return float(gaps[index]), f"{left.name} and {right.name}"


def build(g: _Dimensions, rest: _Shape) -> tuple[Polygon, _OutlineInfo]:
    """Return the connected as-cut plate and JSON geometry for the fixtures and frame."""
    layout = _layout(g)
    parts = _parts(g, layout, 0.0, 0.0, rest, rest)
    gap, pair = _nearest(parts)
    if gap <= _GEOMETRY_TOL_MM:
        raise ValueError(f"The as-cut indexer has unintended contact between {pair}.")
    polygon = union_all([p.polygon for p in parts], grid_size=_CUT_GRID_MM)
    polygon = polygon.simplify(_GEOMETRY_TOL_MM, preserve_topology=True)
    if (
        not isinstance(polygon, Polygon)
        or not polygon.is_valid
        or len(polygon.interiors) != (8 if getattr(g, "closed", True) else 7)
    ):
        raise ValueError(
            "The as-cut indexer must be one connected plate with all intended cut windows."
        )

    xmin, ymin, xmax, ymax = polygon.bounds
    drive = layout.drive_land.centroid
    a_tip_mid = sum(layout.a_rows) / 2 + g.rise_mm
    b_tip_mid = sum(layout.b_rows) / 2 - g.rise_mm
    return polygon, {
        "drive_xy": [drive.x, drive.y],
        "drive_bounds_mm": list(layout.drive_land.bounds),
        "fixed_x_mm": xmax,
        "width_mm": xmax - xmin,
        "height_mm": ymax - ymin,
        "fork_crossbar_bounds_mm": list(layout.crossbar.polygon.bounds),
        "fork_rail_bounds_mm": [list(part.polygon.bounds) for part in layout.fork_rails],
        "fork_lower_tie_bounds_mm": list(layout.lower_tie.polygon.bounds)
        if getattr(g, "closed", True)
        else None,
        "fork_attachment_offset_mm": g.gap_mm + g.rail_mm / 2,
        "a_tip_mid_y_mm": a_tip_mid,
        "b_tip_mid_y_mm": b_tip_mid,
        "tip_mid_spacing_mm": a_tip_mid - b_tip_mid,
        "drive_offset_mm": b_tip_mid - drive.y,
    }


def pose(g: _Dimensions, a: float, z: float, shape_a: _Shape, shape_b: _Shape) -> list[_PosePart]:
    """Return named polygon rings for one pose, with +y up and closed coordinate rings."""
    return [
        {
            "name": part.name,
            "group": part.group,
            "polygon": [list(xy) for xy in part.polygon.exterior.coords],
            "holes": [[list(xy) for xy in ring.coords] for ring in part.polygon.interiors],
        }
        for part in _parts(g, _layout(g), a, z, shape_a, shape_b)
    ]


def clearance(
    g: _Dimensions,
    poses: Iterable[tuple[float, float, _Shape, _Shape]],
) -> _Clearance:
    """Scan the supplied poses and report their smallest gap at output travel a − z."""
    layout = _layout(g)
    gap, pair, at, samples = float("inf"), "", 0.0, 0
    for a, z, shape_a, shape_b in poses:
        samples += 1
        sample_gap, sample_pair = _nearest(_parts(g, layout, a, z, shape_a, shape_b))
        if sample_gap < gap:
            gap, pair, at = sample_gap, sample_pair, float(a - z)
    if samples == 0:
        raise ValueError("Indexer clearance requires at least one sampled pose.")
    return {"min_gap_mm": gap, "pair": pair, "at_mm": at, "samples": samples}
