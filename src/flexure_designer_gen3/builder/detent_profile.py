"""As-cut profile and sampled in-plane clearances of a two-shuttle detent."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from typing import Protocol, TypedDict

import numpy as np
from numpy.typing import NDArray
from shapely import distance, union_all
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Polygon, box

from .detent import Pair


class _Layout(Protocol):
    spacing_mm: float
    shuttle_mm: float
    opening_mm: float
    margin_mm: float
    frame_mm: float
    clearance_mm: float


class _Clearance(TypedDict):
    min_gap_mm: float | None
    at_y_mm: float | None
    pair: str
    samples: int
    passed: bool
    reason: str


@dataclass(frozen=True)
class _Part:
    name: str
    polygon: Polygon
    seats: tuple[str, ...] = ()


def _rest_shape(g: Pair) -> NDArray[np.float64]:
    return np.array([[0.0, 0.0], [g.span_mm / 2, g.rise_mm]])


def _leaf(g: Pair, layout: _Layout, shape: NDArray[np.float64]) -> Polygon:
    # Work locally with x increasing from the fixed rail to the shuttle.
    # Extend along the end tangents, then clip to vertical planes just inside
    # each rigid part. This gives full-width seats and a constant leaf width
    # along the span.
    t = g.blade_t_mm
    start = shape[1] - shape[0]
    end = shape[-1] - shape[-2]
    mount_overlap = min(t / 10, layout.frame_mm / 2)
    tip_overlap = min(t / 10, layout.shuttle_mm / 4)
    extended = np.vstack(
        (
            shape[0] - (mount_overlap + t) / start[0] * start,
            shape,
            shape[-1] + (tip_overlap + t) / end[0] * end,
        )
    )
    strip = LineString(extended).buffer(t / 2, cap_style="flat")
    _, ymin, _, ymax = strip.bounds
    return strip.intersection(box(-mount_overlap, ymin, g.span_mm / 2 + tip_overlap, ymax))


def _parts(
    g: Pair,
    layout: _Layout,
    qs: tuple[float, float],
    shapes: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> list[_Part]:
    pad = max(1.0, g.blade_t_mm)
    half_shuttle = layout.shuttle_mm / 2
    face = layout.opening_mm / 2
    inner_x = half_shuttle + g.span_mm / 2
    inner_y = face + pad + layout.spacing_mm + g.rise_mm + layout.margin_mm
    outer_x = inner_x + layout.frame_mm
    outer_y = inner_y + layout.frame_mm
    parts = [
        _Part("left frame rail", box(-outer_x, -inner_y, -inner_x, inner_y)),
        _Part("right frame rail", box(inner_x, -inner_y, outer_x, inner_y)),
        _Part("bottom frame rail", box(-outer_x, -outer_y, outer_x, -inner_y)),
        _Part("top frame rail", box(-outer_x, inner_y, outer_x, outer_y)),
    ]
    for (outward, level), q, shape in zip(((-1, "bottom"), (1, "top")), qs, shapes, strict=True):
        start = outward * (face + q)
        end = outward * (face + q + layout.spacing_mm + 2 * pad)
        shuttle = f"{level} shuttle"
        parts.append(
            _Part(shuttle, box(-half_shuttle, min(start, end), half_shuttle, max(start, end)))
        )
        leaf = _leaf(g, layout, shape)
        for side, flank in ((-1, "left"), (1, "right")):
            rail = f"{flank} frame rail"
            for offset, row in ((0.0, "inner"), (layout.spacing_mm, "outer")):
                root_y = outward * (face + pad + offset + g.rise_mm)
                polygon = affine_transform(leaf, [-side, 0, 0, -outward, side * inner_x, root_y])
                parts.append(_Part(f"{level} {row} {flank} leaf", polygon, (rail, shuttle)))
    return parts


def _unrelated(parts: list[_Part]) -> tuple[list[int], list[int]]:
    # A leaf seats into its own side rail and its shuttle at opposite ends.
    # Its x-clipped span keeps those overlaps confined to the end joints.
    # All other members, including the opposite rail and the adjoining
    # horizontal rail, take part in the check.
    pairs = [
        (i, j)
        for i, j in combinations(range(len(parts)), 2)
        if j >= 4 and parts[i].name not in parts[j].seats and parts[j].name not in parts[i].seats
    ]
    left, right = zip(*pairs, strict=True)
    return list(left), list(right)


def _nearest(parts: list[_Part], unrelated: tuple[list[int], list[int]]) -> tuple[float, str]:
    left, right = unrelated
    polygons = np.array([part.polygon for part in parts], dtype=object)
    gaps = distance(polygons[left], polygons[right])
    index = int(np.argmin(gaps))
    return float(gaps[index]), f"{parts[left[index]].name} and {parts[right[index]].name}"


def _validate_layout(layout: _Layout) -> None:
    dimensions = (
        layout.spacing_mm,
        layout.shuttle_mm,
        layout.opening_mm,
        layout.margin_mm,
        layout.frame_mm,
        layout.clearance_mm,
    )
    if any(not isfinite(value) or value <= 0 for value in dimensions):
        raise ValueError("Carriage dimensions and required clearance must be positive and finite.")


def build_profile(g: Pair, layout: _Layout) -> Polygon:
    """Return one stress-free cut solid in millimetres, with seven internal windows."""
    _validate_layout(layout)
    rest = _rest_shape(g)
    parts = _parts(g, layout, (0.0, 0.0), (rest, rest))
    gap, pair = _nearest(parts, _unrelated(parts))
    if gap <= 1e-9:
        raise ValueError(f"The as-cut profile has unintended contact between {pair}.")
    profile = union_all([part.polygon for part in parts])
    if not isinstance(profile, Polygon) or not profile.is_valid or profile.is_empty:
        raise ValueError("The as-cut profile must be one connected, valid plate.")
    if len(profile.interiors) != 7:
        raise ValueError("The as-cut profile must have seven internal cut windows.")
    return profile


def _interpolate(
    q: float, positions: NDArray[np.float64], coordinates: NDArray[np.float64]
) -> NDArray[np.float64]:
    if not positions[0] - 1e-8 <= q <= positions[-1] + 1e-8:
        raise ValueError("A carriage displacement is outside the solved beam shape table.")
    q = float(np.clip(q, positions[0], positions[-1]))
    j = int(np.clip(np.searchsorted(positions, q), 1, len(positions) - 1))
    ratio = (q - positions[j - 1]) / (positions[j] - positions[j - 1])
    return coordinates[j - 1] + ratio * (coordinates[j] - coordinates[j - 1])


def check_clearance(g: Pair, layout: _Layout, curve: list, shapes: list) -> _Clearance:
    """Measure gaps in the as-cut pose and at representative solved stroke positions."""
    try:
        _validate_layout(layout)
        if not curve or len(shapes) < 2:
            raise ValueError("Clearance requires the solved stroke and beam shape table.")
        stroke = np.asarray(curve, dtype=float)
        positions = np.asarray([row[0] for row in shapes], dtype=float)
        coordinates = np.asarray([row[1] for row in shapes], dtype=float)
        if not (
            stroke.ndim == 2
            and stroke.shape[1] == 3
            and coordinates.ndim == 3
            and coordinates.shape[1] >= 2
            and coordinates.shape[2] == 2
            and np.all(np.isfinite(stroke))
            and np.all(np.isfinite(positions))
            and np.all(np.isfinite(coordinates))
            and np.all(np.diff(positions) > 0)
            and np.all(np.diff(coordinates[:, :, 0], axis=1) > 0)
        ):
            raise ValueError("The solved stroke or beam shape table contains invalid coordinates.")
        expected_tips = np.column_stack(
            (np.full(len(shapes), g.span_mm / 2), g.rise_mm - positions)
        )
        if not (
            np.allclose(coordinates[:, 0], 0, atol=1e-8, rtol=0)
            and np.allclose(coordinates[:, -1], expected_tips, atol=1e-8, rtol=0)
        ):
            raise ValueError("The solved beam shapes do not match the fixed and moving seats.")
        y, _, m = stroke.T
        qs = np.column_stack((m + y, m - y))
        indices = set(np.linspace(0, len(stroke) - 1, min(41, len(stroke)), dtype=int))
        indices.add(int(np.argmin(np.abs(y))))
        indices.update(np.argmin(qs, axis=0))
        indices.update(np.argmax(qs, axis=0))

        rest = _rest_shape(g)
        parts = _parts(g, layout, (0.0, 0.0), (rest, rest))
        unrelated = _unrelated(parts)
        gap, pair = _nearest(parts, unrelated)
        at_y = None
        for i in sorted(indices):
            bottom, top = qs[i]
            parts = _parts(
                g,
                layout,
                (bottom, top),
                (
                    _interpolate(bottom, positions, coordinates),
                    _interpolate(top, positions, coordinates),
                ),
            )
            sample_gap, sample_pair = _nearest(parts, unrelated)
            if sample_gap < gap:
                gap, pair, at_y = sample_gap, sample_pair, float(y[i])
    except ValueError as exc:
        return {
            "min_gap_mm": None,
            "at_y_mm": None,
            "pair": "",
            "samples": 0,
            "passed": False,
            "reason": str(exc),
        }

    passed = gap >= layout.clearance_mm
    where = "in the as-cut pose" if at_y is None else f"at {at_y:.3g} mm output travel"
    comparison = "meets" if passed else "falls below"
    return {
        "min_gap_mm": gap,
        "at_y_mm": at_y,
        "pair": pair,
        "samples": len(indices) + 1,
        "passed": passed,
        "reason": (
            f"The minimum sampled gap of {gap:.3g} mm between {pair} {where} "
            f"{comparison} the {layout.clearance_mm:.3g} mm requirement."
        ),
    }
