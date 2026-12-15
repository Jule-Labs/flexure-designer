"""Linear plane-stress cross-check for a plate with a moving top rail."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from math import isfinite
from typing import TYPE_CHECKING

import numpy as np
import shapely
from shapely.affinity import scale
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient

from flexure_designer.analysis import PlaneStressMaterial
from flexure_designer_gen3.builder import realized_mesh as mesh
from flexure_designer_gen3.builder.stage_payload import DriveResponse, compare_cases

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.stage_layout import Stack

_PAD_RADIUS_MM = 0.8
_MESH_LEVELS = ((4.0, 2.0, 0.35), (7.0, 1.4, 0.22))
_RAIL_LOAD_INDICES = (1, 4, 7)
_MID_RAIL_INDEX = 4
_MAX_RELATIVE_CHANGE = 0.05
MAX_NECK_STRESS_CHANGE = 0.10
_MAX_PROFILE_CHANGE = 0.001
_MIN_SPREAD_TOLERANCE_UM_PER_N = 0.001
_MIN_STACK_MOTION_TOLERANCE_UM = 0.001


@dataclass(frozen=True)
class _StackLoad:
    drive: Polygon
    reaction: Polygon
    axis: tuple[float, float]
    corners: np.ndarray
    stroke: float


def _pad_region(polygon: Polygon, xy: tuple[float, float], name: str) -> Polygon:
    center = Point(xy)
    if not polygon.covers(center):
        raise ValueError(f"{name} pad center must lie in the plate.")
    clip = center.buffer(_PAD_RADIUS_MM, quad_segs=24).intersection(polygon)
    pieces = (clip,) if clip.geom_type == "Polygon" else clip.geoms
    for piece in pieces:
        if piece.geom_type == "Polygon" and piece.covers(center):
            return piece
    raise ValueError(f"The plate has no load area at the {name} pad.")


def _pad_regions(polygon, drive, reaction):
    for name, pad in (("Drive", drive), ("Reaction", reaction)):
        if pad is None and name == "Reaction":
            continue
        if (
            pad is None
            or isinstance(pad, str)
            or len(pad) != 2
            or not all(isfinite(v) for v in pad)
        ):
            raise ValueError(f"{name} pad must have finite X and Y coordinates.")
    if reaction is not None and np.array_equal(reaction, drive):
        raise ValueError("Drive and reaction pad centers must be distinct.")
    return (
        _pad_region(polygon, drive, "drive"),
        _pad_region(polygon, reaction, "reaction") if reaction is not None else None,
    )


def _prepare_stacks(polygon, actuators, stroke, mismatch_pct):
    stacks = []
    anchors = []
    free_strokes = (stroke, stroke * (1 - mismatch_pct / 100))
    for stack, free_stroke in zip(actuators, free_strokes, strict=True):
        if stack.reaction is None:
            raise ValueError("Each stack requires a reaction pad.")
        drive, reaction = _pad_regions(polygon, stack.drive, stack.reaction)
        axis = np.asarray(stack.axis, dtype=float)
        if axis.shape != (2,) or not np.isclose(np.linalg.norm(axis), 1, rtol=0, atol=1e-8):
            raise ValueError("Each stack axis must be a unit vector.")
        corners = np.asarray(stack.corners, dtype=float)
        if corners.shape != (4, 2) or not np.isfinite(corners).all():
            raise ValueError("Each stack requires four finite seat corners.")
        if np.any(np.linalg.norm(corners[[3, 2]] - corners[[0, 1]], axis=1) <= 1e-6):
            raise ValueError("Each stack seat must have positive width.")
        stacks.append(_StackLoad(drive, reaction, stack.axis, corners, free_stroke))
        anchors.extend((stack.drive, stack.reaction))
    return tuple(stacks), anchors


def _t6_shapes(barycentric: np.ndarray) -> np.ndarray:
    return np.concatenate(
        (barycentric * (2 * barycentric - 1), 4 * barycentric * np.roll(barycentric, -1, axis=-1)),
        axis=-1,
    )


def _integrate_patch_shapes(
    piece: Polygon,
    corners: np.ndarray,
    inverse: np.ndarray,
) -> np.ndarray:
    weights = np.zeros(6)
    poly = orient(piece, sign=1)
    for ring in (poly.exterior, *poly.interiors):
        vertices = np.asarray(ring.coords)[:-1]
        # A signed fan integrates the outline, also subtracting any interior rings.
        start = vertices[1:-1] - vertices[0]
        end = vertices[2:] - vertices[0]
        areas = 0.5 * (start[:, 0] * end[:, 1] - start[:, 1] * end[:, 0])
        fan = np.stack(
            (np.broadcast_to(vertices[0], start.shape), vertices[1:-1], vertices[2:]), axis=1
        )
        gauss_points = mesh._GAUSS3 @ fan
        uv = (gauss_points - corners[0]) @ inverse
        barycentric = np.concatenate((1 - uv.sum(axis=-1, keepdims=True), uv), axis=-1)
        weights += areas @ _t6_shapes(barycentric).mean(axis=1)
    return weights


def _pad_weights(
    points: np.ndarray,
    connectivity: np.ndarray,
    region: Polygon,
) -> np.ndarray:
    """Consistent nodal force for a unit load spread uniformly over one pad."""
    corners = points[connectivity[:, :3]]
    left, bottom, right, top = region.bounds
    x, y = corners[:, :, 0], corners[:, :, 1]
    candidates = np.flatnonzero(
        (x.max(axis=1) > left)
        & (x.min(axis=1) < right)
        & (y.max(axis=1) > bottom)
        & (y.min(axis=1) < top),
    )
    clips = shapely.intersection(shapely.polygons(corners[candidates]), region)
    weights = np.zeros(len(points))
    for idx, clip in zip(candidates, clips, strict=True):
        if clip.area == 0:
            continue
        element_corners = corners[idx]
        inverse = np.linalg.inv(element_corners[1:] - element_corners[0])
        for piece in shapely.get_parts(clip):
            if piece.geom_type == "Polygon":
                weights[connectivity[idx]] += _integrate_patch_shapes(
                    piece,
                    element_corners,
                    inverse,
                )
    integrated = float(weights.sum())
    if integrated <= 0 or not np.isclose(integrated, region.area, rtol=1e-6, atol=0):
        raise RuntimeError("The mesh did not resolve the loaded pad area.")
    return weights / integrated


def _edge_shapes(t: np.ndarray) -> np.ndarray:
    return np.stack(((1 - t) * (1 - 2 * t), t * (2 * t - 1), 4 * t * (1 - t)), axis=-1)


def _pocket_corners(pocket: tuple, axis: int) -> np.ndarray:
    low, high = np.asarray(pocket).reshape(2, 2)
    reaction_high, drive_low = high.copy(), low.copy()
    reaction_high[axis], drive_low[axis] = low[axis], high[axis]
    return np.array((low, drive_low, high, reaction_high))


def _seat_skew(points, connectivity, pocket, axis, displacement):
    return _seat_skew_at_corners(
        points, connectivity, _pocket_corners(pocket, axis), np.eye(2)[axis], displacement
    )


def _seat_skew_at_corners(
    points: np.ndarray,
    connectivity: np.ndarray,
    corners: np.ndarray,
    axis: tuple[float, float] | np.ndarray,
    displacement: np.ndarray,
) -> float:
    """Difference in axial gap change across a stack, in µm."""
    motion = _seat_face_relative_motion(points, connectivity, corners, displacement, (0.0, 1.0))
    return float(1000 * abs((motion[1] - motion[0]) @ axis))


def _seat_face_relative_motion(
    points: np.ndarray,
    connectivity: np.ndarray,
    corners: np.ndarray,
    displacement: np.ndarray,
    fractions: tuple[float, ...],
) -> np.ndarray:
    """Read drive minus reaction along the faces."""
    indices, weights = _seat_face_interpolation(points, connectivity, corners, fractions)
    reaction, drive = _face_motion(indices, weights, displacement)
    return drive - reaction


def _seat_face_interpolation(
    points: np.ndarray,
    connectivity: np.ndarray,
    corners: np.ndarray,
    fractions: tuple[float, ...],
) -> tuple[np.ndarray, np.ndarray]:
    """Locate the probes on the reaction and drive faces of the seat."""
    all_edges = connectivity[:, ((0, 1, 3), (1, 2, 4), (2, 0, 5))].reshape(-1, 3)
    indices = np.empty((2, len(fractions), 3), dtype=np.intp)
    weights = np.empty((2, len(fractions), 3))
    tol = 1e-6
    for face, (start, end) in enumerate(((corners[0], corners[3]), (corners[1], corners[2]))):
        length = np.linalg.norm(end - start)
        if length <= tol:
            raise ValueError("Each stack seat must have positive width.")
        tangent = (end - start) / length
        offsets = points - start
        on_face = np.abs(offsets @ (-tangent[1], tangent[0])) < tol
        edges = all_edges[on_face[all_edges].all(axis=1)]
        lo, hi = (offsets[edges[:, :2]] @ tangent).T
        for sample, fraction in enumerate(fractions):
            at = fraction * length
            hits = np.flatnonzero(
                (np.minimum(lo, hi) <= at + tol)
                & (np.maximum(lo, hi) >= at - tol)
                & (np.abs(hi - lo) > tol)
            )
            if not len(hits):
                raise ValueError("The mesh did not resolve both edges of the piezo seat.")
            i = hits[0]
            t = np.clip((at - lo[i]) / (hi[i] - lo[i]), 0, 1)
            indices[face, sample] = edges[i]
            weights[face, sample] = _edge_shapes(t)
    return indices, weights


def _face_motion(indices, weights, displacement):
    return np.einsum("...k,...kd->...d", weights, displacement[indices])


@dataclass(frozen=True)
class _SeatReadout:
    corners: np.ndarray
    indices: np.ndarray
    weights: np.ndarray

    def measure(self, axis: np.ndarray, displacement: np.ndarray) -> dict:
        reaction, drive = _face_motion(self.indices, self.weights, displacement)
        relative = drive - reaction
        tangents = self.corners[[3, 2]] - self.corners[[0, 1]]
        motion = np.array((reaction[-1] - reaction[0], drive[-1] - drive[0]))
        # Linearized chord angle on each face, positive counterclockwise.
        slopes = (tangents[:, 0] * motion[:, 1] - tangents[:, 1] * motion[:, 0]) / np.sum(
            tangents**2, axis=1
        )
        return {
            "seat_skew": float(1e3 * abs((relative[-1] - relative[0]) @ axis)),
            "face_side_um": float(1e3 * (relative[1] @ (-axis[1], axis[0]))),
            "seat_rotation_mrad": float(1e3 * (slopes[1] - slopes[0])),
        }


def _rail_weights(
    points: np.ndarray,
    connectivity: np.ndarray,
    height: float,
    positions: np.ndarray,
    tolerance: float,
) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    """Return point readout weights and distributed rail load weights."""
    on_rail = np.abs(points[:, 1] - height) <= tolerance
    t6_edges = connectivity[:, ((0, 1, 3), (1, 2, 4), (2, 0, 5))].reshape(-1, 3)
    edges = t6_edges[on_rail[t6_edges].all(axis=1)]
    reversed_edges = points[edges[:, 0], 0] > points[edges[:, 1], 0]
    edges[reversed_edges] = edges[reversed_edges][:, (1, 0, 2)]
    edges = edges[points[edges[:, 0], 0].argsort()]
    left, right = points[edges[:, :2], 0].T
    if (
        not len(edges)
        or left[0] > positions[0] + tolerance
        or right[-1] < positions[-1] - tolerance
        or np.any(np.abs(left[1:] - right[:-1]) > tolerance)
    ):
        raise RuntimeError("The mesh does not cover the full moving rail.")
    edge_idx = np.searchsorted(right, positions).clip(0, len(edges) - 1)
    t = ((positions - left[edge_idx]) / (right[edge_idx] - left[edge_idx])).clip(0, 1)
    reads = np.zeros((len(positions), len(points)))
    reads[np.arange(len(positions))[:, None], edges[edge_idx]] = _edge_shapes(t)

    return reads, {
        index: _rail_traction(len(points), edges, left, right, positions[index])
        for index in _RAIL_LOAD_INDICES
    }


def _rail_traction(
    node_count: int,
    edges: np.ndarray,
    left: np.ndarray,
    right: np.ndarray,
    center: float,
) -> np.ndarray:
    start = np.maximum(left, center - _PAD_RADIUS_MM)
    stop = np.minimum(right, center + _PAD_RADIUS_MM)
    overlap = stop > start
    segment_length = (stop - start)[overlap]
    edge_length = (right - left)[overlap]
    t_center = (0.5 * (start + stop) - left)[overlap] / edge_length
    t_offset = 0.5 * segment_length / (edge_length * np.sqrt(3))
    # Two-point Gauss quadrature is exact for the quadratic edge functions.
    traction = (_edge_shapes(t_center - t_offset) + _edge_shapes(t_center + t_offset)) / 2
    load = np.zeros(node_count)
    np.add.at(load, edges[overlap], segment_length[:, None] * traction)
    return load / segment_length.sum()


def _fit_profile(positions: np.ndarray, dy: np.ndarray) -> tuple[float, float, float]:
    mean = float(dy.mean())
    centered_x = positions - positions.mean()
    tilt = float(centered_x @ dy / (centered_x @ centered_x))
    residual = dy - (mean + tilt * centered_x)
    return mean, tilt * 1e6, float(1e3 * np.max(np.abs(residual)))


def _input_readings(weights, axes, seats, displacement, forces):
    readings = []
    for axis, seat, motion, force in zip(axes, seats, weights @ displacement, forces, strict=True):
        ax, ay = axis
        reading = {
            "input_mm": float(motion @ axis),
            "force": float(force),
            "side_um": float(1e3 * (motion @ (-ay, ax))),
        }
        if seat is not None:
            reading.update(seat.measure(axis, displacement))
        readings.append(reading)
    if not all(isfinite(value) for reading in readings for value in reading.values()):
        raise RuntimeError("The plate solve produced non-finite input metrics.")
    return readings


def _sample_rail(positions, dx, dy):
    return [
        {"x": float(x), "dx": float(a), "dy": float(b)}
        for x, a, b in zip(positions, dx, dy, strict=True)
    ]


def _combined_case(rails, positions, weights, axes, seats, displacement, forces, internal):
    dx, dy = (rails @ displacement).T
    travel, tilt, bow = _fit_profile(positions, dy)
    readings = _input_readings(weights, axes, seats, displacement, forces)
    sides = [reading["side_um"] for reading in readings]
    metrics = {
        "travel_mm": travel,
        "tilt": tilt,
        "bow": bow,
        "spread_um": float(1e3 * np.ptp(dy)),
        "rail_side_um": float(1e3 * np.max(np.abs(dx))),
        "force": max((reading["force"] for reading in readings), key=abs),
        "input_mm": float(np.mean([reading["input_mm"] for reading in readings])),
        "input_side_um": sides[0] if len(sides) == 1 else max(map(abs, sides)),
        "seat_skew": max((r["seat_skew"] for r in readings if "seat_skew" in r), default=None),
        "seat_rotation_mrad": max(
            (abs(r["seat_rotation_mrad"]) for r in readings if "seat_rotation_mrad" in r),
            default=None,
        ),
    }
    if not all(isfinite(value) for value in metrics.values() if value is not None):
        raise RuntimeError("A combined load produced non-finite rail metrics.")
    return {
        **metrics,
        "stacks": readings if internal else [],
        "samples": _sample_rail(positions, dx, dy),
    }


def _pair_mesh(polygon, spec, anchors):
    """Match the two discretizations without imposing symmetric displacements.

    Small differences in meshing long, thin guides can otherwise dominate
    the residual bow under a central load. Reflect only a symmetric outline.
    Weld all centerline nodes and keep both halves in the full solve, including
    for asymmetric actuator strokes and eccentric rail loads.
    """
    _, _, width, height = polygon.bounds
    center = width / 2
    reflected = scale(polygon, xfact=-1, origin=(center, 0))
    left = polygon.intersection(shapely.box(0, 0, center, height))
    if (
        not isinstance(left, Polygon)
        or polygon.symmetric_difference(reflected).area > 1e-10 * polygon.area
    ):
        return mesh._graded_mesh_with_retry(polygon, spec, anchors)
    points, conn, resolved = mesh._graded_mesh_with_retry(
        left, spec, [(x, y) for x, y in anchors if x <= center]
    )
    off_center = np.abs(points[:, 0] - center) > 1e-9
    other = points[off_center].copy()
    other[:, 0] = width - other[:, 0]
    indices = np.arange(len(points))
    indices[off_center] = len(points) + np.arange(len(other))
    # Reverse the T6 winding and permute the corresponding three edge nodes.
    opposite = indices[conn[:, (0, 2, 1, 5, 4, 3)]]
    return np.vstack((points, other)), np.vstack((conn, opposite)), resolved


def _solve_level(
    polygon: Polygon,
    spec: mesh.FlexureMeshSpec,
    anchors: list[tuple[float, float]],
    drive_region: Polygon | None,
    reaction_region: Polygon | None,
    positions: np.ndarray,
    height: float,
    stroke: float,
    material: PlaneStressMaterial,
    axis: int,
    pocket: tuple | None,
    stacks: tuple[_StackLoad, ...] = (),
    stack_k: float | None = None,
    single_stack_k: float | None = None,
    web_profiles: tuple = (),
    payload_n: float | None = 0.0,
    motion_callback=None,
) -> dict:
    mesher = _pair_mesh if stacks else mesh._graded_mesh_with_retry
    points, connectivity, resolved = mesher(polygon, spec, anchors)
    boundary_split = mesh._MESH_NOTES["boundary_split"]
    corners = points[connectivity[:, :3]]
    a = corners[:, 1] - corners[:, 0]
    b = corners[:, 2] - corners[:, 0]
    triangle_areas = 0.5 * np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    if np.any(triangle_areas <= 0) or not np.isclose(
        triangle_areas.sum(),
        polygon.area,
        rtol=1e-8,
        atol=0,
    ):
        raise RuntimeError("The triangular mesh did not preserve the plate area.")
    tolerance = 1e-9 * max(positions[-1], height)
    fixed = np.flatnonzero(np.abs(points[:, 1]) <= tolerance)
    if len(fixed) < 2:
        raise RuntimeError("The mesh must resolve a clamped boundary on y=0.")
    rails, rail_loads = _rail_weights(points, connectivity, height, positions, tolerance)
    stiffness = mesh.assemble_stiffness(points, connectivity, material.D, material.thickness)
    factor = mesh._Factor(stiffness, fixed)
    vertical_responses = {
        index: factor.solve(load, (0.0, 1.0)) for index, load in rail_loads.items()
    }
    couple = rail_loads[7] - rail_loads[1]
    couple_response = vertical_responses[7] - vertical_responses[1]
    differential = float(couple @ couple_response[1::2])
    # The first moment accounts for any clipping of the traction patches.
    spacing = float(couple @ points[:, 0])
    if stacks:
        weights = np.array(
            [
                _pad_weights(points, connectivity, stack.drive)
                - _pad_weights(points, connectivity, stack.reaction)
                for stack in stacks
            ]
        )
        axes = np.array([stack.axis for stack in stacks])
        corners = tuple(stack.corners for stack in stacks)
        command = np.array([stack.stroke for stack in stacks])
    else:
        assert drive_region is not None
        drive = _pad_weights(points, connectivity, drive_region)
        if reaction_region is not None:
            drive -= _pad_weights(points, connectivity, reaction_region)
        weights = drive[None, :]
        axes = np.eye(2)[[axis]]
        corners = (_pocket_corners(pocket, axis) if pocket is not None else None,)
        command = np.array([stroke])
    seats = [
        _SeatReadout(face, *_seat_face_interpolation(points, connectivity, face, (0.0, 0.5, 1.0)))
        if face is not None
        else None
        for face in corners
    ]
    response = DriveResponse.from_pads(factor, weights, axes, stack_k or single_stack_k)
    drive_displacement, drive_forces = response.solve(command)
    displacement = drive_displacement
    if stacks:
        readings = _input_readings(weights, axes, seats, displacement, drive_forces)
        actuator = {
            "force": max((reading["force"] for reading in readings), key=abs),
            "input_mm": float(np.mean([reading["input_mm"] for reading in readings])),
            "compliance": float(response.compliance.diagonal().mean()),
            "seat_skew": max(reading["seat_skew"] for reading in readings),
            "stack_compliance": response.compliance.tolist(),
            "stacks": readings,
        }
    else:
        # Preserve the prescribed-stroke single-input baseline. Its caller
        # already applies the spring scale to the primary report.
        compliance = float(response.compliance[0, 0])
        force = stroke / compliance
        displacement = response.fields[0].reshape(-1, 2) * force
        actuator = {"compliance": compliance, "force": force}
        if reaction_region is None:
            actuator["input_side_um"] = 1000 * abs(float(drive @ displacement[:, 1 - axis]))
        if seats[0] is not None:
            actuator["seat_skew"] = seats[0].measure(axes[0], displacement)["seat_skew"]
    # At fixed free stroke the spring forces oppose the bare stack extensions.
    if stack_k is not None or single_stack_k is not None:
        differential -= response.couple_correction(couple_response)
    if not isfinite(differential) or differential <= 0:
        raise RuntimeError("The moving rail has no finite positive couple compliance.")
    rotation = 1e-3 * spacing**2 / differential
    samples = rails @ displacement

    midpoint = rail_loads[_MID_RAIL_INDEX]
    ux = factor.solve(midpoint, (1.0, 0.0))[0::2]
    uy = vertical_responses[_MID_RAIL_INDEX][1::2]
    response_xx, response_yy = float(midpoint @ ux), float(midpoint @ uy)
    if not all(isfinite(c) and c > 0 for c in (response_xx, response_yy)):
        raise RuntimeError("The moving rail has no finite positive X/Y compliance.")

    dx, dy = samples.T
    travel, tilt, bow = _fit_profile(positions, dy)
    if not isfinite(travel) or abs(travel) <= 1e-12 * stroke:
        raise RuntimeError("The mean moving rail travel is zero or non-finite.")
    metrics = {
        "ratio": actuator.get("input_mm", stroke) / travel,
        "cross": response_yy / response_xx,
        "rotation": rotation,
        "drift": float(100 * np.max(np.abs(dx)) / abs(travel)),
        "tilt": tilt,
        "bow": bow,
        "travel": travel,
        "response_xx": response_xx,
        "response_yy": response_yy,
    }
    if not all(
        isfinite(v) for v in (*metrics.values(), actuator["force"], actuator.get("seat_skew", 0))
    ):
        raise RuntimeError("The plate solve produced non-finite rail metrics.")
    loads = []
    for index, vertical in vertical_responses.items():
        profile = rails @ vertical[1::2]
        mean, tilt, bow = _fit_profile(positions, profile)
        reading = {
            "x": float(positions[index]),
            "mean_um": 1e3 * mean,
            "tilt": tilt,
            "bow": bow,
            "spread_um": float(1e3 * np.ptp(profile)),
        }
        profile_um = 1e3 * profile
        if not (all(isfinite(v) for v in reading.values()) and np.isfinite(profile_um).all()):
            raise RuntimeError("A face load produced non-finite rail metrics.")
        loads.append({**reading, "profile_um": profile_um.tolist()})
    if web_profiles:
        from flexure_designer_gen3.builder.stage_stress import neck_stress

        metrics.update(neck_stress(points, connectivity, material, displacement, web_profiles))
    payload_displacement = None
    if payload_n is not None:
        if payload_n > 0:
            payload_displacement, payload_forces = response.solve(
                np.zeros_like(command), -payload_n * vertical_responses[_MID_RAIL_INDEX]
            )
        else:
            payload_forces = np.zeros_like(drive_forces)
        combined = {"payload_n": payload_n, "converged": False}
        for direction, sign in (("extension", 1), ("contraction", -1)):
            endpoint = sign * drive_displacement
            if payload_displacement is not None:
                endpoint += payload_displacement
            case = _combined_case(
                rails,
                positions,
                weights,
                axes,
                seats,
                endpoint,
                sign * drive_forces + payload_forces,
                internal=bool(stacks) or single_stack_k is not None or pocket is not None,
            )
            if payload_n > 0 and web_profiles:
                case.update(neck_stress(points, connectivity, material, endpoint, web_profiles))
            combined[direction] = case
        metrics["combined"] = combined
    if motion_callback is not None:
        arguments = (polygon, points, connectivity, drive_displacement)
        if payload_displacement is not None:
            arguments += (payload_displacement,)
        metrics["_read_motion"] = partial(motion_callback, *arguments)
    return {
        **metrics,
        **actuator,
        "loads": loads,
        "samples": _sample_rail(positions, dx, dy),
        "mesh": {
            "nodes": len(points),
            "triangles": len(connectivity),
            "boundary_split": boundary_split,
            "fixed_nodes": len(fixed),
            "spec": resolved.to_dict(),
        },
    }


def _relative_change(coarse: float, fine: float, minimum_reference: float = 0) -> float:
    return abs(coarse - fine) / (max(abs(fine), minimum_reference) or abs(coarse) or 1)


def analyze(
    polygon: Polygon,
    *,
    width: float,
    height: float,
    depth: float,
    drive: tuple[float, float] | None = None,
    reaction: tuple[float, float] | None = None,
    stroke: float,
    young: float,
    min_web: float,
    drive_axis: str = "y",
    pocket: tuple | None = None,
    actuators: tuple[Stack, ...] = (),
    stack_k: float | None = None,
    single_stack_k: float | None = None,
    mismatch_pct: float = 0.0,
    refine_on_disagreement: bool = False,
    input_limit_um: float | None = None,
    web_profiles: tuple = (),
    screen_only: bool = False,
    payload_n: float = 0.0,
    require_combined: bool = False,
    motion_callback=None,
) -> dict:
    """Compare successive graded quadratic meshes of the same connected plate.

    A screening solve returns one inexpensive mesh and never claims convergence.
    When requested, one additional refinement can resolve a disagreement.
    Apply the same tests to the two finest meshes and retain the first comparison.

    Use mm, N and MPa. Clamp the material along y=0. Load the drive
    pad and the opposite load to the optional reaction pad. Scale to the
    work-conjugate relative axial stroke. The reported force is the drive-pad
    force. Compare independent X and Y unit-load compliances over a 1.6 mm
    contact centered on the moving rail with the actuator unloaded.

    Return signed input/output ratio, signed mean Y travel, force, X/Y
    stiffness ratio, worst sample drift (%), signed tilt (µrad), residual
    bow (µm), and samples (mm). Compliance fields are mm/N. Convergence is
    assessed from changes between discretizations of this linear model.
    Both meshes also probe rail shape under three unloaded-actuator +Y
    face tractions (1 N over a 1.6 mm contact), returning the nine Y
    sample displacements in µm/N for each load.

    The rotation metric (N·m/rad) uses opposite 1 N vertical patch loads
    centered at 1/8 and 7/8 of the rail and measures angle from their mean
    displacements. Stack free strokes are held fixed in this load case.
    Supply `single_stack_k` (N/mm) for one internal stack with a reaction pad.

    For a pair of finite-stiffness actuators, the second free stroke is
    reduced by mismatch_pct. The stack compliance matrix couples both
    distributed pad loads. The ratio uses mean achieved extension as input
    and the reported force is the signed force of largest magnitude.
    The scalar compliance is the mean diagonal of stack_compliance.
    Each stack reports axial extension (mm), force (N), absolute seat skew
    (µm), and signed transverse displacement (µm) along (-axis_y, axis_x) at
    the distributed pads (`side_um`) and contact face centers (`face_side_um`).

    The combined cases apply the same rail-centered dead load along local −Y
    in both command directions. A positive payload_n is its magnitude in N.
    For a stack the combined solution uses the finite axial stiffness. For an
    external drive it holds the prescribed axial stroke while the rail is loaded.
    The paired free-stroke mismatch applies to both directions. Each case reports
    signed rail travel and force and relative seat rotation (mrad). A positive
    stack force increases compression. Relative seat rotation is the drive
    face angle minus the reaction face angle, counterclockwise in local X/Y.

    The optional motion callback receives polygon, node coordinates, T6
    connectivity and the drive-only displacement (mm) from the selected mesh.
    A nonzero payload adds a fifth argument with the displacement at zero
    command under the dead load. Screening skips the motion callback.
    """
    if not actuators and drive_axis not in ("x", "y"):
        raise ValueError("Invalid actuator axis.")
    if single_stack_k is not None and (
        actuators or reaction is None or not isfinite(single_stack_k) or single_stack_k <= 0
    ):
        raise ValueError("single_stack_k must be finite and positive for a single internal stack.")
    if actuators:
        if len(actuators) != 2:
            raise ValueError("Coupled actuator analysis requires exactly two stacks.")
        if stack_k is None or not isfinite(stack_k) or stack_k <= 0:
            raise ValueError("stack_k must be finite and positive for a stack pair.")
        if not 0 <= mismatch_pct <= 100:
            raise ValueError("mismatch_pct must be between 0 and 100.")
    if not isfinite(payload_n) or payload_n < 0:
        raise ValueError("payload_n must be finite and nonnegative.")
    for name, value in {
        "width": width,
        "height": height,
        "depth": depth,
        "stroke": stroke,
        "young": young,
        "min_web": min_web,
    }.items():
        if not isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive.")
    if not isinstance(polygon, Polygon) or polygon.is_empty or not polygon.is_valid:
        raise ValueError("The plate must be one valid connected polygon.")
    if not np.allclose(polygon.bounds, (0, 0, width, height), rtol=0, atol=1e-9):
        raise ValueError("The plate bounds must span [0, width] × [0, height].")
    if polygon.intersection(LineString([(0, 0), (width, 0)])).length <= 0:
        raise ValueError("The plate needs a finite-length clamped boundary on y=0.")
    if not polygon.covers(LineString([(0, height), (width, height)])):
        raise ValueError("The moving rail must cover the full top edge.")

    if actuators:
        stacks, anchors = _prepare_stacks(polygon, actuators, stroke, mismatch_pct)
        drive_region = reaction_region = None
    else:
        stacks = ()
        stack_k = None
        drive_region, reaction_region = _pad_regions(polygon, drive, reaction)
        anchors = [drive]
    positions = np.linspace(0, width, 9)
    anchors.extend((float(positions[i]), height) for i in _RAIL_LOAD_INDICES)
    if not stacks and reaction is not None:
        anchors.append(reaction)

    material = PlaneStressMaterial(young / 1000, 0.3, depth)
    levels = []
    resolutions = _MESH_LEVELS
    if screen_only:
        # Retry once on the usual coarse mesh if a small seat or ligament
        # is unresolved. Neither of these single solves verifies a design.
        resolutions = ((2.5, 2.8, 0.45), _MESH_LEVELS[0])
    elif refine_on_disagreement:
        resolutions = (*resolutions, (10.0, 1.1, 0.16))
    first = None
    for across, bulk, pad_size in resolutions:
        spec = mesh.FlexureMeshSpec(
            elements_across=across,
            bulk_size_mm=bulk,
            min_size_mm=min(0.02, min_web / (1.5 * across)),
            anchor_size_mm=pad_size,
        )
        try:
            level = _solve_level(
                polygon,
                spec,
                anchors,
                drive_region,
                reaction_region,
                positions,
                height,
                stroke,
                material,
                0 if drive_axis == "x" else 1,
                pocket,
                stacks,
                stack_k,
                single_stack_k,
                web_profiles,
                payload_n if not screen_only or payload_n > 0 or require_combined else None,
                None if screen_only else motion_callback,
            )
        except Exception as exc:
            if screen_only and across != _MESH_LEVELS[0][0] and isinstance(exc, RuntimeError):
                continue
            raise RuntimeError(f"Plate analysis at {across:g} elements/web failed: {exc}") from exc

        motion_reader = level.pop("_read_motion", None)
        levels.append(level)
        if screen_only:
            return {**levels[0], "converged": False, "screen_only": True}
        if len(levels) == 2:
            first = _compare_levels(levels, pocket, stacks, stroke, input_limit_um)
            # For cranks the pair solve already includes the axial springs.
            # Give a stress-only disagreement the same refinement opportunity
            # as a motion disagreement.
            stress_agrees = (
                not web_profiles
                or _relative_change(levels[0]["neck_stress"], levels[1]["neck_stress"], 1e-6)
                <= MAX_NECK_STRESS_CHANGE
            )
            combined_agrees = not (payload_n or require_combined) or first.get("combined", {}).get(
                "converged", False
            )
            if (
                first["converged"] and stress_agrees and combined_agrees
            ) or not refine_on_disagreement:
                result = first
                break
    else:
        result = _compare_levels(levels[-2:], pocket, stacks, stroke, input_limit_um)
        result["convergence"]["initial_comparison"] = first["convergence"]
    if motion_reader is not None:
        result["motion"] = motion_reader()
    return result


def _compare_levels(levels, pocket, stacks, stroke, input_limit_um=None):
    coarse, fine = levels
    convergence_fields = (
        "ratio",
        "force",
        "cross",
        "travel",
        "compliance",
        "response_xx",
        "response_yy",
    )
    relative = {field: _relative_change(coarse[field], fine[field]) for field in convergence_fields}
    if "rotation" in fine or "rotation" in coarse:
        relative["rotation"] = _relative_change(coarse["rotation"], fine["rotation"])
    # Subtract mean Y travel when comparing profiles so that shape and gain
    # each have their own refinement criterion. Normalize by mean Y travel.
    profile_change = max(
        abs((hi["dy"] - fine["travel"]) - (lo["dy"] - coarse["travel"]))
        for lo, hi in zip(coarse["samples"], fine["samples"], strict=True)
    ) / abs(fine["travel"])
    drift_change = max(
        abs(hi["dx"] - lo["dx"]) for lo, hi in zip(coarse["samples"], fine["samples"], strict=True)
    ) / abs(fine["travel"])
    load_spread_changes = [
        {
            "x": hi["x"],
            "change_um": abs(hi["spread_um"] - lo["spread_um"]),
            "tolerance_um": max(
                _MAX_RELATIVE_CHANGE * hi["spread_um"],
                _MIN_SPREAD_TOLERANCE_UM_PER_N,
            ),
        }
        for lo, hi in zip(coarse["loads"], fine["loads"], strict=True)
    ]
    skew_change = abs(fine.get("seat_skew", 0) - coarse.get("seat_skew", 0))
    skew_tolerance = max(
        _MIN_STACK_MOTION_TOLERANCE_UM, _MAX_RELATIVE_CHANGE * fine.get("seat_skew", 0)
    )
    stack_changes = [
        {
            "relative_changes": {
                "input_mm": _relative_change(lo["input_mm"], hi["input_mm"], 1e-6 * stroke),
                "force": _relative_change(lo["force"], hi["force"], 1e-6 * abs(fine["force"])),
            },
            "seat_skew_change_um": abs(hi["seat_skew"] - lo["seat_skew"]),
            "seat_skew_tolerance_um": max(
                _MIN_STACK_MOTION_TOLERANCE_UM, _MAX_RELATIVE_CHANGE * hi["seat_skew"]
            ),
            "side_change_um": abs(hi["side_um"] - lo["side_um"]),
            "side_tolerance_um": max(
                _MIN_STACK_MOTION_TOLERANCE_UM, _MAX_RELATIVE_CHANGE * abs(hi["side_um"])
            ),
            "face_side_change_um": abs(hi["face_side_um"] - lo["face_side_um"]),
            "face_side_tolerance_um": max(
                _MIN_STACK_MOTION_TOLERANCE_UM, _MAX_RELATIVE_CHANGE * abs(hi["face_side_um"])
            ),
        }
        for lo, hi in zip(coarse.get("stacks", ()), fine.get("stacks", ()), strict=True)
    ]
    input_change = abs(fine.get("input_side_um", 0) - coarse.get("input_side_um", 0))
    # As for rail drift, normalize by axial travel. A symmetric drive has
    # near-zero lateral motion, so a relative change in that value is unstable.
    input_tolerance = _MAX_PROFILE_CHANGE * 1000 * stroke
    if input_limit_um:
        input_tolerance = min(input_tolerance, _MAX_RELATIVE_CHANGE * input_limit_um)
    mesh_agrees = fine["mesh"]["triangles"] > coarse["mesh"]["triangles"] and all(
        level["mesh"]["boundary_split"] for level in levels
    )
    converged = (
        input_change <= input_tolerance
        and skew_change <= skew_tolerance
        and mesh_agrees
        and max(relative.values()) <= _MAX_RELATIVE_CHANGE
        and max(profile_change, drift_change) <= _MAX_PROFILE_CHANGE
        and all(z["change_um"] <= z["tolerance_um"] for z in load_spread_changes)
        and all(
            max(z["relative_changes"].values()) <= _MAX_RELATIVE_CHANGE
            and z["seat_skew_change_um"] <= z["seat_skew_tolerance_um"]
            and z["side_change_um"] <= z["side_tolerance_um"]
            and z["face_side_change_um"] <= z["face_side_tolerance_um"]
            for z in stack_changes
        )
    )
    result = {
        **fine,
        "converged": converged,
        "convergence": {
            "coarse": coarse,
            "fine_mesh": fine["mesh"],
            "relative_changes": relative,
            "max_y_shape_change_over_travel": profile_change,
            "max_x_change_over_travel": drift_change,
            "load_spread_changes": load_spread_changes,
            "seat_skew_change_um": skew_change if pocket or stacks else None,
            "seat_skew_tolerance_um": skew_tolerance if pocket or stacks else None,
            **(
                {"input_side_change_um": input_change, "input_side_tolerance_um": input_tolerance}
                if "input_side_um" in fine
                else {}
            ),
            **({"stack_changes": stack_changes} if stacks else {}),
            "relative_tolerance": _MAX_RELATIVE_CHANGE,
            "profile_tolerance": _MAX_PROFILE_CHANGE,
        },
    }
    if "combined" in fine and "combined" in coarse:
        combined_report = compare_cases(
            coarse["combined"],
            fine["combined"],
            stroke,
            relative_tolerance=_MAX_RELATIVE_CHANGE,
            mesh_agrees=mesh_agrees,
            stress_tolerance=MAX_NECK_STRESS_CHANGE,
        )
        result["combined"] = {**fine["combined"], "converged": combined_report["converged"]}
        result["convergence"]["combined"] = combined_report
    return result
